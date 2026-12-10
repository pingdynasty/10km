"""Tests for tenkm.metrics and `10km metrics`."""
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_loop import LoopCase  # noqa: E402
from tenkm import cli, metrics, msm, timefmt  # noqa: E402


class MetricsCase(LoopCase):
    def commit(self, repo, session, message="work", date=None):
        env = dict(os.environ, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date) if date else None
        subprocess.run(["git", "-C", self.cfg.repo_path(repo), "commit", "-q", "--allow-empty",
                        "-m", f"{message}\n\nLoop-Session: {session}"], check=True, env=env)

    def write_usage(self, *records):
        with open(os.path.join(os.path.dirname(self.cfg.db), "usage.jsonl"), "a") as f:
            for r in records:
                f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")

    def one_cycle(self):
        """A loop through one curated cycle with two Workers; the planner, accepted
        Worker and curator sessions removed, as the Curator's cleanup leaves them.
        The operator session starts before the cycle is planned: in no cycle."""
        op = self.start_loop()
        with self.m() as m:
            m.db.execute("UPDATE sessions SET started_at = '2026-01-01T09:00:00Z' "
                         "WHERE name = ?", (op,))
            planner = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create({"planner_session": planner, "headline": "h", "tasks": [
                {"shortname": "a", "instructions": "i", "branch": planner},
                {"shortname": "b", "instructions": "i", "branch": planner}]})
            m.session_status(planner, "done")
        with self.m() as m:
            w1 = m.session_create("worker")["name"]
            w2 = m.session_create("worker")["name"]
        with msm.transaction(self.cfg.db, caller=w1) as m:
            m.session_status(w1, "done")
        with self.m() as m:
            m.session_status(w2, "expired")
            curator = m.session_create("curator")["name"]
        with msm.transaction(self.cfg.db, caller=curator) as m:
            tasks = m.cycle_get()["tasks"]
            m.cycle_curate({"curator_session": curator, "report": "r", "tasks": [
                {"id": tasks[0]["id"], "status": "accepted"},
                {"id": tasks[1]["id"], "status": "rejected"}]})
            m.session_status(curator, "done")
        with self.m() as m:
            for name in (planner, w1, curator):
                m.session_close(name)
        return planner, w1, w2, curator


