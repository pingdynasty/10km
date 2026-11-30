"""Tests for the tenkm library: migration, config, notify, sessions, dispatch.

Run: python3 -m unittest discover tests
"""
import json
import os
import shutil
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
from tenkm import (config, configcmd, create, dispatch, doctor, init, notify,  # noqa: E402
                   opsessions, sessions, msm)


class LoopCase(unittest.TestCase):
    """A fresh loop root with a database and repos, and the env pointing at it."""

    env = {}

    def setUp(self):
        # The process launcher deliberately leaves agents running when it returns.
        warnings.filterwarnings("ignore", "subprocess .* is still running", ResourceWarning)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "root")
        env = dict(testenv.GIT_ID, **testenv.HOST_GIT_OFF, LOOP_ROOT=self.root,
                   LOOP_AGENT="sleep 30", NOTIFY_CMD="")
        self.patch = mock.patch.dict(os.environ, dict(env, **self.env))
        self.patch.start()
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
        with mock.patch.dict(os.environ, overrides):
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
    def test_environment_overrides_config(self):
        self.assertEqual(self.cfg.int("MAX_TASKS_PER_CYCLE", 9), 0)
        self.assertEqual(self.reload(MAX_TASKS_PER_CYCLE="7").int("MAX_TASKS_PER_CYCLE", 0), 7)
        self.assertEqual(self.cfg.repos(), ["loop", "project"])
        self.assertEqual(self.reload(WORKER_TIMEOUT="5").timeout("worker"), 5)
        self.assertEqual(self.cfg.timeout("planner"), 3600)


class TestHostEnv(LoopCase):
    def write_host_env(self, text):
        with open(config.host_env_path(self.root), "w") as f:
            f.write(text)

    def test_host_env_is_read_first_and_exported(self):  # R338
        self.write_host_env('MAX_TASKS_PER_CYCLE="${MAX_TASKS_PER_CYCLE-4}"\n'
                            'HOST_TOOL="${HOST_TOOL-/opt/tool}"\n')
        os.environ.pop("HOST_TOOL", None)
        cfg = config.load()
        self.assertEqual(cfg.int("MAX_TASKS_PER_CYCLE", 0), 4)  # over config.env's 0
        self.assertEqual(os.environ["HOST_TOOL"], "/opt/tool")  # agents and gates get it
        self.assertNotIn("DISPATCH_INTERVAL", set(os.environ) - set(self.patch.values))
        cfg = self.reload(MAX_TASKS_PER_CYCLE="7", HOST_TOOL="/usr/bin/tool")
        self.assertEqual(cfg.int("MAX_TASKS_PER_CYCLE", 0), 7)  # the environment wins
        self.assertEqual(cfg["HOST_TOOL"], "/usr/bin/tool")

    def test_broken_host_env_is_reported(self):  # R338
        self.write_host_env("exit 3\n")
        cfg = config.load()
        self.assertIn("host.env failed", cfg["TENKM_CONFIG_ERROR"])


class TestShellDefault(unittest.TestCase):
    def test_any_path_is_written_to_read_back_exactly(self):  # R385
        values = ["/a b:/x$y:/q\"r:/b\\s:/t`t:~/h:/s*:/n!", "/sq'x:/br}c:/n\nl", ""]
        for value in values:
            line = create.shell_default("AGENT_PATH", value)
            for sh in [s for s in ("bash", "zsh") if shutil.which(s)]:
                p = subprocess.run([shutil.which(sh), "-c", line + '; printf %s "$AGENT_PATH"'],
                                   env={}, capture_output=True, text=True)
                self.assertEqual(p.stdout, value, f"{sh}: {line}")
            p = subprocess.run(["bash", "-c", line + '; printf %s "$AGENT_PATH"'],
                               env={"AGENT_PATH": "/env"}, capture_output=True, text=True)
            self.assertEqual(p.stdout, "/env")  # the environment overrides it


