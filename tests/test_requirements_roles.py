"""Requirements on issues and roles, the State Machine and configuration not
covered elsewhere."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_curate import CurateCase  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_requirements_msm import MSM, MsmCase  # noqa: E402
from test_scripts import ScriptCase  # noqa: E402
from tenkm import config, curate, dispatch, msm, presets, sessions  # noqa: E402


class TestPlannerFinish(MsmCase):
    """R196: the Planner's step 8 form, create && done (the prompt's phrase is checked by
    the conformance map): a failed create leaves the session open."""

    def finish(self, planner, data):
        """The prompt's step 8 command, run as the Planner; its exit status."""
        bin_dir = os.path.dirname(os.path.abspath(MSM))
        env = dict(self.env, LOOP_SESSION=planner,
                   PATH=bin_dir + os.pathsep + self.env.get("PATH", ""))
        return subprocess.run(["sh", "-c", 'msm cycle create "$1" && msm session done "$2"',
                               "sh", json.dumps(data), planner],
                              env=env, capture_output=True).returncode

    def test_a_failed_create_leaves_the_planner_session_open(self):
        self.ok("loop", "start")
        planner = self.ok("session", "create", "planner")["name"]
        task = {"shortname": "a", "instructions": "do a", "branch": planner}
        self.assertNotEqual(self.finish(planner, {"planner_session": planner,
                                                  "tasks": [task]}), 0)  # no headline
        self.assertEqual(self.ok("session", "get", planner)["status"], "active")
        self.assertEqual((self.loop()["phase"], self.ok("cycle", "list")), ("plan", []))
        self.assertEqual(self.finish(planner, {"planner_session": planner, "headline": "h",
                                               "tasks": [task]}), 0)  # fixed and run again
        self.assertEqual(self.ok("session", "get", planner)["status"], "done")
        self.assertEqual(self.loop()["phase"], "execute")
        self.assertEqual([c["id"] for c in self.ok("cycle", "list")], [1])