@testenv.slow
class TestCollect(MetricsCase):
    def test_sessions_outcomes_commits_and_usage(self):
        planner, w1, w2, curator = self.one_cycle()
        self.commit("project", w1)
        self.commit("project", w1)
        self.commit("loop", planner)
        self.commit("project", "cycle9-worker1-old")  # an earlier loop's history
        self.write_usage(
            {"session": w1, "role": "worker", "cycle": 1, "recorded_at": "2026-01-01T10:00:00Z",
             "harness": "claude", "duration_ms": 120000, "num_turns": 3, "input_tokens": 10,
             "output_tokens": 5, "total_cost_usd": 0.5, "something_new": [1]},
            {"session": w1, "role": "worker", "cycle": 1, "recorded_at": "2026-01-01T10:05:00Z",
             "harness": "claude", "num_turns": 2},
            "not json", '["not an object"]',
            {"session": "auditor1-abcd1234", "role": "auditor", "cycle": 1,
             "recorded_at": "2026-01-01T11:00:00Z", "duration_ms": 60000})
        data = metrics.collect(self.cfg)
        by = {r["session"]: r for r in data["sessions"]}

        self.assertEqual(by[w1]["outcome"], "accepted")
        self.assertEqual(by[w1]["task"], "a")
        self.assertEqual(by[w1]["times_from"], "session")    # closed: its row keeps its times (H8)
        self.assertIsNotNone(by[w1]["duration_s"])
        self.assertEqual(by[w1]["commits"], {"project": 2})
        self.assertEqual(by[w1]["usage"], {"duration_ms": 120000, "num_turns": 5,
                                           "input_tokens": 10, "output_tokens": 5,
                                           "total_cost_usd": 0.5, "runs": 2})
        self.assertEqual(by[w2]["outcome"], "rejected")  # task verdict beats session status
        self.assertEqual(by[planner]["role"], "planner")
        self.assertEqual(by[planner]["outcome"], "planned")
        self.assertEqual(by[planner]["times_from"], "session")
        self.assertEqual(by[planner]["commits"], {"loop": 1})
        self.assertEqual(by[curator]["outcome"], "curated")
        self.assertEqual((by[curator]["role"], by[curator]["cycle"]), ("curator", 1))
        auditor = by["auditor1-abcd1234"]
        self.assertEqual((auditor["role"], auditor["cycle"], auditor["times_from"]),
                         ("auditor", 1, "usage"))
        self.assertEqual(auditor["start"], "2026-01-01T10:59:00Z")
        self.assertEqual(auditor["duration_s"], 60)
        old = by["cycle9-worker1-old"]  # known only by its commits
        self.assertEqual((old["role"], old["cycle"], old["outcome"], old["times_from"]),
                         ("unknown", None, "unknown", None))

        workers = [g for g in data["summary"] if (g["cycle"], g["role"]) == (1, "worker")][0]
        self.assertEqual((workers["sessions"], workers["commits"]), (2, 2))
        self.assertEqual(workers["usage"]["input_tokens"], 10)
        self.assertTrue(any("No duration for: cycle9-worker1-old" in n for n in data["notes"]))

    def test_earlier_loop_trailers_are_left_out(self):
        """R265 R266: trailer-only sessions older than the loop start are left out,
        with a note; newer ones stay."""
        planner, w1, w2, curator = self.one_cycle()
        self.commit("project", "cycle4-worker1-old", date="2020-01-01T00:00:00Z")
        self.commit("project", "cycle4-worker1-old", date="2020-01-02T00:00:00Z")
        self.commit("loop", "cycle5-planner-old", date="2020-01-03T00:00:00Z")
        self.commit("project", w1, date="2020-01-04T00:00:00Z")  # known: kept
        self.commit("project", "cycle9-worker1-new")  # unknown but recent: kept
        data = metrics.collect(self.cfg)
        names = {r["session"] for r in data["sessions"]}
        self.assertFalse(names & {"cycle4-worker1-old", "cycle5-planner-old"})
        self.assertIn("cycle9-worker1-new", names)
        by = {r["session"]: r for r in data["sessions"]}
        self.assertEqual(by[w1]["commits"], {"project": 1})
        unknown = [g for g in data["summary"] if g["role"] == "unknown"]
        self.assertEqual([(g["sessions"], g["commits"]) for g in unknown], [(1, 1)])
        self.assertTrue(any("Left out 2 sessions" in n and "(3 commits)" in n
                            for n in data["notes"]), data["notes"])

    def logged(self, name, command):
        with open(self.cfg.action_log) as f:
            lines = [json.loads(x) for x in f.read().splitlines()]
        return [x["at"] for x in lines if (x["command"], x.get("name")) == (command, name)][0]

    def test_removed_curator_gets_exact_times_from_the_log(self):
        """A session whose closed record the operator removed (H10) gets its times from
        the action log."""
        planner, w1, w2, curator = self.one_cycle()
        with self.m() as m:
            for name in (planner, curator):
                m.session_remove(name)
        by = {r["session"]: r for r in metrics.collect(self.cfg)["sessions"]}
        row = by[curator]
        start, end = self.logged(curator, "session create"), self.logged(curator, "session done")
        self.assertEqual((row["times_from"], row["start"], row["end"]), ("log", start, end))
        self.assertEqual(row["duration_s"], (timefmt.parse(end)
                                             - timefmt.parse(start)).total_seconds())
        self.assertEqual(by[planner]["times_from"], "log")

    def test_cycle_filter_and_missing_usage_log(self):
        planner, w1, w2, curator = self.one_cycle()
        self.commit("project", "cycle9-worker1-old")
        data = metrics.collect(self.cfg, cycle=1)
        self.assertEqual({r["session"] for r in data["sessions"]}, {planner, w1, w2, curator})
        self.assertTrue(any("No usage records" in n for n in data["notes"]))
        self.assertEqual(metrics.collect(self.cfg, cycle=7)["sessions"], [])

    def test_outcomes_do_not_change_when_sessions_are_removed(self):
        """A Planner or Curator the cycle names is planned or curated, and other
        sessions keep their status, with or without their session rows."""
        self.start_loop()
        with self.m() as m:
            planner = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create({"planner_session": planner, "headline": "h", "tasks": [
                {"shortname": "a", "instructions": "i", "branch": planner}]})
            m.session_status(planner, "done")
        with self.m() as m:
            lost = m.session_create("curator")["name"]
            m.session_status(lost, "expired")
            curator = m.session_create("curator")["name"]
            auditor = m.session_create("auditor")["name"]
            m.session_status(auditor, "done")
            op = m.session_create("operator", "mars")["name"]
            m.session_status(op, "done")
        with msm.transaction(self.cfg.db, caller=curator) as m:
            task = m.cycle_get()["tasks"][0]
            m.cycle_curate({"curator_session": curator, "report": "r", "tasks": [
                {"id": task["id"], "status": "accepted"}]})
            m.session_status(curator, "done")
        expected = {planner: "planned", curator: "curated", lost: "expired",
                    auditor: "done", op: "done"}

        def outcomes():
            return {r["session"]: r["outcome"] for r in metrics.collect(self.cfg)["sessions"]
                    if r["session"] in expected}
        self.assertEqual(outcomes(), expected)
        with self.m() as m:
            for name in expected:
                m.session_close(name)
        self.assertEqual(outcomes(), expected)

    def test_cycleless_sessions_get_only_an_open_cycle(self):
        """R266: an operator session is in the cycle open when it starts; one started
        after curation is in no cycle. An Auditor session has its own cycle, the loop's
        when it started (R417)."""
        self.start_loop()
        with self.m() as m:
            planner = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create({"planner_session": planner, "headline": "h", "tasks": [
                {"shortname": "a", "instructions": "i", "branch": planner}]})
            m.session_status(planner, "done")
        with self.m() as m:
            op = m.session_create("operator", "mars")["name"]
            curator = m.session_create("curator")["name"]
        with msm.transaction(self.cfg.db, caller=curator) as m:
            task = m.cycle_get()["tasks"][0]
            m.cycle_curate({"curator_session": curator, "report": "r", "tasks": [
                {"id": task["id"], "status": "rejected"}]})
            m.session_status(curator, "done")
        with self.m() as m:
            auditor = m.session_create("auditor")["name"]
            late_op = m.session_create("operator", "venus")["name"]
            m.db.execute("UPDATE cycles SET planned_at = '2026-01-01T10:00:00Z', "
                         "curated_at = '2026-01-01T12:00:00Z'")
            for name, at in ((op, "11:00"), (auditor, "13:00"), (late_op, "13:00")):
                m.db.execute("UPDATE sessions SET started_at = ? WHERE name = ?",
                             (f"2026-01-01T{at}:00Z", name))
        by = {r["session"]: r for r in metrics.collect(self.cfg)["sessions"]}
        self.assertEqual((by[op]["role"], by[op]["cycle"], by[op]["outcome"]),
                         ("operator", 1, "active"))
        self.assertEqual(by[auditor]["cycle"], 1)
        self.assertIsNone(by[late_op]["cycle"])
        self.assertNotIn(late_op, {r["session"] for r in
                                   metrics.collect(self.cfg, cycle=1)["sessions"]})
        summary = {(g["cycle"], g["role"]): g["sessions"]
                   for g in metrics.collect(self.cfg)["summary"]}
        self.assertEqual((summary.get((None, "auditor")), summary[(1, "auditor")]), (None, 1))


