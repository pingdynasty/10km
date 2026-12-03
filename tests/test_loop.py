"""Tests for the tenkm library: migration, config, notify, sessions, dispatch.

Run: python3 -m unittest discover tests
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import warnings
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tenkm import (config, configcmd, create, dispatch, doctor, init,  # noqa: E402
                   notify, opsessions, sessions, msm)


class LoopCase(unittest.TestCase):
    """A fresh loop root with a database and repos, and the env pointing at it."""

    env = {}

    def setUp(self):
        # The process launcher deliberately leaves agents running when it returns.
        warnings.filterwarnings("ignore", "subprocess .* is still running", ResourceWarning)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "root")
        settings, env = testenv.split_settings(dict(dict(LOOP_AGENT="sleep 30", NOTIFY_CMD=""),
                                                    **self.env))
        env.update(testenv.GIT_ID, **testenv.HOST_GIT_OFF, LOOP_ROOT=self.root)
        self.patch = mock.patch.dict(os.environ, env)
        self.patch.start()
        testenv.write_settings(self.root, **settings)  # as `10km config set` (R14)
        self.cfg = config.load()
        testenv.loop_repo(self.cfg.repo_path("loop"))
        testenv.project_repo(self.cfg.repo_path("project"))
        init.run(self.cfg)

    def tearDown(self):
        try:
            with msm.transaction(self.cfg.db) as m:
                handles = [s["handle"] for s in m.list("session") if s.get("handle")]
        except (sqlite3.DatabaseError, msm.MSMError):
            handles = []
        for h in handles:
            testenv.kill_handle(h)
        self.patch.stop()
        self.tmp.cleanup()

    def reload(self, **overrides):
        """The settings after setting overrides: 10km settings in config.json (they
        stay), the rest in the environment for this load only."""
        settings, env = testenv.split_settings(overrides)
        testenv.write_settings(self.root, **settings)
        with mock.patch.dict(os.environ, env):
            return config.load()

    def m(self):
        return msm.transaction(self.cfg.db)

    def sessions(self, role, closed=False):
        """The open (or closed) sessions of a role (H7)."""
        with self.m() as m:
            return [s for s in m.list("session", json.dumps({"closed": closed})) if s["role"] == role]

    def start_loop(self):
        """Start the loop with a done operator session: work for a Curator."""
        op = sessions.create(self.cfg, "operator", "mars")["name"]
        with self.m() as m:
            m.session_status(op, "done")
            m.loop_start()
        return op

    def close_cycle(self, curated_at="2026-01-01T01:00:00Z"):
        """Add a closed cycle, curated at curated_at."""
        with self.m() as m:
            m.db.execute("INSERT INTO cycles (id, status, planned_at, curated_at) "
                         "VALUES ((SELECT COALESCE(MAX(id), 0) + 1 FROM cycles), 'closed', ?, ?)",
                         (curated_at, curated_at))


class TestOlderDatabase(unittest.TestCase):
    def test_an_older_database_is_refused(self):  # H9: no migration
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            db = sqlite3.connect(path)
            db.executescript("""
              CREATE TABLE loop (id INTEGER PRIMARY KEY, current_cycle INTEGER NOT NULL,
                last_audit INTEGER NOT NULL, phase TEXT NOT NULL, stopped INTEGER NOT NULL,
                reason TEXT, updated_at TEXT NOT NULL);
              INSERT INTO loop VALUES (1, 3, 0, 'plan', 0, NULL, '2026-01-01T00:00:00Z');
              PRAGMA user_version = 2;
            """)
            db.commit()
            db.close()
            with self.assertRaises(msm.MSMError) as e:
                with msm.transaction(path) as m:
                    m.loop_get()
            self.assertEqual(e.exception.code, msm.EPERM)
            self.assertIn("version 2, from an older 10km", e.exception.message)


class TestConfig(LoopCase):
    def test_config_json_sets_and_the_environment_doesnt(self):  # R14
        self.assertEqual(self.cfg.int("MAX_TASKS_PER_CYCLE", 9), 0)
        self.assertEqual(self.reload(MAX_TASKS_PER_CYCLE="7").int("MAX_TASKS_PER_CYCLE", 0), 7)
        self.assertEqual(self.cfg.repos(), ["loop", "project"])
        self.assertEqual(self.reload(WORKER_TIMEOUT="5").timeout("worker"), 5)
        self.assertEqual(self.cfg.timeout("planner"), 3600)
        with mock.patch.dict(os.environ, MAX_TASKS_PER_CYCLE="8", PLANNER_TIMEOUT="9"):
            cfg = config.load()
        self.assertEqual((cfg.int("MAX_TASKS_PER_CYCLE", 0), cfg.timeout("planner")), (7, 3600))


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


class TestSettingsFiles(LoopCase):
    """R14, R15, R338, R383: each setting's home, the precedence, nothing exported."""

    def loop_env(self, text):
        write(config.loop_env_path(self.root), text)

    def store(self, data):
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        write(self.cfg.store_path, json.dumps(data))

    def test_config_json_then_defaults_and_no_environment_or_loop_env(self):  # R14 R15
        self.loop_env('GATE_WAIT=100\nWORKER_GATES="one\nloop: two"\nBACKLOG_SIZE=3\n'
                      'PROJECT_TOOL="$HOME/tool"\n')
        self.store({"MAX_TASKS_PER_CYCLE": "5", "BACKLOG_SIZE": 9})
        cfg = config.load()
        self.assertEqual((cfg["BACKLOG_SIZE"], cfg.source("BACKLOG_SIZE")), ("9", "config.json"))
        self.assertEqual((cfg["MAX_TASKS_PER_CYCLE"], cfg.source("MAX_TASKS_PER_CYCLE")),
                         ("5", "config.json"))
        self.assertEqual((cfg["AUDIT_TIME"], cfg.source("AUDIT_TIME")), ("07:00", "defaults.env"))
        self.assertEqual(cfg.source("NO_SUCH"), None)
        for name in ("GATE_WAIT", "WORKER_GATES", "PROJECT_TOOL", "PATH", "HOME"):
            self.assertNotIn(name, cfg)  # loop.env's, and the environment's, aren't settings
        with mock.patch.dict(os.environ, GATE_WAIT="7", MAX_TASKS_PER_CYCLE="8",
                             AUDIT_TIME="09:00", WORKER_GATES="env"):
            cfg = config.load()
            env, error = config.launch_env(cfg, os.environ)
        self.assertEqual((cfg["MAX_TASKS_PER_CYCLE"], cfg["AUDIT_TIME"]), ("5", "07:00"))
        self.assertNotIn("WORKER_GATES", cfg)
        self.assertIsNone(error)
        self.assertEqual((env["PROJECT_TOOL"], env["GATE_WAIT"], env["WORKER_GATES"]),
                         (os.environ["HOME"] + "/tool", "100", "one\nloop: two"))  # R384

    def test_state_paths_and_the_root_come_from_the_environment(self):  # R14
        cfg = self.reload(MSM_DB="s/db", USAGE_LOG="s/usage")
        self.assertEqual((cfg.db, cfg.usage_log), (os.path.join(self.root, "s/db"),
                                                   os.path.join(self.root, "s/usage")))
        self.store({"MSM_DB": "elsewhere.db"})  # not a setting: ignored and reported
        cfg = config.load()
        self.assertEqual(cfg.db, os.path.join(self.root, ".10km", "loop.db"))
        self.assertEqual(cfg.store_ignored, ["MSM_DB"])

    def test_loop_env_holds_only_the_loops_settings(self):  # R383 R391
        self.loop_env('MAX_TASKS_PER_CYCLE=9\nLOOP_AGENT=evil\nMSM_DB=elsewhere.db\n'
                      'PATH="/loop/tools:$PATH"\nPROJECT_NAME=alpha\nSESSION=x\n'
                      'WORKER_GATES=""\nVALIDATION_GATES=""\n')
        cfg = config.load()
        self.assertEqual((cfg["MAX_TASKS_PER_CYCLE"], cfg.source("MAX_TASKS_PER_CYCLE")),
                         ("0", "defaults.env"))
        self.assertEqual(cfg.agent_command("worker"), "sleep 30")  # LoopCase's config.json
        self.assertEqual(cfg.db, os.path.join(self.root, ".10km", "loop.db"))
        self.assertEqual(cfg.project_name, "project")  # a setting of config.json's
        [check] = [c for c in doctor.check_config(cfg) if c[1] == "loop.env"]
        self.assertEqual(check[0], doctor.WARN)
        self.assertIn("sets LOOP_AGENT, MAX_TASKS_PER_CYCLE, MSM_DB, PROJECT_NAME, SESSION, "
                      "which 10km doesn't read: they only reach agents' environment",
                      check[2])  # PATH and the gates are allowed
        env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")  # they do reach agents
        self.assertEqual((env["LOOP_AGENT"], env["PATH"]),
                         ("evil", "/loop/tools" + os.pathsep + os.environ["PATH"]))
        self.assertEqual((env["MAX_TASKS_PER_CYCLE"], env["PROJECT_NAME"], env["MSM_DB"],
                          env["SESSION"]), ("0", "", cfg.db, "s1"))  # but not over the
        # settings `10km config show` prints and the session's variables
        self.store({"PROJECT_NAME": "beta"})
        self.assertEqual(config.load().project_name, "beta")

    def test_doctor_warns_when_loop_env_sets_no_gates(self):  # R391 R392
        def checks():
            return {c[1]: c for c in doctor.check_config(self.cfg)
                    if c[1].startswith("loop.env")}
        self.loop_env('VALIDATION_GATES=""\nBACKLOG_SIZE=3\n')
        found = checks()  # both warnings, neither hiding the other
        self.assertEqual((found["loop.env"][0], found["loop.env gates"][0]),
                         (doctor.WARN, doctor.WARN))
        self.assertIn("sets BACKLOG_SIZE, which 10km doesn't read", found["loop.env"][2])
        self.assertIn("doesn't set WORKER_GATES: `gate` fails closed for that tier",
                      found["loop.env gates"][2])
        self.loop_env('WORKER_GATES="true"\nVALIDATION_GATES=""\n')
        found = checks()
        self.assertIs(found["loop.env"][0], True)
        self.assertNotIn("loop.env gates", found)

    def test_gates_come_only_from_this_loop_env(self):  # R384 R392
        caller = {"PATH": "/caller", "WORKER_GATES": "true", "VALIDATION_GATES": "true",
                  "GATE_WAIT": "1"}  # exported in the launching shell
        self.loop_env('VALIDATION_GATES="make check"\n')
        env, error = config.launch_env(self.cfg, caller)
        self.assertIsNone(error)
        self.assertEqual(env["VALIDATION_GATES"], "make check")
        self.assertNotIn("WORKER_GATES", env)  # a tier loop.env doesn't set: unset
        self.assertNotIn("GATE_WAIT", env)
        self.loop_env('WORKER_GATES="true"\nif then\n')  # broken: no gate at all
        env, error = config.launch_env(self.cfg, caller)
        self.assertIn("loop.env failed", error)
        self.assertEqual(env, {"PATH": "/caller"})
        with mock.patch.dict(os.environ, caller):
            agent = dispatch.Pass(self.cfg).agent_env("s1", "/p", "hi")
            operator = opsessions.operator_env(self.cfg, "s1")
        for e in (agent, operator):
            for name in config.LOOP_SETTINGS:
                self.assertNotIn(name, e)

    def test_nothing_is_exported_and_a_change_applies_to_the_next_load(self):  # R338 R383
        before = dict(os.environ)
        self.store({"BUDGET_TOTAL": "50"})
        cfg = config.load()
        self.assertEqual(cfg["BUDGET_TOTAL"], "50")
        self.assertEqual(dict(os.environ), before)  # no setting stands for the environment
        self.store({"BUDGET_TOTAL": "60"})
        self.assertEqual(config.load()["BUDGET_TOTAL"], "60")  # the next pass or command

    def test_a_broken_loop_env_is_a_config_error_at_a_launch(self):  # R383 R392
        for text in ("GATE_WAIT=2\nif then\n", "exit 0\n", "exit 3\n"):
            self.loop_env(text)
            cfg = config.load()  # 10km's commands don't source it
            self.assertNotIn("TENKM_CONFIG_ERROR", cfg)
            env, error = config.launch_env(cfg, {"PATH": "/caller"})
            self.assertIn("loop.env failed", error)
            self.assertEqual(env, {"PATH": "/caller"})
            [check] = [c for c in doctor.check_config(cfg) if c[1] == "loop.env"]
            self.assertIs(check[0], False)
            self.assertIn("loop.env failed", check[2])

    def test_a_loop_env_that_hangs_is_a_config_error(self):  # R392
        fifo = os.path.join(self.tmp.name, "never-written")
        os.mkfifo(fifo)  # opening it to read blocks until a writer comes: none does
        self.loop_env(f'read -r x < "{fifo}"\n')
        out, error = config.read_loop_env(config.loop_env_path(self.root), dict(os.environ),
                                          config.keys(), timeout=0.2)
        self.assertEqual(out, {})
        self.assertIn("loop.env failed", error)
        self.assertIn("took over 0.2 s", error)
        with mock.patch.object(config, "LOOP_ENV_TIMEOUT", 0.2):
            env, error = config.launch_env(self.cfg, {"PATH": "/caller"})
        self.assertEqual(env, {"PATH": "/caller"})
        self.assertIn("took over 0.2 s", error)
        self.assertEqual(config.LOOP_ENV_TIMEOUT, 10)  # the default

    def test_defaults_file_is_plain_key_value(self):  # R14
        path = os.path.join(self.tmp.name, "defaults.env")
        write(path, '# a comment\nA=1\nB="two words"\nC=echo \'$x\' >&2; exit 9\n'
                    'D=\n  # E=5\nnot a line\n')
        self.assertEqual(config.read_defaults(path),
                         {"A": "1", "B": "two words", "C": "echo '$x' >&2; exit 9", "D": ""})
        defaults = config.read_defaults()
        for name in ("LOOP_AGENT", "AGENT_PATH", "BUDGET_TOTAL", "WORKER_TIMEOUT"):
            self.assertEqual(defaults[name], "")
        self.assertEqual(defaults["SESSION_TIMEOUT"], "3600")
        for name in config.LOOP_SETTINGS + config.STATE_PATHS:
            self.assertNotIn(name, defaults)  # not 10km settings


