"""Requirements on scripts, repos and configuration not covered elsewhere."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from tenkm import config, presets, sessions, status  # noqa: E402


class TestStatus(LoopCase):
    @testenv.slow
    def test_report_shows_loop_cycle_sessions_and_issues(self):  # R10
        op = self.start_loop()
        with self.m() as m:
            m.create("issue", {"type": "escalation", "title": "help", "severity": "blocking",
                               "assignee_role": "operator"})
            answered = m.create("issue", {"type": "escalation", "title": "which way",
                                          "assignee_role": "operator"})
            m.update("issue", answered["id"], {"status": "answered", "resolution": "left"})
        text = status.report(self.cfg)
        # Inactive sessions read "<name>  started <time>  ran <duration>  <status>"
        # (R361); the operator's escalations and answered issues are listed (R394).
        self.assertRegex(text, rf"\n  {op}\s+started \S+\s+ran \S+\s+done\n")
        self.assertRegex(text, r"\[blocking\] help  raised \S+, open for \S+\n")  # R10
        for expected in ("Loop: running, phase plan, cycle 0",
                         "Open escalations to the operator: 1", "[blocking] help",
                         "Other open issues: 0", "issue1 [blocking] help",
                         "Answered, for the operator to resolve: 1",
                         "[low escalation] which way  answered ", "\nproject "):
            self.assertIn(expected, text)
        self.assertNotIn("empty cycles in a row", text)

    @testenv.slow
    def test_report_durations(self):  # R361
        self.start_loop()
        with self.m() as m:
            for name, role in (("op-run", "operator"), ("c1-w1", "worker")):
                m.db.execute("INSERT INTO sessions (name, role, cycle, status, started_at) "
                             "VALUES (?, ?, 1, 'active', '2026-11-15T18:00:00Z')", (name, role))
            m.db.execute("INSERT INTO sessions (name, role, cycle, status, started_at, ended_at) "
                         "VALUES ('c1-w2', 'worker', 1, 'done', '2026-11-15T18:00:00Z', NULL)")
        text = status.report(self.reload(WORKER_TIMEOUT="5400"), now="2026-11-15T18:45:00Z")
        self.assertRegex(text, r"\n  op-run\s+started \S+\s+running for 45m\s")   # no time-out
        self.assertRegex(text, r"\n  c1-w1\s+started \S+\s+running for 45m of 1h30m\s")
        self.assertRegex(text, r"\n  c1-w2\s+started \S+\s+ran \?\s+done\n")   # no end recorded

    @testenv.slow
    def test_report_times_are_local_and_elapsed(self):  # R10 R361
        """Fixed clock and zone: the target output of backlog 3e2f9550."""
        op = self.start_loop()
        with self.m() as m:
            planner = "cycle1-planner-48y3tkot"
            m.db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at) "
                         "VALUES (?, 'planner', 1, 'active', ?, ?)",
                         (planner, "process:20940:Sun Nov 15 19:47:11 2026", "2026-11-15T18:47:00Z"))
            m.cycle_create({"headline": "PH1: DEL2 and DEL3",
                            "tasks": [{"shortname": "msm-fixes", "instructions": "x",
                                       "branch": planner}]})
            audit = m.create("audit", {"period": {"from": 1, "to": 1}, "summary": "s"})
            m.db.execute("UPDATE cycles SET planned_at = '2026-11-15T18:35:00Z'")
            m.db.execute("UPDATE sessions SET started_at = '2026-11-14T21:00:00Z', "
                         "ended_at = '2026-11-14T22:05:00Z' WHERE name = ?", (op,))
            m.db.execute("UPDATE audits SET created_at = '2025-11-14T22:05:00Z' WHERE id = ?",
                         (audit["id"],))
            m.db.execute("UPDATE loop SET empty_cycles = 1")
        project = self.cfg.repo_path("project")
        env = dict(os.environ, GIT_COMMITTER_DATE="2026-11-15T17:53:10Z",
                   GIT_AUTHOR_DATE="2026-11-15T17:53:10Z")
        subprocess.run(["git", "-C", project, "commit", "-q", "--allow-empty", "-m",
                        "Metrics: skip control characters"], env=env, check=True)
        text = status.report(self.cfg, now="2026-11-15T18:47:10Z",
                             tz=timezone(timedelta(hours=1), "CET"))
        lines = text.splitlines()
        self.assertEqual(lines[0], "project loop, Nov 15 19:47 CET")
        self.assertEqual(lines[1], "Loop: running, phase plan, cycle 1, "
                                   "1 empty cycle in a row")
        self.assertIn("Cycle 1 (open, planned 19:35, 12m ago):\n  PH1: DEL2 and DEL3\n"
                      "  waiting  msm-fixes", text)
        self.assertRegex(text, rf"\n  {planner}\s+started 19:47\s+running for 10s of 1h\s+pid 20940\n")
        self.assertRegex(text, rf"\n  {op}\s+started Nov 14 22:00\s+ran 1h5m\s+done\n")
        self.assertIn("Audits: 1, last Nov 14 2025 23:05, 365d20h ago", text)
        self.assertRegex(text, r"\nRepository\s+Branch\s+Commit\s+When\s+Message\n")
        self.assertRegex(text, r"\nproject\s+main\s+[0-9a-f]{7,}\s+54m ago\s+"
                               r"Metrics: skip control characters")
        self.assertNotIn("Main:", text)
        self.assertRegex(lines[-1], r"^10km \d+\.\d+\.\d+ \(([0-9a-f]{7}|unknown)\)$")  # R396
        self.assertEqual(lines[-2], "")

    @testenv.slow
    def test_report_replaces_terminal_escapes(self):  # R10
        self.start_loop()
        with self.m() as m:
            m.create("issue", {"type": "escalation", "title": "red \x1b[31m\x07",
                               "assignee_role": "operator"})
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "commit", "-q",
                        "--allow-empty", "-m", "clear \x1b[2J"], check=True)
        text = status.report(self.cfg)
        self.assertIn("red ?[31m?", text)
        self.assertIn("clear ?[2J", text)
        self.assertNotIn("\x1b", text)

    def test_empty_cycles_plural(self):  # R10
        self.start_loop()
        with self.m() as m:
            m.db.execute("UPDATE loop SET empty_cycles = 3")
        self.assertIn("cycle 0, 3 empty cycles in a row", status.report(self.cfg))


class TestCentralConfig(LoopCase):
    def test_launches_source_loop_env_from_the_central_loop_worktree(self):  # R14 R15
        path = os.path.join(self.cfg.central, "loop", "loop.env")
        self.assertEqual(config.loop_env_path(self.root), path)
        with open(path, "a") as f:
            f.write('GATE_WAIT=12\nPROJECT_TOOL="from central"\n')
        cfg = config.load()
        self.assertNotIn("GATE_WAIT", cfg)  # 10km's commands don't read it
        self.assertEqual(config.launch_env(cfg, {})[0]["PROJECT_TOOL"], "from central")
        worktree = sessions.create(cfg, "operator", "alice")["working_directory"]
        with open(os.path.join(worktree, "loop", "loop.env"), "a") as f:
            f.write("GATE_WAIT=99\n")  # a session's change: not used until merged
        self.assertEqual(config.launch_env(cfg, {})[0]["GATE_WAIT"], "12")

    def test_unset_agent_commands_are_empty(self):  # R153
        cfg = config.Config()
        self.assertEqual((cfg.agent_command("worker"), cfg.agent_command("operator")), ("", ""))

    def test_presets_are_operator_settings(self):  # R153
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        with open(self.cfg.store_path, "w") as f:
            json.dump(presets.settings("kiro"), f)
        with mock.patch.dict(os.environ, LOOP_AGENT="mine"):  # the environment sets none
            cfg = config.load()
        self.assertEqual(cfg.agent_command("worker"), presets.command("kiro", "LOOP_AGENT"))
        self.assertEqual(self.reload(LOOP_AGENT="mine").agent_command("worker"), "mine")

    def test_agent_command_per_role_falls_back_to_loop_agent(self):  # R28
        cfg = self.reload(LOOP_AGENT="loop-agent", WORKER_AGENT="worker-agent",
                          OPERATOR_AGENT="operator-agent")
        self.assertEqual([cfg.agent_command(r) for r in ("worker", "planner", "operator")],
                         ["worker-agent", "loop-agent", "operator-agent"])


class TestStatePaths(unittest.TestCase):
    def test_database_and_action_log_are_at_the_configured_paths(self):  # R13 R27
        with tempfile.TemporaryDirectory() as tmp:
            root, state = os.path.join(tmp, "root"), os.path.join(tmp, "state")
            os.makedirs(root)
            env = dict(os.environ, LOOP_ROOT=root, MSM_DB=os.path.join(state, "x.db"))

            def msm(*args, **extra):
                subprocess.run([os.path.join(testenv.BIN, "msm"), *args], env=dict(env, **extra),
                               check=True, capture_output=True)

            msm("init")
            msm("issue", "create", '{"type": "backlog", "title": "t"}')
            self.assertEqual(os.listdir(root), [])
            self.assertIn("x.db", os.listdir(state))
            with open(os.path.join(state, "actions.log")) as f:
                line = json.loads(f.read().splitlines()[-1])
            self.assertEqual((line["command"], line["session"]), ("issue create", None))
            self.assertRegex(line["at"], r"^\d{4}-\d\d-\d\dT")
            log = os.path.join(tmp, "elsewhere.log")
            msm("issue", "create", '{"type": "backlog", "title": "u"}', MSM_LOG=log)
            self.assertTrue(os.path.exists(log))


@testenv.slow
class TestCommitTrailer(LoopCase):
    def test_commits_carry_a_loop_session_trailer(self):  # R24 R25
        name = sessions.create(self.cfg, "operator", "mars")["name"]
        wt = os.path.join(self.root, name, "project")
        trailers = []
        for extra in ({}, {"LOOP_SESSION": "cycle9-worker1-abcdefgh"}):
            subprocess.run(["git", "-C", wt, "commit", "-q", "--allow-empty", "-m", "change"],
                           check=True, env=dict(os.environ, **extra))
            trailers.append(subprocess.run(
                ["git", "-C", wt, "log", "-1", "--format=%(trailers:key=Loop-Session,valueonly)"],
                check=True, capture_output=True, text=True).stdout.strip())
        self.assertEqual(trailers, [name, "cycle9-worker1-abcdefgh"])

    def test_no_trailer_on_the_curated_branch_outside_a_session(self):  # R24
        # The hook itself, in a repo whose curated branch isn't called main.
        hook = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "hooks", "prepare-commit-msg")
        repo = tempfile.mkdtemp(dir=self.tmp.name)
        env = dict(testenv.clean_env(), **testenv.HOST_GIT_OFF)  # no LOOP_SESSION, no host git config
        git = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, env=env)
        git("init", "-q")  # no -b: older gits (README: 2.26+) lack it
        git("config", "tenkm.curatedBranch", "trunk")
        trailers = []
        for branch in ("trunk", "main"):
            git("checkout", "-q", "-B", branch)
            msg = os.path.join(repo, "msg")
            with open(msg, "w") as f:
                f.write("change\n")
            subprocess.run([hook, msg], cwd=repo, check=True, env=env)
            with open(msg) as f:
                trailers.append("Loop-Session: " + branch in f.read())
        self.assertEqual(trailers, [False, True])  # main is just another branch here


if __name__ == "__main__":
    unittest.main()