class TestPlannerStops(CurateCase):
    """R404: a Planner that finds no work can proceed, whether it waits on the
    operator, on something outside the loop or on nothing (the project is done),
    raises a blocking escalation and stops the loop, creating no cycle."""

    def empty_cycle_curated(self):
        """Start the loop, plan an empty cycle and curate it: phase plan again."""
        with self.m() as m:
            m.loop_start()
            planner = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create({"planner_session": planner, "headline": "h", "tasks": []})
            m.session_status(planner, "done")
        with self.m() as m:
            curator = m.session_create("curator")["name"]
        with msm.transaction(self.cfg.db, caller=curator) as m:
            m.cycle_curate({"curator_session": curator, "report": "r", "tasks": []})
            m.session_status(curator, "done")
            self.assertEqual(m.loop_get()["phase"], "plan")

    def stopping_planner(self, planner, reason="blocked", title="blocked: waiting on issue1"):
        """Planner step 3: the blocking escalation, the stop, done. Returns the issue."""
        with msm.transaction(self.cfg.db, caller=planner) as m:
            esc = m.create("issue", {
                "type": "escalation", "title": title, "description": "What it waits for.",
                "assignee_role": "operator", "severity": "blocking"})
            m.loop_stop(reason)
            m.session_status(planner, "done")
        return esc

    def resolve_and_resume(self, esc):
        with self.m() as m:  # the operator resolves it and resumes
            m.update("issue", esc["id"], {"status": "resolved", "resolution": "go on"})
            m.loop_resume()

    def test_planner_stops_the_loop_without_a_cycle_until_the_operator_answers(self):
        # R404 R196 R109 R313
        self.check_stop("blocked", "blocked: waiting on issue1", waiting_on=[
            {"type": "escalation", "title": "Which API?", "assignee_role": "operator",
             "severity": "high"}])

    def test_waiting_outside_the_loop_stops_it_blocked(self):  # R404 R313
        self.check_stop("blocked", "blocked: the staging service is down; check its status page")

    def test_a_done_project_stops_it_done(self):  # R404 R313
        self.check_stop("done", "done: every deliverable is met")

    def check_stop(self, reason, title, waiting_on=()):
        """A Planner stops the loop with reason and an escalation titled title, the
        issues waiting_on open: no cycle, phase plan, nothing launched until the
        operator resolves it and resumes; then a new Planner plans."""
        launched = []

        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            @staticmethod
            def launch(cfg, session, role, env, log_path):
                launched.append((role, session["name"]))
                return f"fake:{session['name']}"

            alive = staticmethod(lambda cfg, handle: True)
            stop = staticmethod(lambda cfg, handle: True)

        def dispatch_pass():
            with mock.patch("tenkm.launchers.get", return_value=Launcher), \
                    redirect_stdout(StringIO()):
                dispatch.Pass(self.cfg).run()
            return [name for role, name in launched if role == "planner"]

        self.empty_cycle_curated()
        with self.m() as m:
            for issue in waiting_on:
                m.create("issue", issue)
            planner = m.session_create("planner")["name"]
        esc = self.stopping_planner(planner, reason, title)
        with self.m() as m:
            loop = m.loop_get()
            self.assertEqual((loop["phase"], loop["stopped"], loop["reason"]),
                             ("plan", 1, reason))
            self.assertEqual(loop["current_cycle"], 1)
            self.assertEqual([c["id"] for c in m.list("cycle")], [1])  # no new cycle
            self.assertEqual(m.get_row("session", planner)["status"], "done")
            issue = m.get_row("issue", esc["id"])
            self.assertEqual((issue["status"], issue["severity"], issue["assignee_role"],
                              issue["assigner_role"]),
                             ("open", "blocking", "operator", "planner"))
        self.assertEqual(launched, [])
        dispatch_pass()
        self.assertEqual(launched, [])  # stopped: nothing is launched
        with self.m() as m:
            with self.assertRaises(msm.MSMError) as e:
                m.loop_resume()
            self.assertEqual(e.exception.code, msm.EPERM)
        self.resolve_and_resume(esc)
        [next_planner] = dispatch_pass()
        self.assertNotEqual(next_planner, planner)
        with self.m() as m:
            self.assertEqual(m.get_row("session", next_planner)["status"], "active")
            self.assertEqual(m.loop_get()["phase"], "plan")

    def next_cycle_curation(self, named):
        """A Planner stops the loop; after the resume the next Planner plans the next
        cycle, naming named(itself) as its planner_session (None: omitted). Returns
        (stopped, planner, removed by prepare, selected)."""
        self.empty_cycle_curated()
        stopped = sessions.create(self.cfg, "planner")["name"]  # with worktrees
        esc = self.stopping_planner(stopped)
        with self.m() as m:  # it ended before the next cycle is planned, not by the clock
            m.db.execute("UPDATE sessions SET ended_at = '2000-01-01T00:00:00Z' "
                         "WHERE name = ?", (stopped,))
        self.resolve_and_resume(esc)
        planner = sessions.create(self.cfg, "planner")["name"]
        with self.m() as m:
            self.assertEqual(m.get_row("session", stopped)["cycle"],
                             m.get_row("session", planner)["cycle"])  # both cycle 2
        data = {"headline": "h", "tasks": []}
        if named(planner) is not None:
            data["planner_session"] = named(planner)
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create(data)
            m.session_status(planner, "done")
            self.assertEqual(m.loop_get()["phase"], "curate")
        cur = self.curator()
        with self.as_session(cur):
            removed = curate.prepare(self.cfg)["removed"]
            selected = [s["name"] for s in curate.select(self.cfg)]
        return stopped, planner, removed, selected

    def test_the_next_cycles_curation_sees_only_its_own_planner(self):  # R208 R213 R404
        stopped, planner, removed, selected = self.next_cycle_curation(lambda p: p)
        self.assertIn(stopped, removed)
        self.assertNotIn(planner, removed)
        self.assertEqual(selected, [planner])
        self.assertFalse(os.path.exists(os.path.join(self.root, stopped)))
        self.assertTrue(os.path.exists(os.path.join(self.root, planner)))
        with self.m() as m:
            self.assertTrue(m.get_row("session", stopped)["closed"])
            self.assertFalse(m.get_row("session", planner)["closed"])

    def assert_keeps_its_planner(self, named):
        """msm doesn't check planner_session: the cycle's Planner is told by when it
        ended, not by the name the cycle gives."""
        stopped, planner, removed, selected = self.next_cycle_curation(named)
        self.assertIn(stopped, removed)
        self.assertNotIn(planner, removed)
        self.assertEqual(selected, [planner])
        self.assertTrue(os.path.exists(os.path.join(self.root, planner)))

    def test_a_cycle_naming_no_planner_keeps_its_planner(self):  # R208 R213
        self.assert_keeps_its_planner(lambda p: None)

    def test_a_cycle_naming_another_planner_keeps_its_planner(self):  # R208 R213
        self.assert_keeps_its_planner(lambda p: p + "x")


