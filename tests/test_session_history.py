"""Closed sessions as the loop's history (R344-R359).

Run: python3 -m unittest tests.test_session_history
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from tenkm import gitutil, msm, sessions  # noqa: E402

MSM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "msm")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


class HistoryCase(LoopCase):
    def row(self, name):
        with self.m() as m:
            return msm.to_dict(m.get_row("session", name))

    def usage(self, *records):
        with open(self.cfg.usage_log, "a") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

    def log(self, name, text):
        with open(os.path.join(self.root, name, "agent.log"), "w") as f:
            f.write(text)

    def done_operator(self, user="mars"):
        name = sessions.create(self.cfg, "operator", user)["name"]
        with self.m() as m:
            m.session_status(name, "done")
        return name

    def branch(self, name, repo="project"):
        return gitutil.branch_exists(self.cfg, repo, name)


class TestClosing(HistoryCase):
    @testenv.slow
    def test_closing_keeps_the_record_with_its_costs(self):  # R344 R346 R347 R349 R350 R353
        name = self.done_operator()
        self.usage({"session": name, "role": "operator", "total_cost_usd": 0.5},
                   {"session": name, "role": "operator", "total_cost_usd": 0.25, "credits": 2},
                   {"session": "other", "total_cost_usd": 9})
        self.log(name, "a log")
        sessions.close(self.cfg, name)
        row = self.row(name)
        self.assertEqual((row["closed"], row["status"], row["cost_usd"], row["credits"]),
                         (True, "done", 0.75, 2))
        self.assertIsNotNone(row["started_at"])
        self.assertIsNotNone(row["ended_at"])
        self.assertIsNone(row["agent_log"])                   # HISTORY_LOGS is off
        self.assertFalse(os.path.exists(os.path.join(self.root, name)))
        self.assertFalse(self.branch(name))
        with open(self.cfg.usage_log) as f:                   # R346: already recorded
            self.assertEqual(sum(json.loads(x)["session"] == name for x in f), 2)

    def test_closing_records_a_missing_usage_line(self):  # R346
        name = self.done_operator()
        self.log(name, "plain output")
        sessions.close(self.cfg, name)
        with open(self.cfg.usage_log) as f:
            self.assertEqual([json.loads(x)["session"] for x in f], [name])

    @testenv.slow
    def test_costs_are_null_without_figures(self):  # R347
        name = self.done_operator()
        self.usage({"session": name, "role": "operator"})
        sessions.close(self.cfg, name)
        self.assertEqual((self.row(name)["cost_usd"], self.row(name)["credits"]), (None, None))

    @testenv.slow
    def test_an_active_session_is_expired_and_its_task_returned(self):  # R345 R68
        name = sessions.create(self.cfg, "operator", "mars")["name"]
        sessions.close(self.cfg, name)
        row = self.row(name)
        self.assertEqual((row["status"], row["closed"]), ("expired", True))
        self.assertIsNotNone(row["ended_at"])

    def test_ended_at_is_null_while_active(self):  # R353 R77
        name = sessions.create(self.cfg, "operator", "mars")["name"]
        self.assertIsNone(self.row(name)["ended_at"])
        with self.m() as m:
            m.session_update(name, {"handle": "process:999999999:x"})  # not a status change
            self.assertIsNone(msm.to_dict(m.get_row("session", name))["ended_at"])

    def test_protected_branches_stay(self):  # R349 R206
        name = self.done_operator()
        sessions.close(self.cfg, name, protected={name})
        self.assertTrue(self.branch(name))
        self.assertTrue(self.row(name)["closed"])

    def test_closing_twice_changes_nothing(self):  # R352
        name = self.done_operator()
        sessions.close(self.cfg, name)
        first = self.row(name)
        self.usage({"session": name, "total_cost_usd": 5})
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name), first)

    @testenv.slow
    def test_a_rerun_after_a_crash_finishes_and_keeps_the_log(self):  # R352 R354
        self.cfg = self.reload(HISTORY_LOGS="on")
        name = self.done_operator()
        self.log(name, "the log")
        real = msm.MSM.session_close
        with mock.patch.object(msm.MSM, "session_close", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                sessions.close(self.cfg, name)
        self.assertFalse(os.path.exists(os.path.join(self.root, name)))   # files gone
        self.assertFalse(self.row(name)["closed"])                         # not closed yet
        self.assertIs(msm.MSM.session_close, real)
        sessions.close(self.cfg, name)
        row = self.row(name)
        self.assertEqual((row["closed"], row["agent_log"]), (True, "the log"))


class TestAgentLog(HistoryCase):
    @testenv.slow
    def test_off_by_default_and_kept_when_on(self):  # R348 R354
        off = self.done_operator("off")
        self.log(off, "x")
        sessions.close(self.cfg, off)
        self.assertIsNone(self.row(off)["agent_log"])
        self.cfg = self.reload(HISTORY_LOGS="on")
        on = self.done_operator("on")
        self.log(on, "line 1\nline 2\n")
        sessions.close(self.cfg, on)
        self.assertEqual(self.row(on)["agent_log"], "line 1\nline 2\n")

    def test_a_long_log_keeps_its_end_after_a_marker(self):  # R354
        self.cfg = self.reload(HISTORY_LOGS="on", HISTORY_LOG_MAX="10")
        name = self.done_operator()
        self.log(name, "0123456789abcdefghij")
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name)["agent_log"], "...\nabcdefghij")

    def test_the_default_cap_is_16_kb(self):  # R354
        self.cfg = self.reload(HISTORY_LOGS="on")
        name = self.done_operator()
        self.log(name, "a" * 10000 + "b" * 16384)
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name)["agent_log"], "...\n" + "b" * 16384)

    def test_a_kiro_log_keeps_only_its_closing_summary(self):  # R367
        self.cfg = self.reload(HISTORY_LOGS="on")
        name = self.done_operator()
        with open(os.path.join(FIXTURES, "kiro-acp-run.jsonl")) as f:
            text = f.read()
        self.log(name, text)
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name)["agent_log"], text.splitlines()[-1] + "\n")
        self.assertEqual(json.loads(self.row(name)["agent_log"])["type"], "runFinished")

    def test_a_long_kiro_summary_is_cut_to_fit(self):  # R367
        self.cfg = self.reload(HISTORY_LOGS="on", HISTORY_LOG_MAX="300")
        name = self.done_operator()
        final = {"type": "runFinished", "data": {"sessionId": "s", "status": "success",
                                                 "finalText": "é\n" * 1000, "finalTextTruncated": False}}
        self.log(name, '{"type": "runStarted", "data": {}}\n' + json.dumps(final) + "\n")
        sessions.close(self.cfg, name)
        kept = self.row(name)["agent_log"]
        self.assertLessEqual(len(kept.encode("utf-8")), 300)
        self.assertGreater(len(kept.encode("utf-8")), 250)
        data = json.loads(kept)["data"]
        self.assertTrue(data["finalTextTruncated"])
        self.assertTrue(data["finalText"].startswith("é\né\n"))
        self.assertEqual((data["sessionId"], data["status"]), ("s", "success"))
        tiny = sessions.kiro_summary(json.dumps(final), 20)   # not even an empty finalText fits
        self.assertIsNone(tiny)

    def test_a_failed_kiro_run_keeps_its_text_lines_too(self):  # R367 R364
        self.cfg = self.reload(HISTORY_LOGS="on")
        name = self.done_operator()
        with open(os.path.join(FIXTURES, "kiro-acp-run.jsonl")) as f:
            lines = f.read().splitlines()
        failed = json.loads(lines[-1])
        failed["data"].update(status="error", stopReason="error")
        summary = json.dumps(failed)
        self.log(name, "\n".join(lines[:5] + ["error: not signed in"] + lines[5:-1] + [summary]) + "\n")
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name)["agent_log"], "\n".join([
            "Cannot open directory /usr/local/ssl/certs to load OpenSSL certificates.",
            "error: not signed in", summary]) + "\n")

    def test_a_failed_kiro_runs_text_lines_are_cut_to_fit(self):  # R367
        final = json.dumps({"type": "runFinished", "data": {"status": "error", "finalText": ""}})
        text = "first\n" + "x" * 50 + "\nlast\n" + final + "\n"
        limit = len(final) + 1 + len("...\n") + len("last\n") + 3   # the marker counts too
        self.cfg = self.reload(HISTORY_LOGS="on", HISTORY_LOG_MAX=str(limit))
        name = self.done_operator()
        self.log(name, text)
        sessions.close(self.cfg, name)
        kept = self.row(name)["agent_log"]
        self.assertEqual(kept, "...\nlast\n" + final + "\n")   # the long line is left out
        self.assertLessEqual(len(kept.encode("utf-8")), limit)

    def test_a_kiro_log_without_its_summary_keeps_its_end(self):  # R367 R354
        self.cfg = self.reload(HISTORY_LOGS="on", HISTORY_LOG_MAX="100")
        name = self.done_operator()
        with open(os.path.join(FIXTURES, "kiro-acp-run.jsonl")) as f:
            text = "".join(f.readlines()[:-1])           # killed before its runFinished
        self.log(name, text)
        sessions.close(self.cfg, name)
        self.assertEqual(self.row(name)["agent_log"], "...\n" + text[-100:])

    def test_no_log_doesnt_stop_the_closing(self):  # R354
        self.cfg = self.reload(HISTORY_LOGS="on")
        name = self.done_operator()
        sessions.close(self.cfg, name)
        row = self.row(name)
        self.assertEqual((row["closed"], row["agent_log"]), (True, None))


class TestClosedSessionsAreHistory(HistoryCase):
    @testenv.slow
    def test_closed_sessions_are_neither_active_nor_inactive(self):  # R120 R357 R91
        self.start_loop()
        with self.m() as m:
            [op] = [s["name"] for s in m.list("session")]
            self.assertTrue(m.pending_contributions())
        sessions.close(self.cfg, op)
        with self.m() as m:
            self.assertFalse(m.pending_contributions())
            with self.assertRaises(msm.MSMError):    # nothing to curate in phase plan
                m.session_create("curator")

    def test_a_closed_auditor_doesnt_block_the_next(self):  # R357
        with self.m() as m:
            m.loop_start()
            a = m.session_create("auditor")["name"]
            m.session_status(a, "done")
        sessions.close(self.cfg, a)
        with self.m() as m:
            m.create("audit", {"period": {"from": "a", "to": "b"}, "summary": "s"})
            self.assertTrue(m.session_create("auditor")["name"].startswith("auditor2-"))

    @testenv.slow
    def test_worker_numbers_count_closed_workers(self):  # R123
        with self.m() as m:
            m.loop_start()
            p = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=p) as m:
            m.cycle_create({"planner_session": p, "headline": "h", "tasks": [
                {"shortname": s, "instructions": "i", "branch": p} for s in ("a", "b")]})
            m.session_status(p, "done")
        w1 = sessions.create(self.cfg, "worker")["name"]
        sessions.close(self.cfg, w1)                  # its task goes back to waiting
        with self.m() as m:                           # R68
            t = msm.to_dict(m.one("SELECT * FROM tasks WHERE shortname = 'a'"))
        self.assertEqual((t["status"], t["session"], t["started_at"]), ("waiting", None, None))
        w2 = sessions.create(self.cfg, "worker")["name"]
        self.assertTrue(w2.startswith("cycle1-worker2-"), w2)

    @testenv.slow
    def test_list_includes_closed_without_the_log_and_filters_open(self):  # R357
        self.cfg = self.reload(HISTORY_LOGS="on")
        closed = self.done_operator("a")
        self.log(closed, "kept")
        sessions.close(self.cfg, closed)
        open_ = sessions.create(self.cfg, "operator", "b")["name"]
        with self.m() as m:
            rows = {s["name"]: s for s in m.list("session")}
            self.assertEqual(set(rows), {closed, open_})
            self.assertNotIn("agent_log", rows[closed])
            self.assertEqual([s["name"] for s in m.list("session", '{"closed": false}')], [open_])
            self.assertEqual(msm.to_dict(m.get_row("session", closed))["agent_log"], "kept")


@testenv.slow
class TestRemove(HistoryCase):
    def run_msm(self, *args, session=None):
        env = dict(os.environ, MSM_DB=self.cfg.db)
        env.pop("LOOP_SESSION", None)
        if session:
            env["LOOP_SESSION"] = session
        return subprocess.run([MSM, *args], env=env, capture_output=True, text=True)

    def test_only_the_operator_removes_and_only_closed_sessions(self):  # R356
        closed = self.done_operator("a")
        sessions.close(self.cfg, closed)
        open_ = sessions.create(self.cfg, "operator", "b")["name"]
        with self.m() as m:
            m.loop_start()
            auditor = m.session_create("auditor")["name"]
        self.assertEqual(self.run_msm("session", "remove", open_).returncode, msm.EPERM)
        self.assertEqual(self.run_msm("session", "remove", closed, session=auditor).returncode,
                         msm.EPERM)
        self.assertEqual(self.run_msm("session", "remove", closed, session=open_).returncode, 0)
        self.assertEqual(self.run_msm("session", "get", closed).returncode, msm.ENOENT)


@testenv.slow
class TestKind(HistoryCase):
    def run_msm(self, *args):
        env = dict(os.environ, MSM_DB=self.cfg.db)
        env.pop("LOOP_SESSION", None)
        return subprocess.run([MSM, *args], env=env, capture_output=True, text=True)

    def test_kind_is_set_at_create_for_operator_sessions_only(self):  # R360 R44
        p = self.run_msm("session", "create", "operator", "ann", "--kind", "interactive")
        self.assertEqual(p.returncode, 0, p.stderr)
        made = json.loads(p.stdout)
        self.assertEqual(made["kind"], "interactive")
        p = self.run_msm("session", "create", "--kind", "one_shot", "operator", "bo")   # anywhere in the line
        self.assertEqual(json.loads(p.stdout)["kind"], "one_shot")
        self.assertIsNone(json.loads(self.run_msm("session", "create", "operator", "cy").stdout)["kind"])
        for bad in (("operator", "dee", "--kind", "manual"), ("auditor", "--kind", "one_shot"),
                    ("operator", "eve", "--kind")):
            with self.subTest(args=bad):
                self.assertEqual(self.run_msm("session", "create", *bad).returncode, msm.EINVAL)
        self.assertEqual(self.run_msm("session", "update", made["name"], '{"kind": "one_shot"}').returncode,
                         msm.EINVAL)                        # never changes
        sessions.close(self.cfg, made["name"])
        self.assertEqual(self.row(made["name"])["kind"], "interactive")   # kept once closed


class TestCancel(HistoryCase):
    def test_a_done_session_cancelled_ends_when_cancelled(self):  # R353 R355
        name = self.done_operator()
        with self.m() as m:
            m.db.execute("UPDATE sessions SET ended_at = '2000-01-01T00:00:00Z' WHERE name = ?", (name,))
        sessions.close(self.cfg, name, protected={name}, cancelled=True)
        self.assertNotEqual(self.row(name)["ended_at"], "2000-01-01T00:00:00Z")

    def test_cancel_closes_as_cancelled_and_only_operator_sessions(self):  # R355
        name = sessions.create(self.cfg, "operator", "mars")["name"]
        sessions.close(self.cfg, name, protected={name}, cancelled=True)
        row = self.row(name)
        self.assertEqual((row["status"], row["closed"]), ("cancelled", True))
        self.assertIsNotNone(row["ended_at"])
        self.assertTrue(self.branch(name))
        with self.m() as m:
            m.loop_start()
            a = m.session_create("auditor")["name"]
            with self.assertRaises(msm.MSMError):
                m.session_close(a, cancelled=True)


if __name__ == "__main__":
    unittest.main()