class TestAgentEnvironment(LoopCase):
    """R384: the environment and PATH agents get, without launching agents."""

    def test_path_is_agent_path_else_the_callers_and_loop_env_adds_to_it(self):  # R384
        cfg = self.reload(AGENT_PATH="/pinned:/usr/bin")
        self.assertEqual(config.launch_env(cfg, {"PATH": "/caller"})[0]["PATH"],
                         "/pinned:/usr/bin")
        os.makedirs(os.path.join(self.root, ".10km", "bin"))  # no longer anything special
        self.assertEqual(config.launch_env(cfg, {"PATH": "/caller"})[0]["PATH"],
                         "/pinned:/usr/bin")
        cfg = self.reload(AGENT_PATH="")
        self.assertEqual(config.launch_env(cfg, {"PATH": "/caller"})[0]["PATH"], "/caller")
        write(config.loop_env_path(self.root), 'PATH="/opt/tool/bin:$PATH"\n')
        self.assertEqual(config.launch_env(cfg, {"PATH": "/caller"})[0]["PATH"],
                         "/opt/tool/bin:/caller")
        cfg = self.reload(AGENT_PATH="/pinned")
        self.assertEqual(config.launch_env(cfg, {"PATH": "/caller"})[0]["PATH"],
                         "/opt/tool/bin:/pinned")

    def test_agents_get_loop_env_shown_settings_and_session_variables(self):  # R384
        caller = os.environ["PATH"]
        write(config.loop_env_path(self.root), "PROJECT_TOOL=/opt/tool\nGATE_WAIT=5\n"
                                               "OTHER=loop\nLOOP_SESSION=evil\n"
                                               "USAGE_LOG=evil\n")
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        write(self.cfg.store_path, json.dumps({"AGENT_PATH": "/pinned" + os.pathsep + caller,
                                               "BUDGET_TOTAL": "10", "BACKLOG_SIZE": "7",
                                               "NOTIFY_CMD": "curl secret",
                                               "WORKER_AGENT": "agent --key k",
                                               "SESSION_TIMEOUT": "600", "WORKER_TIMEOUT": "60"}))
        with mock.patch.dict(os.environ, OTHER="caller's", GATE_WAIT="1", BACKLOG_SIZE="99"):
            cfg = config.load()
            env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
            self.assertEqual(env["PATH"], "/pinned" + os.pathsep + caller)  # no bin in front
            self.assertEqual((env["PROJECT_TOOL"], env["OTHER"], env["GATE_WAIT"]),
                             ("/opt/tool", "loop", "5"))  # loop.env's win over the caller's
            self.assertEqual((env["LOOP_SESSION"], env["SESSION"], env["FIRST_MESSAGE"],
                              env["LOOP_ROOT"], env["MSM_DB"], env["MSM_LOG"],
                              env["USAGE_LOG"]),
                             ("s1", "s1", "hi", self.root, cfg.db, cfg.action_log,
                              cfg.usage_log))
            shown = config.shown_settings(cfg)  # what `10km config show` prints
            self.assertEqual({k: env[k] for k in shown}, shown)
            self.assertEqual({k: env[k] for k in (
                "BACKLOG_SIZE", "MAX_TASKS_PER_CYCLE", "IDLE_CYCLE_LIMIT", "HISTORY_LOGS",
                "SESSION_TIMEOUT", "PLANNER_TIMEOUT", "WORKER_TIMEOUT", "BUDGET_TOTAL",
                "AUDIT_TIME")}, {
                "BACKLOG_SIZE": "7", "MAX_TASKS_PER_CYCLE": "0", "IDLE_CYCLE_LIMIT": "3",
                "HISTORY_LOGS": "off", "SESSION_TIMEOUT": "600", "PLANNER_TIMEOUT": "600",
                "WORKER_TIMEOUT": "60", "BUDGET_TOTAL": "10", "AUDIT_TIME": "07:00"})
            for name in ("NOTIFY_CMD", "WORKER_AGENT", "LOOP_AGENT", "LAUNCHER"):
                self.assertNotIn(name, env)  # commands, which may hold secrets
            env = opsessions.operator_env(cfg, "s1", "go", one_shot=True, base={"PATH": "/caller"})
            self.assertEqual(env["PATH"], "/pinned" + os.pathsep + caller)
            self.assertEqual((env["PROJECT_TOOL"], env["LOOP_SESSION"], env["ONE_SHOT"],
                              env["FIRST_MESSAGE"], env["GATE_WAIT"], env["USAGE_LOG"]),
                             ("/opt/tool", "s1", "1", "go", "5", cfg.usage_log))
            for name in ("BACKLOG_SIZE", "BUDGET_TOTAL", "WORKER_TIMEOUT", "NOTIFY_CMD"):
                self.assertNotIn(name, env)  # the operator's agent reads `10km config`
        os.remove(self.cfg.store_path)
        cfg = config.load()
        env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
        self.assertEqual(env["PATH"], caller)
        env = opsessions.operator_env(cfg, base={"PATH": "/caller"})
        self.assertEqual(env["PATH"], "/caller")
        self.assertNotIn("LOOP_SESSION", env)  # loop.env doesn't set the session's

    def test_a_command_in_an_agent_reads_the_current_settings(self):  # R384 R338
        write(config.loop_env_path(self.root), "GATE_WAIT=100\nPROJECT_TOOL=/opt/tool\n")
        with mock.patch("sys.stdout", io.StringIO()):
            configcmd.set_(self.cfg, "AGENT_PATH", "/pinned" + os.pathsep + os.environ["PATH"])
        cfg = config.load()                            # run-loop
        env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
        write(config.loop_env_path(self.root), "GATE_WAIT=200\nPROJECT_TOOL=/new/tool\n")
        with mock.patch("sys.stdout", io.StringIO()):
            configcmd.set_(self.cfg, "BACKLOG_SIZE", "5")  # changed while the agent runs
        self.assertEqual(env["BACKLOG_SIZE"], "50")    # its copy, for its prompt
        with mock.patch.dict(os.environ, env, clear=True):
            inner = config.load()                      # e.g. `10km status` in the agent
            self.assertEqual((inner["BACKLOG_SIZE"], inner.source("BACKLOG_SIZE")),
                             ("5", "config.json"))     # not its environment's copy
            self.assertNotIn("GATE_WAIT", inner)       # `gate` reads its environment's
        cfg = config.load()                            # the next launch: the new values
        env = dispatch.Pass(cfg).agent_env("s2", "/p", "hi")
        self.assertEqual((env["GATE_WAIT"], env["PROJECT_TOOL"], env["BACKLOG_SIZE"]),
                         ("200", "/new/tool", "5"))

    def test_a_broken_loop_env_adds_nothing_at_a_launch(self):  # R392
        write(config.loop_env_path(self.root), "PROJECT_TOOL=/opt/tool\nWORKER_GATES=\n"
                                               "if then\n")
        cfg = self.reload(AGENT_PATH="/pinned")
        env, error = config.launch_env(cfg, {"PATH": "/caller", "A": "1"})
        self.assertEqual(env, {"PATH": "/pinned", "A": "1"})
        self.assertIn("loop.env failed", error)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
        self.assertNotIn("PROJECT_TOOL", env)
        self.assertNotIn("WORKER_GATES", env)  # so its gates fail closed
        self.assertEqual(env["LOOP_SESSION"], "s1")  # still launched
        self.assertIn("config error: loop.env failed", out.getvalue())
        self.assertIn("s1 is launched without it, and its gates fail closed", out.getvalue())

    def test_doctor_warns_without_agent_path(self):  # R391
        os.environ.pop("AGENT_PATH", None)
        [(status, _, detail)] = doctor.check_agent_path(config.load())
        self.assertEqual(status, doctor.WARN)
        self.assertIn("AGENT_PATH not set", detail)
        self.assertIn("10km doctor --fix", detail)

    def test_doctor_warns_when_agent_path_misses_the_loops_commands(self):  # R391
        loop_bin = os.path.join(self.cfg.repo_path("loop"), "bin")
        cfg = self.reload(AGENT_PATH=os.pathsep.join([config.BIN, loop_bin]))  # another 10km's
        [(status, _, detail)] = doctor.check_agent_path(cfg)
        self.assertEqual(status, doctor.WARN)
        self.assertIn(f"msm is {config.BIN}/msm; 10km is {config.BIN}/10km on agents' PATH, "
                      f"not the loop's own in {loop_bin}", detail)
        [(status, _, detail)] = doctor.check_agent_path(self.reload(AGENT_PATH="/nowhere"))
        self.assertIn("msm is not found; 10km is not found", detail)
        cfg = self.reload(AGENT_PATH=loop_bin + os.pathsep + config.BIN)
        self.assertEqual(doctor.check_agent_path(cfg), [(True, "agent PATH", cfg["AGENT_PATH"])])