FAKE_CLAUDE = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done >"$ARGS_FILE"
"""


class TestHarnessSessionName(unittest.TestCase):
    """The Claude Code preset's agent commands, run as the launchers run them."""

    def run_default(self, role, **env):
        """Run the preset's command for role with a fake claude; its argv."""
        with tempfile.TemporaryDirectory() as tmp:
            claude = os.path.join(tmp, "claude")
            with open(claude, "w") as f:
                f.write(FAKE_CLAUDE)
            os.chmod(claude, 0o755)
            base = dict(os.environ)
            command = presets.command("claude", "OPERATOR_AGENT" if role == "operator"
                                      else "LOOP_AGENT")
            args = os.path.join(tmp, "args")
            run_env = dict(base, PATH=tmp + os.pathsep + base.get("PATH", ""),
                           ARGS_FILE=args, **env)
            subprocess.run(["bash", "-c", command], env=run_env, check=True)
            with open(args) as f:
                return f.read().splitlines()

    def assertNamed(self, argv, name):
        self.assertIn("-n", argv)
        self.assertEqual(argv[argv.index("-n") + 1], name)

    def test_agent_sessions_are_named_after_the_loop_session(self):  # R26
        argv = self.run_default("worker", SESSION="cycle1-worker1-abcd", FIRST_MESSAGE="go")
        self.assertNamed(argv, "cycle1-worker1-abcd")
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(argv[-2:], ["-p", "go"])

    def test_operator_sessions_are_named_and_kickoff_is_not(self):  # R26
        argv = self.run_default("operator", SESSION="operator1-mars", ONE_SHOT="1",
                                FIRST_MESSAGE="hi")
        self.assertNamed(argv, "operator1-mars")
        self.assertEqual(argv[-2:], ["-p", "hi"])
        # Kickoff is not named; it runs, as every operator agent, without permission checks (M79).
        self.assertEqual(self.run_default("operator"), ["--dangerously-skip-permissions"])


class IssueCase(MsmCase):
    def as_session(self, name, *args):
        """Run msm as session name; return (exit code, output)."""
        env, self.env = self.env, dict(self.env, LOOP_SESSION=name)
        try:
            rc, out, _ = self.run_msm(*args)
        finally:
            self.env = env
        return rc, out

    def as_ok(self, name, *args):
        rc, out = self.as_session(name, *args)
        self.assertEqual(rc, 0, f"msm {' '.join(map(str, args))} as {name} failed with {rc}")
        return out


class TestIssueTypes(IssueCase):
    def test_an_issue_type_is_any_label_never_empty(self):  # R174 R84
        for kind in ("escalation", "backlog", "question"):
            issue = self.ok("issue", "create", json.dumps({"type": kind, "title": kind}))
            self.assertEqual(issue["type"], kind)
        for kind in ("", "  ", None, 3):
            self.fails(1, "issue", "create", json.dumps({"type": kind, "title": "t"}))
        self.fails(1, "issue", "create", '{"title": "no type"}')
        self.fails(1, "issue", "update", "1", '{"type": "backlog"}')
        self.assertEqual(sorted(i["type"] for i in self.ok("issue", "list")),
                         ["backlog", "escalation", "question"])
        self.assertEqual([i["id"] for i in self.ok("issue", "list", '{"type": "question"}')], [3])

    def test_agents_and_operators_create_backlog_items(self):  # R179
        self.ok("loop", "start")
        self.plan("a")
        worker = self.ok("session", "create", "worker")["name"]
        operator = self.ok("session", "create", "operator", "mars")["name"]
        for name in (worker, operator):
            rc, issue = self.as_session(name, "issue", "create", json.dumps(
                {"type": "backlog", "title": f"from {name}", "urgent_if": "later"}))
            self.assertEqual(rc, 0)
            self.assertEqual((issue["assigner_session"], issue["status"]), (name, "open"))
        self.ok("issue", "create", '{"type": "backlog", "title": "from the operator\'s shell"}')
        self.assertEqual(len(self.ok("issue", "list", '{"type": "backlog"}')), 3)