class TestCommand(MetricsCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["metrics", *args])
        return code, out.getvalue()

    @testenv.slow
    def test_text_and_json(self):
        planner, w1, w2, curator = self.one_cycle()
        self.commit("project", w1)
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("By cycle and role:", out)
        self.assertIn(w1, out)
        self.assertIn("accepted", out)
        code, out = self.run_cli("--json", "--cycle", "1")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data["sessions"]), 4)
        self.assertEqual(self.run_cli("--cycle")[0], 1)
        self.assertEqual(self.run_cli("--bogus")[0], 1)

    def test_kiro_credits(self):
        """R267: kiro-cli's credits are summed per session and per cycle and role."""
        planner, w1, w2, curator = self.one_cycle()
        self.write_usage(*({"session": w, "role": "worker", "cycle": 1, "harness": "kiro-cli",
                            "recorded_at": "2026-01-01T10:00:00Z", "credits": 1.25,
                            "duration_ms": 60000} for w in (w1, w2)))
        data = metrics.collect(self.cfg)
        by = {r["session"]: r for r in data["sessions"]}
        self.assertEqual(by[w1]["usage"]["credits"], 1.25)
        workers = [g for g in data["summary"] if (g["cycle"], g["role"]) == (1, "worker")][0]
        self.assertEqual(workers["usage"]["credits"], 2.5)
        out = metrics.text(data)
        self.assertIn("credits", out)
        self.assertIn("2.50", out)


class TestText(unittest.TestCase):
    def test_start_is_local_clock_and_durations_are_elapsed(self):
        """R26: times read as in 10km status (tenkm.timefmt)."""
        usage = {"duration_ms": 45000}
        data = {"sessions": [{"cycle": 1, "role": "worker", "session": "w", "task": "a",
                              "outcome": "accepted", "start": "2026-11-14T22:05:00Z",
                              "duration_s": 4320, "times_from": "db", "commits": {"p": 2},
                              "usage": usage}],
                "summary": [{"cycle": 1, "role": "worker", "sessions": 1, "duration_s": 187200,
                             "untimed": 0, "commits": 2, "usage": usage}],
                "notes": []}
        out = metrics.text(data, now="2026-11-15T18:47:10Z",
                           tz=timezone(timedelta(hours=1), "CET"))
        self.assertRegex(out, r"accepted\s+Nov 14 23:05\s+1h12m\s+db\s+2\s+45s")
        self.assertRegex(out, r"worker\s+1\s+2d4h\s+2\s+45s")
        self.assertNotIn("2026-11-14T", out)


if __name__ == "__main__":
    unittest.main()