class TestConfigSet(LoopCase):
    """R371, R372 without subprocesses: what `set` refuses, and unset's default."""

    def test_set_refuses_the_loops_settings_and_the_state_paths(self):  # R372
        for name in config.LOOP_SETTINGS:
            with self.assertRaises(configcmd.ConfigError) as e:
                configcmd.check(self.cfg, name, "x")
            self.assertIn(f"{name} is the loop's own setting: change it in "
                          f"{config.loop_env_path(self.root)}", str(e.exception))
        for name in config.STATE_PATHS:
            with self.assertRaises(configcmd.ConfigError) as e:
                configcmd.check(self.cfg, name, "x")
            self.assertIn(f"{name} says where the loop's state is", str(e.exception))
        with self.assertRaises(configcmd.ConfigError) as e:
            configcmd.check(self.cfg, "NO_SUCH", "x")
        self.assertIn("unknown setting NO_SUCH", str(e.exception))
        for name in ("AGENT_PATH", "LOOP_AGENT", "OPERATOR_AGENT", "WORKER_TIMEOUT", "NOTIFY_CMD",
                     "LAUNCHER", "BUDGET_TOTAL", "AUDIT_TIME", "HISTORY_LOGS"):
            configcmd.check(self.cfg, name, "1")  # the operator's

    def test_unset_returns_a_setting_to_its_default(self):  # R371
        os.environ.pop("SESSION_TIMEOUT", None)
        configcmd.set_(self.cfg, "SESSION_TIMEOUT", "60")
        self.assertEqual(config.load().timeout("worker"), 60)
        configcmd.unset(self.cfg, "SESSION_TIMEOUT")
        cfg = config.load()
        self.assertEqual((cfg.timeout("worker"), cfg.source("SESSION_TIMEOUT")),
                         (3600, "defaults.env"))