class TestIssueLifecycle(IssueCase):
    def setUp(self):
        super().setUp()
        self.ok("loop", "start")
        self.planner = self.plan("a", done=False)
        self.auditor = self.ok("session", "create", "auditor")["name"]

    def answered_for(self, role):
        return [i["id"] for i in self.ok("issue", "list", json.dumps(
            {"status": "answered", "assigner_role": role}))]

    def test_status_goes_open_answered_resolved(self):  # R314 R315 R317
        issue = self.as_ok(self.planner, "issue", "create", json.dumps(
            {"type": "escalation", "title": "which way", "assignee_role": "auditor"}))
        self.assertEqual((issue["status"], issue["assigner_session"], issue["assigner_role"]),
                         ("open", self.planner, "planner"))
        answered = self.as_ok(self.auditor, "issue", "update", issue["id"], json.dumps(
            {"status": "answered", "resolution": "left"}))
        self.assertEqual((answered["status"], answered["resolution"]), ("answered", "left"))
        self.assertIsNotNone(answered["answered_at"])
        self.assertIsNone(answered["resolved_at"])
        # The raising role finds it; other roles, and unknown ones, don't.
        self.assertEqual(self.answered_for("planner"), [issue["id"]])
        self.assertEqual(self.answered_for("auditor"), [])
        self.assertEqual(self.answered_for("nobody"), [])
        resolved = self.as_ok(self.planner, "issue", "update", issue["id"],
                              '{"status": "resolved"}')
        self.assertEqual((resolved["status"], resolved["resolution"]), ("resolved", "left"))
        self.assertEqual(resolved["answered_at"], answered["answered_at"])
        self.assertIsNotNone(resolved["resolved_at"])
        self.assertEqual(self.answered_for("planner"), [])

    def test_operator_answers_operator_escalations(self):  # R316
        self.ok("session", "done", self.planner)
        worker = self.ok("session", "create", "worker")["name"]
        issue = self.as_ok(worker, "issue", "create", json.dumps(
            {"type": "escalation", "title": "need a key", "assignee_role": "operator"}))
        self.assertEqual(issue["assigner_role"], "worker")
        operator = self.ok("session", "create", "operator", "mars")["name"]
        self.as_ok(operator, "issue", "update", issue["id"], json.dumps(
            {"status": "answered", "resolution": "use the test key"}))
        self.assertEqual(self.answered_for("worker"), [issue["id"]])

    def test_assignee_may_resolve_without_answering(self):  # R318
        issue = self.ok("issue", "create", json.dumps(
            {"type": "backlog", "title": "tidy", "assignee_role": "planner"}))
        self.assertEqual((issue["assigner_session"], issue["assigner_role"]),
                         (None, "operator"))
        resolved = self.as_ok(self.planner, "issue", "update", issue["id"], json.dumps(
            {"status": "resolved", "resolution": "done"}))
        self.assertEqual(resolved["status"], "resolved")
        self.assertIsNone(resolved["answered_at"])
        self.assertIsNotNone(resolved["resolved_at"])

    def test_status_cannot_go_back(self):  # R314 R318 R319
        answered = self.ok("issue", "create", '{"type": "escalation", "title": "q"}')
        answered = self.ok("issue", "update", answered["id"], '{"status": "answered"}')
        resolved = self.ok("issue", "create", '{"type": "backlog", "title": "b"}')
        resolved = self.ok("issue", "update", resolved["id"], '{"status": "resolved"}')
        for issue, status in ((answered, "open"), (resolved, "open"), (resolved, "answered")):
            with self.subTest(old=issue["status"], new=status):
                self.fails(2, "issue", "update", issue["id"], json.dumps(
                    {"status": status, "resolution": "again"}))
                self.assertEqual(self.ok("issue", "get", issue["id"]), issue)
        # Setting the same status again, as a rerun does, keeps its timestamp.
        again = self.ok("issue", "update", answered["id"],
                        '{"status": "answered", "resolution": "more"}')
        self.assertEqual((again["resolution"], again["answered_at"]),
                         ("more", answered["answered_at"]))

    def test_assigner_role_is_set_by_msm(self):  # R317
        own = self.as_ok(self.auditor, "issue", "create", '{"type": "backlog", "title": "a"}')
        self.assertEqual((own["assigner_session"], own["assigner_role"]),
                         (self.auditor, "auditor"))
        planned = self.as_ok(self.planner, "issue", "create", '{"type": "backlog", "title": "b"}')
        self.assertEqual((planned["assigner_session"], planned["assigner_role"]),
                         (self.planner, "planner"))
        self.fails(1, "issue", "create", json.dumps(
            {"type": "backlog", "title": "c", "assigner_role": "planner"}))
        self.fails(1, "issue", "create", json.dumps(
            {"type": "backlog", "title": "d", "assigner_session": "nobody"}))
        self.fails(1, "issue", "update", own["id"], '{"assigner_role": "planner"}')
        self.fails(1, "issue", "update", own["id"], '{"status": "closed"}')


