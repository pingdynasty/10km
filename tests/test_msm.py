"""Tests for bin/msm. Run: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
from tenkm import msm  # noqa: E402

MSM = os.path.join(os.path.dirname(__file__), "..", "bin", "msm")


class MsmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ, MSM_DB=os.path.join(self.tmp.name, "loop.db"),
                        LOOP_ROOT=self.tmp.name)
        for name in ("LOOP_SESSION", "MSM_LOG"):
            self.env.pop(name, None)  # gates run the tests inside a session
        self.ok("init")

    def tearDown(self):
        self.tmp.cleanup()

    def run_msm(self, *args):
        args = [str(a) for a in args]  # issue ids are numbers (R409)
        p = subprocess.run([MSM, *args], env=self.env, capture_output=True, text=True)
        return p.returncode, (json.loads(p.stdout) if p.stdout else None)

    def ok(self, *args):
        rc, out = self.run_msm(*args)
        self.assertEqual(rc, 0, f"msm {' '.join(map(str, args))} failed with {rc}")
        return out

    def close(self, name):
        """Close a session's record, as sessions.close does after removing its files (H1)."""
        with msm.transaction(self.env["MSM_DB"], caller=self.env.get("LOOP_SESSION") or "") as m:
            return m.session_close(name)

    def fails(self, code, *args):
        rc, _ = self.run_msm(*args)
        self.assertEqual(rc, code, f"msm {' '.join(map(str, args))}")

    def phase(self):
        return self.ok("loop", "get")["phase"]

    def start_and_curate_kickoff(self):
        op = self.ok("session", "create", "operator", "mars")["name"]
        self.ok("session", "done", op)
        self.ok("loop", "start")
        cur = self.ok("session", "create", "curator")["name"]
        self.close(op)  # curate-cleanup closes the selected sessions
        self.ok("session", "done", cur)
        self.assertEqual(self.phase(), "plan")

    def plan(self, tasks):
        planner = self.ok("session", "create", "planner")["name"]
        self.ok("cycle", "create", json.dumps({
            "planner_session": planner, "headline": "h",
            "tasks": [{"shortname": t, "instructions": "do " + t, "branch": planner}
                      for t in tasks]}))
        return planner

    @testenv.slow
    def test_full_cycle(self):
        self.start_and_curate_kickoff()
        planner = self.plan(["a", "b"])
        self.assertEqual(self.phase(), "plan")  # phase moves on planner done, not cycle create
        self.fails(2, "session", "create", "worker")
        self.ok("session", "done", planner)
        self.assertEqual(self.phase(), "execute")
        w1 = self.ok("session", "create", "worker")["name"]
        w2 = self.ok("session", "create", "worker")["name"]
        self.assertTrue(w1.startswith("cycle1-worker1-"))
        self.assertTrue(w2.startswith("cycle1-worker2-"))
        self.fails(2, "session", "create", "worker")  # no waiting task
        self.assertEqual(self.ok("task", "get", "--session", w1)["shortname"], "a")
        self.ok("task", "update", "--session", w1, '{"report": "did a"}')
        self.ok("session", "done", w1)
        self.assertEqual(self.phase(), "execute")
        self.ok("session", "expired", w2)
        self.assertEqual(self.phase(), "curate")
        self.assertEqual(self.ok("task", "get", "--session", w2)["status"], "expired")
        cur = self.ok("session", "create", "curator")["name"]
        self.ok("task", "update", "--session", w1, '{"status": "accepted"}')
        self.ok("cycle", "curate", json.dumps({"curator_session": cur, "report": "r"}))
        self.assertEqual(self.phase(), "curate")  # phase moves on curator done
        self.ok("session", "done", cur)
        self.assertEqual(self.phase(), "plan")
        c = self.ok("cycle", "get", "1")
        self.assertEqual((c["status"], c["report"]), ("closed", "r"))
        self.assertIsNotNone(c["tasks"][0]["curated_at"])

    def test_empty_cycle_goes_to_curate(self):
        self.start_and_curate_kickoff()
        planner = self.plan([])
        self.ok("session", "done", planner)
        self.assertEqual(self.phase(), "curate")

    def test_expired_planner_cycle_is_replaced(self):
        self.start_and_curate_kickoff()
        p1 = self.plan(["a"])
        self.ok("session", "expired", p1)
        self.assertEqual(self.phase(), "plan")
        p2 = self.plan(["b", "c"])
        self.assertTrue(p2.startswith("cycle1-planner-"))
        c = self.ok("cycle", "get")
        self.assertEqual((c["id"], [t["shortname"] for t in c["tasks"]]), (1, ["b", "c"]))

    def test_remove_worker_returns_task(self):
        self.start_and_curate_kickoff()
        self.ok("session", "done", self.plan(["a"]))
        w = self.ok("session", "create", "worker")["name"]
        self.close(w)
        t = self.ok("task", "list")[0]
        self.assertEqual((t["status"], t["session"]), ("waiting", None))

    def test_preconditions(self):
        self.fails(2, "session", "create", "curator")  # stopped after init
        self.fails(1, "session", "create", "operator")  # username required
        self.fails(1, "session", "create", "planner", "x")
        self.fails(2, "cycle", "create", '{"headline": "h", "tasks": []}')  # not plan phase
        self.ok("loop", "start")  # goes to plan: kickoff needs no Curator pass
        self.assertEqual(self.phase(), "plan")
        self.fails(2, "loop", "start")
        self.fails(2, "session", "create", "curator")  # plan, nothing to curate
        self.ok("session", "create", "planner")
        self.fails(2, "session", "create", "planner")
        self.fails(1, "loop", "update", '{"phase": "plan"}')
        self.fails(3, "session", "get", "nope")

    def test_curator_runs_in_any_phase_for_contributions(self):
        self.start_and_curate_kickoff()
        self.ok("session", "done", self.plan(["a"]))
        self.assertEqual(self.phase(), "execute")
        self.fails(2, "session", "create", "curator")  # execute, nothing to contribute
        op = self.ok("session", "create", "operator", "mars")["name"]
        self.fails(2, "session", "create", "curator")  # still active
        self.ok("session", "done", op)
        cur = self.ok("session", "create", "curator")["name"]  # now allowed in execute
        self.close(op)
        self.ok("session", "done", cur)
        self.assertEqual(self.phase(), "execute")  # cycle still open: phase unchanged
        self.assertEqual(self.ok("task", "list")[0]["status"], "waiting")

    def test_cycle_curate_sets_verdicts_and_closed_cycle_is_frozen(self):
        self.start_and_curate_kickoff()
        planner = self.plan(["a"])
        self.ok("session", "done", planner)
        w = self.ok("session", "create", "worker")["name"]
        self.ok("session", "done", w)
        cur = self.ok("session", "create", "curator")["name"]
        task = self.ok("task", "get", "--session", w)
        self.fails(3, "cycle", "curate", json.dumps({"tasks": [{"id": "nope", "status": "accepted"}]}))
        self.fails(1, "cycle", "curate", json.dumps({"tasks": [{"id": task["id"]}]}))
        c = self.ok("cycle", "curate", json.dumps({"curator_session": cur, "report": "r",
                                                   "tasks": [{"id": task["id"], "status": "accepted"}]}))
        self.assertEqual((c["status"], c["tasks"][0]["status"]), ("closed", "accepted"))
        self.fails(2, "cycle", "curate", json.dumps({"report": "again"}))
        self.fails(2, "task", "update", task["id"], '{"report": "late"}')
        self.fails(2, "cycle", "update", "1", '{"report": "late"}')

    def test_expired_or_removed_caller_cannot_change_state(self):
        self.start_and_curate_kickoff()
        planner = self.plan(["a"])
        self.ok("session", "expired", planner)
        self.env["LOOP_SESSION"] = planner
        self.fails(2, "session", "done", planner)
        self.fails(2, "issue", "create", '{"type": "backlog", "title": "t"}')
        self.ok("loop", "get")  # reading is fine
        self.env["LOOP_SESSION"] = "cycle9-worker1-gone"
        self.fails(2, "issue", "create", '{"type": "backlog", "title": "t"}')

    def test_agents_cannot_restart_a_stopped_loop(self):
        self.start_and_curate_kickoff()
        planner = self.ok("session", "create", "planner")["name"]
        self.ok("loop", "stop", "blocked")
        self.env["LOOP_SESSION"] = planner
        self.fails(2, "loop", "resume")
        self.fails(2, "loop", "update", '{"reason": "x"}')
        del self.env["LOOP_SESSION"]
        self.ok("loop", "resume")

    def test_changes_are_appended_to_the_action_log(self):
        self.ok("issue", "create", '{"type": "backlog", "title": "t"}')
        with open(os.path.join(self.tmp.name, "actions.log")) as f:
            line = json.loads(f.read().splitlines()[-1])
        self.assertEqual((line["command"], line["session"]), ("issue create", None))

    def test_relative_state_paths_are_under_the_loop_root(self):
        self.env.update(MSM_DB="state/loop.db", MSM_LOG="state/actions.log")
        cwd = os.getcwd()
        self.ok("init")
        self.ok("issue", "create", '{"type": "backlog", "title": "t"}')
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "state", "loop.db")))
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "state", "actions.log")))
        self.assertFalse(os.path.exists(os.path.join(cwd, "state")))

    def test_session_create_end_and_remove_are_logged(self):
        self.ok("loop", "start")
        a = self.ok("session", "create", "auditor")["name"]
        b = self.ok("session", "create", "operator", "mars")["name"]
        self.env["LOOP_SESSION"] = a
        self.ok("session", "done", a)
        self.ok("session", "done", a)  # no change, no line
        del self.env["LOOP_SESSION"]
        self.ok("session", "expired", b)
        self.close(a)
        p = self.ok("session", "create", "planner")["name"]
        self.ok("session", "expired", p)
        self.close(p)
        with open(os.path.join(self.tmp.name, "actions.log")) as f:
            lines = [json.loads(x) for x in f.read().splitlines()]
        got = [(x["command"], x["session"], x["name"], x["role"], x["cycle"]) for x in lines
               if x["command"].startswith("session ")]
        self.assertEqual(got, [("session create", None, a, "auditor", 0),   # R417: the loop's cycle
                               ("session create", None, b, "operator", None),
                               ("session done", a, a, "auditor", 0),
                               ("session expired", None, b, "operator", None),
                               ("session close", None, a, "auditor", 0),
                               ("session create", None, p, "planner", 1),
                               ("session expired", None, p, "planner", 1),
                               ("session close", None, p, "planner", 1)])
        self.assertTrue(all(x["at"] for x in lines))

    def test_stop_and_resume(self):
        self.start_and_curate_kickoff()
        self.ok("loop", "stop", "blocked")
        self.assertEqual(self.ok("loop", "get")["reason"], "blocked")
        self.fails(2, "session", "create", "planner")
        loop = self.ok("loop", "resume")
        self.assertEqual((loop["stopped"], loop["phase"], loop["reason"]), (False, "plan", None))

    def test_loop_status_changes_are_logged(self):
        self.ok("loop", "start")
        self.ok("loop", "stop", "blocked")
        self.ok("loop", "resume")
        with open(os.path.join(self.tmp.name, "actions.log")) as f:
            lines = [json.loads(x) for x in f.read().splitlines()]
        loop_actions = [x for x in lines if x["command"].startswith("loop ")]
        self.assertEqual(len(loop_actions), 3)
        self.assertEqual(loop_actions[0]["command"], "loop start")
        self.assertIsNone(loop_actions[0]["session"])
        self.assertEqual(loop_actions[1]["command"], "loop stop")
        self.assertEqual(loop_actions[1]["reason"], "blocked")
        self.assertEqual(loop_actions[2]["command"], "loop resume")
        self.assertIsNone(loop_actions[2]["session"])
        self.assertTrue(all(x["at"] for x in loop_actions))

    def test_auditor_naming_and_report(self):  # R93 R124 R417
        self.ok("loop", "start")
        a = self.ok("session", "create", "auditor")
        self.assertTrue(a["name"].startswith("schedule-auditor-1-"))
        self.assertEqual((a["schedule"], a["kind"], a["report"]), ("auditor", None, None))
        self.fails(2, "session", "create", "auditor")
        s = self.ok("session", "update", a["name"], json.dumps({"report": "# Audit\n\nGreen."}))
        self.assertEqual(s["report"], "# Audit\n\nGreen.")
        self.ok("session", "done", a["name"])
        self.fails(2, "session", "create", "auditor")  # done but open: not yet curated
        self.close(a["name"])
        self.assertTrue(self.ok("session", "create", "auditor")["name"].startswith("schedule-auditor-2-"))

    def test_issues(self):
        i = self.ok("issue", "create", json.dumps(
            {"type": "escalation", "title": "t", "severity": "blocking",
             "assignee_role": "operator", "branch": "b"}))
        self.assertEqual(i["status"], "open")
        self.fails(2, "issue", "remove", i["id"])
        self.fails(1, "issue", "create", '{"type": "", "title": "t"}')
        self.fails(1, "issue", "create", '{"title": "t"}')
        self.assertEqual(len(self.ok("issue", "list", '{"status": "open"}')), 1)
        self.assertEqual(self.ok("issue", "create", '{"type": "bug", "title": "t"}')["id"], 2)
        r = self.ok("issue", "update", i["id"], '{"status": "resolved", "resolution": "ok"}')
        self.assertIsNotNone(r["resolved_at"])
        self.ok("issue", "remove", i["id"])


if __name__ == "__main__":
    unittest.main()