class TestDoctorFix(LoopCase):
    """R391: what `10km doctor --fix` fixes, without subprocesses."""

    def test_fixes_agent_path_ignored_settings_and_hooks(self):  # R391
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        write(self.cfg.store_path, json.dumps({"BUDGET_TOTAL": "9", "WORKER_GATES": "x"}))
        project = self.cfg.repo_path("project")
        hooks = init.session_hooks_path(project)
        subprocess.run(["rm", "-rf", hooks], check=True)
        cfg = config.load()
        self.assertFalse(dict((n, ok) for ok, n, _ in doctor.check_repos(cfg))
                         ["repo project hooks"])
        done = doctor.fix(cfg)
        loop_bin = os.path.join(cfg.repo_path("loop"), "bin")
        agent_path = create.agent_path(loop_bin, python=create.python_dir())
        self.assertTrue(agent_path.startswith(loop_bin + os.pathsep))
        self.assertEqual(done[:2], [
            "agent PATH: set AGENT_PATH to the loop's bin, then this PATH, in "
            f"{cfg.store_path}",
            "config.json: removed WORKER_GATES, which `10km config set` doesn't accept"])
        self.assertTrue(done[2].startswith("repos: ran `10km init` (repo project hooks"), done)
        with open(cfg.store_path) as f:
            self.assertEqual(json.load(f), {"AGENT_PATH": agent_path, "BUDGET_TOTAL": "9"})
        cfg = config.load()
        self.assertTrue(all(ok for ok, _, _ in doctor.check_repos(cfg)))
        self.assertEqual(doctor.check_agent_path(cfg), [(True, "agent PATH", agent_path)])
        self.assertEqual(doctor.fix(cfg), [])  # nothing left to fix

    def test_never_creates_the_database_of_a_loop_that_has_run(self):  # R391
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        write(os.path.join(self.cfg.state_dir, "dispatch.json"), "{}")  # it has run
        os.remove(self.cfg.db)
        subprocess.run(["rm", "-rf", init.session_hooks_path(self.cfg.repo_path("project"))],
                       check=True)
        done = doctor.fix(config.load())
        self.assertIn(f"database: not created: No database at {self.cfg.db}, but this loop has "
                      "run before: check MSM_DB", done)
        self.assertIn("repos: registered (repo project hooks)", done)
        self.assertFalse(os.path.exists(self.cfg.db))
        self.assertTrue(all(ok for ok, _, _ in doctor.check_repos(config.load())))
        self.assertEqual(doctor.check_database(config.load()), [(False, "database", (
            f"{self.cfg.db}: missing, but this loop has run before: check MSM_DB"))])
        with self.assertRaises(msm.MSMError) as e:  # 10km init and kickoff refuse it too
            init.run(config.load())
        self.assertEqual((e.exception.code, e.exception.message),
                         (msm.ENOENT, f"No database at {self.cfg.db}, but this loop has run "
                                      "before: check MSM_DB"))
        self.assertFalse(os.path.exists(self.cfg.db))
        self.assertEqual(init.HEARTBEAT, dispatch.HEARTBEAT)
        os.remove(os.path.join(self.cfg.state_dir, "dispatch.json"))
        if os.path.exists(self.cfg.action_log):
            os.remove(self.cfg.action_log)
        os.remove(os.path.join(self.cfg.state_dir, init.DB_MARKER))  # nor ever initialised
        done = doctor.fix(config.load())  # never ran: init creates it
        self.assertIn("repos: ran `10km init` (database)", done)
        self.assertTrue(os.path.exists(self.cfg.db))

    def test_an_agent_session_cant_fix_and_a_broken_file_is_left(self):  # R391 R373
        self.start_loop()
        auditor = sessions.create(self.cfg, "auditor")["name"]
        before = testenv.read(self.cfg.store_path)  # no AGENT_PATH in it
        with mock.patch.dict(os.environ, LOOP_SESSION=auditor):
            with self.assertRaises(configcmd.ConfigError):
                doctor.fix(config.load())
        self.assertEqual(testenv.read(self.cfg.store_path), before)
        write(self.cfg.store_path, "{broken")
        self.assertEqual(doctor.fix(config.load()), [])
        self.assertEqual(testenv.read(self.cfg.store_path), "{broken")