class TestAgentPath(LoopCase):
    """R386-R389 without launching agents: the PATH agents' environments get."""

    def write_host_env(self, *lines):
        with open(config.host_env_path(self.root), "w") as f:
            f.write("\n".join(lines) + "\n")

    def test_bins_then_own_bin_then_agent_path_else_the_callers(self):  # R386 R387
        cfg = self.reload(AGENT_PATH="/pinned:/usr/bin")
        self.assertEqual(config.agent_path(cfg, ("/front",), "/caller"), "/front:/pinned:/usr/bin")
        own = os.path.join(self.root, ".10km", "bin")
        os.makedirs(own)
        self.assertEqual(config.agent_path(cfg, ("/front",), "/caller"),
                         os.pathsep.join(["/front", own, "/pinned:/usr/bin"]))
        os.environ.pop("AGENT_PATH", None)
        self.assertEqual(config.agent_path(config.load(), ("/front",), "/caller"),
                         os.pathsep.join(["/front", own, "/caller"]))

    def test_agent_environments_get_it_and_are_marked(self):  # R386 R387
        loop_bin = os.path.join(self.cfg.repo_path("loop"), "bin")
        caller = os.environ["PATH"]
        pinned = "/pinned" + os.pathsep + caller
        with mock.patch.dict(os.environ, {config.PINNED: "1"}):
            cfg = self.reload(AGENT_PATH=pinned)
            env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
            self.assertEqual(env["PATH"], os.pathsep.join([loop_bin, config.BIN, pinned]))
            self.assertEqual(env[config.PINNED], "1")
            env = opsessions.operator_env(cfg, "s1", base={"PATH": "/caller"})
            self.assertEqual(env["PATH"], os.pathsep.join([loop_bin, pinned]))
            self.assertEqual(env[config.PINNED], "1")
            os.environ.pop("AGENT_PATH", None)
            cfg = config.load()
            env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
            self.assertEqual(env["PATH"], os.pathsep.join([loop_bin, config.BIN, caller]))
            self.assertNotIn(config.PINNED, env)
            env = opsessions.operator_env(cfg, base={"PATH": "/caller", config.PINNED: "1"})
            self.assertEqual(env["PATH"], os.pathsep.join([loop_bin, "/caller"]))
            self.assertNotIn(config.PINNED, env)      # not inherited without AGENT_PATH

    def test_a_command_in_a_pinned_agent_keeps_its_path(self):  # R389
        start = os.environ["PATH"]
        self.write_host_env('PATH="/host/tools:$PATH"',
                            create.shell_default("AGENT_PATH", "/pinned" + os.pathsep + start))
        os.environ.pop("AGENT_PATH", None)
        cfg = config.load()                            # run-loop
        self.assertEqual(os.environ["PATH"], "/host/tools:" + start)
        env = dispatch.Pass(cfg).agent_env("s1", "/p", "hi")
        self.assertTrue(env["PATH"].endswith(os.pathsep + "/pinned" + os.pathsep + start))
        with mock.patch.dict(os.environ, env, clear=True):
            config.load()                              # e.g. `10km gate` in the agent
            self.assertEqual(os.environ["PATH"], env["PATH"])
        env.pop(config.PINNED)
        with mock.patch.dict(os.environ, env, clear=True):
            config.load()                              # unpinned: host.env's PATH applies
            self.assertEqual(os.environ["PATH"], "/host/tools:" + env["PATH"])

    def test_an_edit_applies_to_the_next_load(self):  # R386
        self.write_host_env('AGENT_PATH="${AGENT_PATH-/old}"')
        os.environ.pop("AGENT_PATH", None)
        self.assertEqual(config.load()["AGENT_PATH"], "/old")   # run-loop exports it
        self.write_host_env('AGENT_PATH="${AGENT_PATH-/new}"')
        self.assertEqual(config.load()["AGENT_PATH"], "/new")   # the next pass reads it

    def test_doctor_suggests_the_path_the_command_started_with(self):  # R388
        self.write_host_env('PATH="/host/tools:$PATH"')
        start = os.environ["PATH"]
        os.environ.pop("AGENT_PATH", None)
        [(status, _, detail)] = doctor.check_agent_path(config.load())
        self.assertEqual(status, doctor.WARN)
        self.assertTrue(detail.endswith(create.shell_default("AGENT_PATH", start)), detail)

    def test_config_set_refuses_it_as_a_host_setting(self):  # R372
        with self.assertRaises(configcmd.ConfigError) as e:
            configcmd.check(self.cfg, "AGENT_PATH", "/x")
        self.assertIn("is a host setting: set it in", str(e.exception))


class TestStatePaths(LoopCase):
    def test_relative_state_paths_are_under_the_loop_root(self):
        names = ("MSM_DB", "MSM_LOG", "USAGE_LOG")
        with mock.patch.dict(os.environ, dict(zip(names, ("s/db", "s/log", "s/usage")))):
            cfg = config.load()
            for name, path in zip(names, ("s/db", "s/log", "s/usage")):
                self.assertEqual(cfg[name], os.path.join(self.root, path))
                self.assertEqual(os.environ[name], cfg[name])
            self.assertEqual((cfg.db, cfg.action_log), (cfg["MSM_DB"], cfg["MSM_LOG"]))


class TestBrokenConfig(LoopCase):
    def test_syntax_error_and_exit_are_reported(self):
        for text in ("MAX_TASKS_PER_CYCLE=2\nif then\n", "exit 0\n"):
            path = os.path.join(self.tmp.name, "bad.env")
            with open(path, "w") as f:
                f.write(text)
            cfg = self.reload(LOOP_CONFIG=path)
            self.assertIn("TENKM_CONFIG_ERROR", cfg)
            self.assertEqual(cfg.root, self.root)
            self.assertIn("PATH", cfg)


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

    def test_git_failure_rolls_back(self):
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "config",
                        "tenkm.defaultBranch", "no-such-branch"], check=True)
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
        s = sessions.create(self.cfg, "operator", "venus", setup=setup)
        self.assertTrue(os.path.isdir(os.path.join(s["working_directory"], "extra")))

    def test_detached_central_head_still_branches_from_main(self):
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "checkout", "-q", "--detach"],
                       check=True)
        s = sessions.create(self.cfg, "operator", "mars")  # main was recorded at init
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
