"""More end-to-end scenarios with the fake agent; see tests/test_scenarios.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_scenarios import ScenarioCase  # noqa: E402

SLOW = True  # whole loops end to end with the fake agent: in make test-all only


class TestPlannerStop(ScenarioCase):
    def test_a_planner_with_no_work_stops_the_loop(self):
        """R404, R196, R76, R139: no cycle, the phase stays plan, nothing is launched."""
        for reason in ("blocked", "done"):
            with self.subTest(reason=reason):
                settings = dict(FAKE_TASKS="", FAKE_NO_WORK=reason)
                if reason == "blocked":
                    self.loop.start()
                else:
                    [issue] = self.loop.msm("issue", "list", '{"status": "open"}')
                    self.loop.msm("issue", "update", issue["id"],
                                  '{"status": "resolved", "resolution": "go on"}')
                    self.loop.msm("loop", "resume")
                self.drive(lambda: self.loop_state()["stopped"], **settings)
                loop = self.loop.msm("loop", "get")
                self.assertEqual((loop["reason"], loop["phase"], loop["current_cycle"]),
                                 (reason, "plan", 0))
                self.assertNotIn("empty_cycles", loop)
                self.assertEqual(self.cycles(), [])
                [issue] = self.loop.msm("issue", "list", '{"status": "open"}')
                self.assertEqual((issue["assignee_role"], issue["severity"],
                                  issue["assigner_role"]), ("operator", "blocking", "planner"))
                self.assertTrue(issue["title"].startswith(reason + ":"), issue["title"])
                self.assertEqual({s["status"] for s in self.sessions("planner")}, {"done"})
                for _ in range(3):  # stopped: nothing is launched
                    self.dispatch(**settings)
                self.assertEqual(self.active(), [])
                self.assertEqual(self.cycles(), [])


class TestOffPhaseCurator(ScenarioCase):
    def test_done_auditor_and_operator_work_is_curated_outside_the_curate_phase(self):
        """R416, R140, R91, R90, R212, R167, R250, R256, R111."""
        settings = dict(FAKE_CYCLE2_WORKER1="hang", WORKER_TIMEOUT="3600")
        self.loop.msm("schedule", "update", "auditor", '{"times": ["@cycles 1"]}')
        self.loop.start()
        self.drive(lambda: not self.sessions("auditor")
                   and "smoke learning" in (self.show("main", "LEARNINGS.md", "loop") or "")
                   and self.loop.msm("loop", "get")["current_cycle"] == 2,  # after the Curator
                   **settings)
        auditors = self.loop.msm("session", "list", '{"schedule": "auditor"}')
        self.assertTrue(auditors)  # @cycles 1: one run per cycle
        self.assertEqual({(a["report"], a["closed"]) for a in auditors if a["status"] != "active"},
                         {("ok", True)})
        self.assertEqual(self.loop.msm("schedule", "get", "auditor")["last_session"],
                         auditors[-1]["name"])
        loop = self.loop.msm("loop", "get")
        self.assertNotEqual(loop["phase"], "curate")
        self.assertEqual(loop["current_cycle"], 2)
        self.assertEqual([c["status"] for c in self.cycles()], ["closed", "open"])
        self.drive(lambda: len(self.active("worker")) == 1, **settings)
        operator = self.loop.session("operator", "mars")["name"]
        self.loop.commit(operator, "project", "op.txt", "op")
        self.loop.done(operator)
        # Wait for the Curator to have finished too: it closes the operator session in its
        # cleanup step, then marks itself done (R256, R259); not a race on the order.
        self.drive(lambda: operator not in [s["name"] for s in self.sessions()]
                   and self.on_main("op.txt")
                   and [c["status"] for c in self.sessions("curator")] == ["done"], **settings)
        self.assertEqual(self.show("main", "op.txt"), "op")
        loop = self.loop.msm("loop", "get")
        self.assertEqual((loop["phase"], loop["current_cycle"]), ("execute", 2))
        self.assertEqual([c["status"] for c in self.cycles()], ["closed", "open"])
        self.assertEqual(self.tasks(2)["hello"]["status"], "active")
        self.assertEqual(len(self.active("worker")), 1)
        curators = self.loop.sessions("curator")
        self.assertEqual([c["status"] for c in curators], ["done"], self.state())


class TestTwoProjectRepos(ScenarioCase):
    def setUp(self):
        super().setUp()
        testenv.project_repo(self.loop.repo("project2"))
        self.loop.ok("init")

    def test_worker_commits_in_both_repos_are_merged(self):
        """R11, R16, R23, R117, R118, R125, R217, R250, R255, R256, R20."""
        self.loop.start()
        self.drive(self.cycle_planned(2), FAKE_TASKS="a b", MAX_TASKS_PER_CYCLE="2")
        tasks = self.tasks(1)
        self.assertEqual({k: t["status"] for k, t in tasks.items()},
                         {"a": "accepted", "b": "accepted"})
        for repo in ("project", "project2"):
            self.assertEqual((self.show("main", "a.txt", repo), self.show("main", "b.txt", repo)),
                             ("a", "b"), repo)
            for t in tasks.values():
                self.assertNotIn(t["session"], self.loop.branches(repo))
            self.assertTrue(os.path.exists(os.path.join(self.loop.repo(repo), "b.txt")), repo)
        for repo in ("loop", "project", "project2"):  # the cycle 2 Planner's worktrees
            planner = self.cycles()[1]["planner_session"]
            self.assertTrue(os.path.isdir(self.loop.worktree(planner, repo)), repo)


if __name__ == "__main__":
    unittest.main()