class TestOwnPython(unittest.TestCase):
    """R390: 10km runs its own Python commands with the interpreter it runs on."""

    def test_python_scripts_run_with_this_interpreter(self):  # R390
        from tenkm import runloop
        script = os.path.join(config.BIN, "dispatch")
        self.assertEqual(config.command(script), [sys.executable, script])
        with tempfile.TemporaryDirectory() as d:
            shell = os.path.join(d, "dispatch")
            write(shell, "#!/bin/sh\nexit 0\n")
            self.assertEqual(config.command(shell), [shell])  # a fork's own, as it is
        cfg = config.Config(LOOP_ROOT="/nonexistent")
        with mock.patch("subprocess.call", return_value=0) as call, \
                mock.patch.dict(os.environ, {"LOOP_SESSION": "operator-alice-abcdefgh"}):
            self.assertEqual(runloop.run_pass(cfg), 0)
        self.assertEqual(call.call_args[0][0],
                         [sys.executable, os.path.join(config.BIN, "dispatch")])
        self.assertNotIn("LOOP_SESSION", call.call_args[1]["env"])  # acts for the operator

    def test_start_runs_run_loop_with_this_interpreter(self):  # R390 R384
        from tenkm import control
        mine = {"MAX_TASKS_PER_CYCLE": "3", "KEEP_ME": "yes"}  # the operator's override
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, mine), \
                mock.patch("subprocess.Popen") as popen:
            os.environ.pop("LOOP_SESSION", None)
            control.spawn(config.Config(LOOP_ROOT=d))
            caller = dict(os.environ)
        self.assertEqual(popen.call_args[0][0],
                         [sys.executable, os.path.join(config.BIN, "run-loop")])
        env = popen.call_args[1]["env"]
        ready = env.pop(control.runloop.READY_FD)
        self.assertTrue(ready.isdigit())
        self.assertEqual(env, dict(caller, LOOP_ROOT=d))  # the whole environment
        self.assertEqual((env["MAX_TASKS_PER_CYCLE"], env["KEEP_ME"]), ("3", "yes"))

    def test_start_in_a_session_is_refused(self):  # R384
        from tenkm import control
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, LOOP_SESSION="operator-alice-abcdefgh"), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            cfg = config.Config(LOOP_ROOT=d)
            self.assertEqual(control.start(cfg), 1)
        popen.assert_not_called()
        self.assertFalse(os.path.exists(cfg.db))  # nothing initialised either
        self.assertIn("from the operator's shell", err.getvalue())


class TestStatePaths(LoopCase):
    def test_relative_state_paths_are_under_the_loop_root(self):
        names = ("MSM_DB", "MSM_LOG", "USAGE_LOG")
        with mock.patch.dict(os.environ, dict(zip(names, ("s/db", "s/log", "s/usage")))):
            cfg = config.load()
            for name, path in zip(names, ("s/db", "s/log", "s/usage")):
                self.assertEqual(cfg[name], os.path.join(self.root, path))
                self.assertEqual(os.environ[name], path)  # the environment's own
            self.assertEqual((cfg.db, cfg.action_log), (cfg["MSM_DB"], cfg["MSM_LOG"]))


class TestInit(LoopCase):
    def test_init_registers_central_repos_and_rerun_is_safe(self):
        report = init.run(self.cfg)
        self.assertEqual(report, {"database": "existing", "loop": "main", "project": "main"})
        added = self.cfg.repo_path("extra")
        testenv.project_repo(added, "develop")
        self.assertEqual(init.run(self.cfg)["extra"], "develop")
        self.assertEqual(self.cfg.repos(), ["loop", "extra", "project"])

    def test_init_needs_a_loop_repo(self):
        with self.assertRaises(msm.MSMError):
            init.run(self.reload(LOOP_ROOT=os.path.join(self.tmp.name, "nowhere")))


class TestNotify(LoopCase):
    def test_commands_get_variables_and_keys_send_once(self):
        out = os.path.join(self.tmp.name, "out")
        cfg = self.reload(NOTIFY_CMD=f'echo "$TENKM_PRIORITY|$TENKM_TITLE|$TENKM_BODY|$TENKM_PROJECT" >> {out}')
        self.assertTrue(notify.send(cfg, "T", "B", "critical", key="k"))
        self.assertTrue(notify.send(cfg, "T", "B", "critical", key="k"))
        with open(out) as f:
            self.assertEqual(f.read(), "critical|T|B|project\n")

    def test_commands_find_bash_when_agent_path_has_none(self):  # R384
        out, empty = os.path.join(self.tmp.name, "out"), os.path.join(self.tmp.name, "none")
        os.makedirs(empty)
        cfg = self.reload(NOTIFY_CMD=f'printf sent > {out}', AGENT_PATH=empty)
        self.assertTrue(notify.send(cfg, "T"))
        self.assertEqual(testenv.read(out), "sent")

    def test_a_command_that_cant_start_is_a_failed_send(self):  # R384
        cfg = self.reload(NOTIFY_CMD="true")
        with mock.patch.object(config, "bash", return_value=os.path.join(self.tmp.name, "none")), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertFalse(notify.send(cfg, "T", key="k"))
        self.assertIn("did not start", err.getvalue())
        self.assertTrue(notify.send(cfg, "T", key="k"))  # not recorded: retried

    def test_commands_get_the_callers_environment_not_loop_env(self):  # R384
        out = os.path.join(self.tmp.name, "out")
        write(config.loop_env_path(self.root), "PROJECT_TOOL=/opt/tool\n")
        cfg = self.reload(NOTIFY_CMD=f'printf %s "$PROJECT_TOOL" > {out}')
        with mock.patch.dict(os.environ, PROJECT_TOOL="/mine"):
            self.assertTrue(notify.send(cfg, "T"))  # the operator's or the Dispatcher's
        self.assertEqual(testenv.read(out), "/mine")

    def test_a_key_resends_only_through_the_commands_that_failed(self):  # R384
        first, second = (os.path.join(self.tmp.name, n) for n in ("first", "second"))
        flag = os.path.join(self.tmp.name, "flag")
        cfg = self.reload(NOTIFY_CMD=f"echo sent >> {first}\n"
                                     f"[ -e {flag} ] && echo sent >> {second}")
        self.assertFalse(notify.send(cfg, "T", key="k"))  # the second failed
        self.assertEqual((testenv.read(first), testenv.read(second)), ("sent\n", None))
        stored = testenv.read(os.path.join(self.cfg.state_dir, "notices.json"))
        self.assertNotIn(first, stored)  # a hash of the command, never its text
        write(flag, "")
        self.assertTrue(notify.send(cfg, "T", key="k"))  # only the second runs again
        self.assertTrue(notify.send(cfg, "T", key="k"))  # sent: nothing runs
        self.assertEqual((testenv.read(first), testenv.read(second)), ("sent\n", "sent\n"))
        self.assertTrue(notify.send(cfg, "T"))  # no key: every command, every time
        self.assertEqual((testenv.read(first), testenv.read(second)),
                         ("sent\nsent\n", "sent\nsent\n"))
        notify.forget(cfg, "k")
        os.remove(flag)
        self.assertFalse(notify.send(cfg, "T", key="k"))  # forgotten: sent again, in full
        self.assertEqual(testenv.read(first), "sent\nsent\nsent\n")

    def test_an_agents_commands_get_its_environment(self):  # R384
        out = os.path.join(self.tmp.name, "out")
        write(config.loop_env_path(self.root), "PROJECT_TOOL=/new/tool\n")
        with mock.patch.dict(os.environ, LOOP_SESSION="s1", PROJECT_TOOL="/launch/tool"):
            cfg = self.reload(NOTIFY_CMD=f'printf %s "$PROJECT_TOOL" > {out}')
            self.assertTrue(notify.send(cfg, "T"))  # an agent's `notify`
        self.assertEqual(testenv.read(out), "/launch/tool")  # as it was launched

    def test_failed_send_is_retried(self):
        out = os.path.join(self.tmp.name, "out")
        failing = self.reload(NOTIFY_CMD="false")
        self.assertFalse(notify.send(failing, "T", key="k"))
        working = self.reload(NOTIFY_CMD=f"echo sent >> {out}")
        self.assertTrue(notify.send(working, "T", key="k"))
        self.assertTrue(os.path.exists(out))

    def test_default_appends_to_notifications_file(self):
        notify.send(self.cfg, "Hello", "body")
        with open(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) as f:
            self.assertIn("[default] Hello", f.read())


