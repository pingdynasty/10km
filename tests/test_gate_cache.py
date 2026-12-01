"""R402: the Curator cache in gates (tenkm.gate.gate_env). CURATOR_CACHE and
CURATOR_CACHE_VAR are the loop's own settings, from loop.env, so gates read them
from the agent's environment, as they read the gates."""
import contextlib
import fcntl
import io
import os
import shlex
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from tenkm import config, configcmd, gate, sessions  # noqa: E402

# The gate writes what it sees as the cache variable (or "unset") to its scratch dir.
PROBE = 'printf %s "${PROJECT_CACHE-unset}" > "$SCRATCH_DIR/cache-var"'
LOOP_ENV = {"CURATOR_CACHE": ".10km/cache/curator", "CURATOR_CACHE_VAR": "PROJECT_CACHE"}


class TestCuratorCache(LoopCase):
    def session(self, role):
        """A session record with the given role, on an operator session's worktrees."""
        name = sessions.create(self.cfg, "operator", "alice")["name"]
        with self.m() as m:
            return dict(m.get_row("session", name), role=role)

    def gate_sees(self, session, **env):
        """What the gate's command saw as PROJECT_CACHE, run in env (a command of its
        own per role: a gate passed on the same tree is skipped)."""
        with mock.patch.dict(os.environ, env):
            command = f"{PROBE}  # {session['role']}"
            self.assertEqual(gate.run_gate(self.cfg, session, "project", command, 10)[0],
                             "passed")
        return testenv.read(os.path.join(session["working_directory"], "scratch", "cache-var"))

    def gate_env(self, session, **env):
        """gate_env for session in an environment of exactly env."""
        return gate.gate_env(self.cfg, session, "/s", env)

    def test_a_relative_cache_is_under_the_root_and_passed_to_a_curator(self):  # R402
        cache = os.path.join(self.cfg.root, ".10km", "cache", "curator")
        self.assertEqual(self.gate_sees(self.session("curator"), **LOOP_ENV), cache)
        self.assertTrue(os.path.isdir(cache))

    def test_no_other_session_gets_the_cache_even_from_its_environment(self):  # R402
        for role in ("worker", "planner", "auditor", "operator"):
            env = dict(LOOP_ENV, PROJECT_CACHE="/from/the/agent")
            self.assertEqual(self.gate_sees(self.session(role), **env), "unset", role)
        self.assertFalse(os.path.exists(os.path.join(self.cfg.root, ".10km", "cache")))

    def test_an_empty_cache_is_no_cache(self):  # R402
        env = dict(LOOP_ENV, CURATOR_CACHE="", PROJECT_CACHE="/from/the/agent")
        self.assertEqual(self.gate_sees(self.session("curator"), **env), "unset")

    def test_the_variable_is_the_loops_and_an_absolute_cache_stays(self):  # R402
        cache = os.path.join(self.root, "c")
        env = self.gate_env(self.session("curator"), CURATOR_CACHE=cache,
                       CURATOR_CACHE_VAR="OTHER_CACHE", PROJECT_CACHE="/agent")
        self.assertEqual((env["OTHER_CACHE"], env["SCRATCH_DIR"], env["PROJECT_CACHE"]),
                         (cache, "/s", "/agent"))  # only the named variable is the cache

    def test_no_variable_no_cache(self):  # R402
        env = self.gate_env(self.session("curator"), CURATOR_CACHE="/c", PROJECT_CACHE="/agent")
        self.assertEqual(env, {"CURATOR_CACHE": "/c", "PROJECT_CACHE": "/agent",
                               "SCRATCH_DIR": "/s"})
        self.assertFalse(os.path.exists("/c"))

    def test_a_variable_a_gate_cant_be_given_is_refused(self):  # R402
        curator = self.session("curator")
        for var in ("SCRATCH_DIR", "PATH", "LOOP_SESSION", "CURATOR_CACHE", "CURATOR_CACHE_VAR",
                    "A=B", "1X", "A B"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                env = self.gate_env(curator, CURATOR_CACHE=".10km/cache/c", CURATOR_CACHE_VAR=var,
                               PATH="/agent/bin")
            self.assertEqual((env["SCRATCH_DIR"], env["PATH"]), ("/s", "/agent/bin"), var)
            self.assertIn("without the Curator cache", err.getvalue(), var)
        self.assertFalse(os.path.exists(os.path.join(self.cfg.root, ".10km", "cache")))

    def test_a_cache_that_cant_be_made_fails_the_gate(self):  # R402
        blocker = os.path.join(self.root, "file")
        with open(blocker, "w"):
            pass
        session = self.session("curator")
        with mock.patch.dict(os.environ, CURATOR_CACHE=os.path.join(blocker, "cache"),
                             CURATOR_CACHE_VAR="PROJECT_CACHE"):
            state, log = gate.run_gate(self.cfg, session, "project", PROBE, 10)
        self.assertEqual(state, "failed")
        self.assertIn("the Curator cache", testenv.read(log))

    def lock_path(self):
        return os.path.join(self.cfg.root, ".10km", "cache", "curator.lock")

    def test_a_curator_run_holds_the_cache_lock_and_its_command_doesnt(self):  # R402
        probe = shlex.quote(sys.executable) + " -I -c " + shlex.quote(
            "import fcntl, os, sys\n"
            "fd = os.open(sys.argv[1], os.O_RDWR)\n"
            "try:\n    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); print('free')\n"
            "except BlockingIOError:\n    print('held')\n") + \
            f' {shlex.quote(self.lock_path())} > "$SCRATCH_DIR/lock"; ' \
            '{ [ -e /dev/fd/9 ] && echo fd9 || echo no-fd9; } > "$SCRATCH_DIR/fd"'
        session = self.session("curator")
        with mock.patch.dict(os.environ, LOOP_ENV):
            self.assertEqual(gate.run_gate(self.cfg, session, "project", probe, 60)[0],
                             "passed")
        scratch = os.path.join(session["working_directory"], "scratch")
        self.assertEqual(testenv.read(os.path.join(scratch, "lock")), "held\n")
        self.assertEqual(testenv.read(os.path.join(scratch, "fd")), "no-fd9\n")

    def test_runs_sharing_the_cache_take_turns(self):  # R402
        os.makedirs(os.path.dirname(self.lock_path()), exist_ok=True)
        fd = os.open(self.lock_path(), os.O_CREAT | os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)  # another run's turn
        curator, worker = self.session("curator"), self.session("worker")
        marker = os.path.join(curator["working_directory"], "scratch", "ran")
        command = 'touch "$SCRATCH_DIR/ran"'
        try:
            with mock.patch.dict(os.environ, LOOP_ENV):
                self.assertEqual(gate.run_gate(self.cfg, curator, "project", command, 0)[0],
                                 "running")
                self.assertFalse(os.path.exists(marker))  # waiting for its turn
                # A run without the cache doesn't wait for it.
                self.assertEqual(gate.run_gate(self.cfg, worker, "project", "true", 60)[0],
                                 "passed")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
        with mock.patch.dict(os.environ, LOOP_ENV):
            self.assertEqual(gate.run_gate(self.cfg, curator, "project", command,
                                           testenv.DEADLINE)[0], "passed")
        self.assertTrue(os.path.exists(marker))

    def test_the_cache_settings_are_the_loops_own(self):  # R14 R402
        self.assertLessEqual({"CURATOR_CACHE", "CURATOR_CACHE_VAR"}, set(config.LOOP_SETTINGS))
        caller = dict(LOOP_ENV, PATH="/caller")  # exported in the launching shell
        env, error = config.launch_env(self.cfg, caller)
        self.assertIsNone(error)
        self.assertNotIn("CURATOR_CACHE", env)
        self.assertNotIn("CURATOR_CACHE_VAR", env)
        with self.assertRaisesRegex(configcmd.ConfigError, "loop's own setting"):
            configcmd.check(self.cfg, "CURATOR_CACHE", "x")


if __name__ == "__main__":
    unittest.main()