@testenv.slow
class TestWorkerLaunch(ScriptCase):
    def test_worker_is_launched_with_its_session_name_and_prompt(self):  # R197
        self.loop.start()
        planner = self.loop.plan("a")
        self.dispatch(LOOP_AGENT="env > env.tmp; mv env.tmp env.txt")
        [worker] = self.loop.sessions("worker")
        name, directory = worker["name"], worker["working_directory"]
        path = os.path.join(directory, "env.txt")
        self.assertTrue(testenv.wait_for(lambda: os.path.exists(path)))
        env = testenv.read_env(path)
        self.assertEqual((env["SESSION"], env["LOOP_SESSION"]), (name, name))
        self.assertIn(name, env["FIRST_MESSAGE"])
        with open(os.path.join(directory, "prompt.txt")) as f:
            text = f.read()
        self.assertIn(f"Session: {name}", text)
        with open(os.path.join(testenv.CODE, "prompts", "worker.md")) as f:
            self.assertIn(f.read(), text)
        task = self.loop.msm("task", "get", "--session", name)
        self.assertEqual((task["shortname"], task["branch"]), ("a", planner))


class TestStatePathSettings(LoopCase):
    def test_defaults_are_unchanged(self):  # R27
        self.assertEqual(self.cfg.db, os.path.join(self.root, ".10km", "loop.db"))
        self.assertEqual(self.cfg.action_log, os.path.join(self.root, ".10km", "actions.log"))
        env = dispatch.Pass(self.cfg).agent_env("s", "p", "m")
        self.assertEqual((env["MSM_DB"], env["MSM_LOG"]), (self.cfg.db, self.cfg.action_log))

    def test_environment_paths_reach_agents_and_this_process(self):  # R27
        log = os.path.join(self.tmp.name, "custom.log")
        with open(config.loop_env_path(self.root), "a") as f:
            f.write(f"MSM_LOG={log}.ignored\n")  # not loop.env's setting
        self.assertNotEqual(config.load().action_log, f"{log}.ignored")
        os.environ["MSM_LOG"] = log  # LoopCase's patch restores it
        cfg = config.load()
        self.assertEqual(cfg.action_log, log)
        env = dispatch.Pass(cfg).agent_env("cycle1-worker1-x", "p", "m")
        self.assertEqual((env["MSM_DB"], env["MSM_LOG"]), (cfg.db, log))
        env.pop("LOOP_SESSION")  # act as the operator
        subprocess.run([MSM, "issue", "create", '{"type": "backlog", "title": "agent"}'],
                       env=env, check=True, capture_output=True)
        with msm.transaction(cfg.db) as m:  # a script in this process, e.g. a curate step
            m.create("issue", {"type": "backlog", "title": "script"})
        with open(log) as f:
            commands = [json.loads(line)["command"] for line in f.read().splitlines()]
        self.assertEqual(commands, ["issue create", "issue create"])


if __name__ == "__main__":
    unittest.main()