class TestSessions(LoopCase):
    def test_every_agent_gets_its_sessions_scratch_directory(self):  # R18 R384
        s = sessions.create(self.cfg, "operator", "alice")
        name, directory = s["name"], s["working_directory"]
        scratch = os.path.join(directory, "scratch")
        self.assertTrue(os.path.isdir(scratch))
        write(config.loop_env_path(self.root), 'SCRATCH_DIR=/from/loop.env\n')
        with mock.patch.dict(os.environ, SCRATCH_DIR="/from/the/caller"):
            agent = dispatch.Pass(self.cfg).agent_env(name, os.path.join(directory, "p"), "hi",
                                                      directory)
            operator = opsessions.operator_env(self.cfg, name)
            kickoff = opsessions.operator_env(self.cfg)
        self.assertEqual((agent["SCRATCH_DIR"], operator["SCRATCH_DIR"]), (scratch, scratch))
        self.assertNotIn("SCRATCH_DIR", kickoff)  # no session, no scratch directory
        os.rmdir(scratch)  # a session from before 10km made one: made at the launch
        dispatch.Pass(self.cfg).agent_env(name, os.path.join(directory, "p"), "hi", directory)
        self.assertTrue(os.path.isdir(scratch))
        os.rmdir(scratch)
        opsessions.operator_env(self.cfg, name)
        self.assertTrue(os.path.isdir(scratch))

    @testenv.slow
    def test_creates_branch_and_worktree_in_every_repo(self):
        s = sessions.create(self.cfg, "operator", "mars")
        for repo in self.cfg.repos():
            self.assertTrue(os.path.isdir(os.path.join(s["working_directory"], repo, ".git"))
                            or os.path.isfile(os.path.join(s["working_directory"], repo, ".git")))
        sessions.close(self.cfg, s["name"])
        self.assertFalse(os.path.exists(s["working_directory"]))
        with self.m() as m:
            [row] = m.list("session")
        self.assertEqual((row["name"], row["closed"], row["status"]), (s["name"], True, "expired"))

    @testenv.slow
    def test_a_bad_handle_never_stops_the_closing(self):  # R345
        for handle in ("process:42", "process:abc:x", "..x:1"):
            s = sessions.create(self.cfg, "operator", "mars")
            with self.m() as m:
                m.db.execute("UPDATE sessions SET handle = ? WHERE name = ?", (handle, s["name"]))
            sessions.close(self.cfg, s["name"])          # reports it on stderr, and closes
            self.assertFalse(os.path.exists(s["working_directory"]))
            with self.m() as m:
                row = m.one("SELECT closed FROM sessions WHERE name = ?", s["name"])
            self.assertEqual(row["closed"], 1, handle)

    def test_a_repo_without_its_branch_setting_fails_the_launch(self):  # R19
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "config", "--unset",
                        "tenkm.curatedBranch"], check=True)
        with self.assertRaises(sessions.SessionError) as e:
            sessions.create(self.cfg, "operator", "mars")
        self.assertEqual(e.exception.code, sessions.EGIT)
        self.assertIn("repo project: tenkm.curatedBranch is not set", e.exception.message)
        with self.m() as m:
            self.assertEqual(m.list("session"), [])

    def test_read_views_show_an_unset_branch_setting(self):  # R19
        from tenkm import metrics, status
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "config", "--unset",
                        "tenkm.curatedBranch"], check=True)
        data = status.collect(self.cfg)
        [project] = [r for r in data["repos"] if r["name"] == "project"]
        self.assertEqual((project["branch"], project["commit"]), ("", None))
        self.assertIn("(tenkm.curatedBranch not set)", status.text(data))
        self.assertEqual({r for r, *_ in metrics.trailer_commits(self.cfg)}, {"loop"})

    def test_git_failure_rolls_back(self):
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "config",
                        "tenkm.curatedBranch", "no-such-branch"], check=True)
        with self.assertRaises(sessions.SessionError) as e:
            sessions.create(self.cfg, "operator", "mars")
        self.assertEqual(e.exception.code, sessions.EGIT)
        with self.m() as m:
            self.assertEqual(m.list("session"), [])
        self.assertEqual([d for d in os.listdir(self.root) if d.startswith("operator")], [])

    @testenv.slow
    def test_shared_setup_covers_a_repo_added_since(self):
        setup = {}
        sessions.create(self.cfg, "operator", "mars", setup=setup)
        testenv.project_repo(self.cfg.repo_path("extra"))
        subprocess.run(["git", "-C", self.cfg.repo_path("extra"), "config",
                        "tenkm.curatedBranch", "main"], check=True)  # as usage.md says
        s = sessions.create(self.cfg, "operator", "venus", setup=setup)
        self.assertTrue(os.path.isdir(os.path.join(s["working_directory"], "extra")))

    def test_detached_central_head_still_branches_from_main(self):
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "checkout", "-q", "--detach"],
                       check=True)
        s = sessions.create(self.cfg, "operator", "mars")  # recorded at init: the curated branch
        self.assertTrue(os.path.isdir(os.path.join(s["working_directory"], "project")))

    def test_precondition_failure_has_msm_code(self):
        with self.assertRaises(sessions.SessionError) as e:
            sessions.create(self.cfg, "planner")  # loop is stopped
        self.assertEqual(e.exception.code, msm.EPERM)


def exited(pid):
    """True if process pid is gone or a zombie."""
    stat = subprocess.run(["ps", "-p", str(pid), "-o", "stat="],
                          capture_output=True, text=True).stdout.strip()
    return stat[:1] in ("", "Z")


class TestDispatch(LoopCase):
    @testenv.slow
    def test_launches_curator_with_handle_and_prompt(self):
        self.start_loop()
        dispatch.run_pass(self.cfg)
        [cur] = self.sessions("curator")
        self.assertTrue(cur["handle"].startswith("process:"))
        self.assertTrue(os.path.exists(os.path.join(cur["working_directory"], "prompt.txt")))

    @testenv.slow
    def test_times_out_and_kills_agent(self):
        self.start_loop()
        dispatch.run_pass(self.cfg)
        [cur] = self.sessions("curator")
        pid = int(cur["handle"].split(":")[1])
        dispatch.run_pass(self.reload(CURATOR_TIMEOUT="-1", KILL_GRACE="2"))
        self.assertEqual(self.sessions("curator")[0]["status"], "expired")
        self.assertTrue(testenv.wait_for(lambda: exited(pid)))
        self.assertEqual(self.expiry_reasons(), {cur["name"]: "timed out"})  # R89

    def expiry_reasons(self):
        """{session: reason} from the action log's `session expired` lines."""
        with open(self.cfg.action_log) as f:
            lines = [json.loads(line) for line in f if line.strip()]
        return {x["name"]: x.get("reason") for x in lines if x["command"] == "session expired"}

    @testenv.slow
    def test_dead_agent_is_expired_after_start_grace(self):
        self.start_loop()
        cfg = self.reload(LOOP_AGENT="true")
        dispatch.run_pass(cfg)
        from tenkm.launchers import process
        [cur] = self.sessions("curator")
        self.assertTrue(testenv.wait_for(lambda: process.alive(cfg, cur["handle"]) is False))
        dispatch.run_pass(self.reload(LOOP_AGENT="true", START_GRACE="0"))
        statuses = sorted(s["status"] for s in self.sessions("curator"))
        self.assertIn("expired", statuses)
        self.assertEqual(self.expiry_reasons(), {cur["name"]: "not running"})  # R89

    @testenv.slow
    def test_session_without_handle_only_times_out(self):
        self.start_loop()
        s = sessions.create(self.cfg, "curator")  # not launched by the Dispatcher
        dispatch.run_pass(self.cfg)
        with self.m() as m:
            self.assertEqual(m.get_row("session", s["name"])["status"], "active")
        dispatch.run_pass(self.reload(CURATOR_TIMEOUT="-1"))
        with self.m() as m:
            self.assertEqual(m.get_row("session", s["name"])["status"], "expired")
            self.assertTrue(any(s["name"] in i["title"] for i in m.list("issue")))

    @testenv.slow
    def test_unstoppable_sessions_are_expired_with_an_escalation(self):
        self.start_loop()
        for handle in ("pending:1", "process:42:", "nosuch:x"):
            with self.m() as m:
                m.db.execute("DELETE FROM sessions WHERE role = 'curator'")
            s = sessions.create(self.cfg, "curator")
            with self.m() as m:
                m.session_update(s["name"], {"handle": handle})
            dispatch.run_pass(self.reload(CURATOR_TIMEOUT="-1", LOOP_AGENT=""))
            with self.m() as m:
                self.assertEqual(m.get_row("session", s["name"])["status"], "expired")
                [issue] = [i for i in m.list("issue") if s["name"] in i["title"]]
                self.assertEqual((issue["severity"], issue["assignee_role"]), ("high", "operator"))

    @testenv.slow
    def test_unstopped_escalation_takes_the_next_escalation_number(self):  # R158
        self.start_loop()
        with self.m() as m:
            m.create("issue", {"type": "escalation", "title": "ESC4: an agent's question"})
            m.create("issue", {"type": "backlog", "title": "ESC9: not an escalation"})
            m.create("issue", {"type": "escalation", "title": "no number"})
        names = []
        for _ in range(2):
            with self.m() as m:
                m.db.execute("DELETE FROM sessions WHERE role = 'curator'")
            s = sessions.create(self.cfg, "curator")
            names.append(s["name"])
            with self.m() as m:
                m.session_update(s["name"], {"handle": "nosuch:x"})
            dispatch.run_pass(self.reload(CURATOR_TIMEOUT="-1", LOOP_AGENT=""))
        with self.m() as m:
            titles = {i["title"] for i in m.list("issue")}
        self.assertIn(f"ESC5: Agent may still be running: {names[0]}", titles)
        self.assertIn(f"ESC6: Agent may still be running: {names[1]}", titles)

    @testenv.slow
    def test_undecodable_prompt_still_launches(self):  # R151
        self.start_loop()
        with open(os.path.join(self.cfg.central, "loop", "prompts", "curator.md"), "ab") as f:
            f.write(b"\xff\xfe bad bytes\n")
        dispatch.run_pass(self.cfg)
        [cur] = self.sessions("curator")
        self.assertTrue(cur["handle"].startswith("process:"))
        with open(os.path.join(cur["working_directory"], "prompt.txt"), encoding="utf-8") as f:
            self.assertIn("\ufffd", f.read())

    def test_escalation_number_ignores_overlong_digits(self):  # R158
        self.start_loop()
        with self.m() as m:
            m.create("issue", {"type": "escalation", "title": "ESC" + "9" * 5000 + ": x"})
            m.create("issue", {"type": "escalation", "title": "ESC2: y"})
            self.assertEqual(dispatch.next_escalation(m), "ESC3")

    @testenv.slow
    def test_failed_prompt_write_closes_the_session(self):  # R151 H1
        self.start_loop()
        with mock.patch("tenkm.dispatch.open", side_effect=OSError("disk full"), create=True):
            self.assertEqual(dispatch.run_pass(self.cfg), 0)
        self.assertEqual(self.sessions("curator"), [])
        self.assertEqual([s["status"] for s in self.sessions("curator", closed=True)], ["expired"])
        self.assertEqual([n for n in os.listdir(self.root) if n.startswith("cycle")], [])
        dispatch.run_pass(self.cfg)  # the next pass launches normally
        [cur] = self.sessions("curator")
        self.assertTrue(cur["handle"].startswith("process:"))

    @testenv.slow
    def test_expiring_a_session_that_just_finished_is_harmless(self):
        self.start_loop()
        s = sessions.create(self.cfg, "curator")
        with self.m() as m:
            m.session_status(s["name"], "done")
        dispatch.Pass(self.cfg).expire(s["name"], "test")  # must not raise
        dispatch.Pass(self.cfg).expire("no-such-session", "test")

    @testenv.slow
    def test_agent_children_are_found_and_stopped(self):
        self.start_loop()
        cfg = self.reload(LOOP_AGENT="sleep 30 & sleep 30 & exit 0")
        dispatch.run_pass(cfg)
        [cur] = self.sessions("curator")
        self.assertTrue(testenv.wait_for(lambda: exited(int(cur["handle"].split(":")[1]))))
        from tenkm.launchers import process
        self.assertTrue(process.alive(cfg, cur["handle"]))  # leader gone, children alive
        self.assertTrue(process.stop(self.reload(KILL_GRACE="2"), cur["handle"]))
        self.assertFalse(process.alive(cfg, cur["handle"]))

    @testenv.slow
    def test_alive_check_ignores_timezone_and_locale(self):
        self.start_loop()
        dispatch.run_pass(self.cfg)
        [cur] = self.sessions("curator")
        from tenkm.launchers import process
        with mock.patch.dict(os.environ, TZ="Asia/Tokyo", LC_ALL="fr_FR.UTF-8"):
            self.assertTrue(process.alive(self.cfg, cur["handle"]))

    def test_missing_database_is_notified(self):
        os.remove(self.cfg.db)
        dispatch.run_pass(self.cfg)
        with open(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) as f:
            self.assertIn("database missing", f.read())

    def test_stopped_loop_starts_nothing_and_notifies_nothing(self):
        self.start_loop()
        with self.m() as m:
            m.loop_stop("blocked")
        dispatch.run_pass(self.cfg)
        self.assertEqual(self.sessions("curator"), [])
        self.assertFalse(os.path.exists(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")))

    def test_unreadable_database_notifies_and_starts_nothing(self):
        with open(self.cfg.db, "wb") as f:
            f.write(b"not a database" * 100)
        for suffix in ("-wal", "-shm"):
            if os.path.exists(self.cfg.db + suffix):
                os.remove(self.cfg.db + suffix)
        dispatch.run_pass(self.cfg)
        with open(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) as f:
            self.assertIn("database unreadable", f.read())

    def assert_unreadable_notice(self):
        self.assertEqual(dispatch.run_pass(self.cfg), 0)
        self.assertEqual(self.sessions_on_disk(), [])
        with open(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) as f:
            self.assertIn("database unreadable", f.read())

    def sessions_on_disk(self):
        return [n for n in os.listdir(self.root) if n.startswith("cycle")]

    def test_empty_database_notifies_and_starts_nothing(self):  # R300
        self.start_loop()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.cfg.db + suffix):
                os.remove(self.cfg.db + suffix)
        open(self.cfg.db, "w").close()
        self.assert_unreadable_notice()

    def test_uninitialised_database_notifies_and_starts_nothing(self):  # R300
        self.start_loop()
        with self.m() as m:
            m.db.execute("DELETE FROM loop")
        self.assert_unreadable_notice()
        with self.m() as m:
            self.assertEqual([s["role"] for s in m.list("session")], ["operator"])


class TestLaunchOrder(LoopCase):
    def test_a_due_auditor_launches_first(self):  # R325
        self.start_loop()
        order = []
        p = dispatch.Pass(self.reload(MAX_CONCURRENT_AGENTS="1"))
        with mock.patch.object(p, "auditor_due", return_value=True), \
                mock.patch.object(p, "launch", side_effect=lambda role: order.append(role) and False):
            p.run()
        self.assertEqual(order, ["auditor", "curator", "planner"])
        order.clear()
        with mock.patch.object(p, "auditor_due", return_value=False), \
                mock.patch.object(p, "launch", side_effect=lambda role: order.append(role) and False):
            p.run()
        self.assertEqual(order, ["curator", "planner"])

    @testenv.slow
    def test_at_one_agent_a_due_audit_gets_the_place(self):  # R325
        self.start_loop()
        self.close_cycle("2026-11-13T10:00:00Z")
        cfg = self.reload(MAX_CONCURRENT_AGENTS="1", AUDIT_CYCLES_LIMIT="1", AUDIT_TIME="")
        dispatch.run_pass(cfg)
        with self.m() as m:
            roles = [s["role"] for s in m.list("session", '{"status": "active"}')
                     if s["role"] != "operator"]
        self.assertEqual(roles, ["auditor"])

    def test_after_an_auditor_left_no_audit_it_goes_last(self):  # R325
        self.start_loop()
        self.close_cycle("2026-11-13T10:00:00Z")
        with self.m() as m:
            m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at) "
                         "VALUES ('a-1', 'auditor', 'expired', '2026-11-14T10:00:00Z', "
                         "'2026-11-14T11:00:00Z')")
        order = []
        p = dispatch.Pass(self.reload(AUDIT_CYCLES_LIMIT="1", AUDIT_TIME=""))
        with mock.patch.object(p, "launch", side_effect=lambda role: order.append(role) and False):
            p.run()
        self.assertEqual(order, ["curator", "planner", "auditor"])


class TestAuditorDue(LoopCase):
    def due(self, now, **overrides):
        p = dispatch.Pass(self.reload(**overrides), now=now)
        with self.m() as m:
            return p.auditor_due(m)

    def test_never_before_first_curated_cycle(self):
        now = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(self.due(now, AUDIT_TIME="07:00", AUDIT_TIMEZONE="Europe/Madrid"))

    def test_daily_time_in_timezone(self):
        self.close_cycle("2026-11-13T10:00:00Z")
        with self.m() as m:
            m.db.execute("INSERT INTO audits VALUES (1, '{}', 's', '2026-11-13T06:30:00Z')")
        madrid = {"AUDIT_TIME": "07:00", "AUDIT_TIMEZONE": "Europe/Madrid"}
        # 07:00 Madrid in November is 06:00 UTC.
        self.assertFalse(self.due(datetime(2026, 11, 14, 5, 59, tzinfo=timezone.utc), **madrid))
        self.assertTrue(self.due(datetime(2026, 11, 14, 6, 1, tzinfo=timezone.utc), **madrid))
        with self.m() as m:
            m.db.execute("INSERT INTO audits VALUES (2, '{}', 's', '2026-11-14T06:30:00Z')")
        self.assertFalse(self.due(datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc), **madrid))
        self.assertTrue(self.due(datetime(2026, 11, 15, 6, 1, tzinfo=timezone.utc), **madrid))

    def test_missed_trigger_from_yesterday_is_due_after_midnight(self):
        self.close_cycle("2026-11-12T10:00:00Z")
        with self.m() as m:
            m.db.execute("INSERT INTO audits VALUES (1, '{}', 's', '2026-11-12T06:30:00Z')")
        utc = {"AUDIT_TIME": "07:00", "AUDIT_TIMEZONE": "UTC"}
        self.assertTrue(self.due(datetime(2026, 11, 14, 0, 30, tzinfo=timezone.utc), **utc))

    def test_cycle_limit(self):
        self.close_cycle("2026-11-13T10:00:00Z")
        now = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(self.due(now, AUDIT_TIME="", AUDIT_CYCLES_LIMIT="2"))
        self.close_cycle("2026-11-13T11:00:00Z")
        self.assertTrue(self.due(now, AUDIT_TIME="", AUDIT_CYCLES_LIMIT="2"))

    def test_either_trigger_can_be_disabled(self):  # R146
        for _ in range(3):
            self.close_cycle("2026-11-13T11:00:00Z")
        now = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(self.due(now, AUDIT_TIME="", AUDIT_CYCLES_LIMIT="0"))
        self.assertTrue(self.due(now, AUDIT_TIME="", AUDIT_CYCLES_LIMIT="3"))
        self.assertTrue(self.due(now, AUDIT_TIME="07:00", AUDIT_TIMEZONE="UTC",
                                 AUDIT_CYCLES_LIMIT="0"))


if __name__ == "__main__":
    unittest.main()
