"""`10km status --json` (R394) and the text report made from the same data (R10,
R361, R396), against golden files in tests/golden_status/:

    status.json   tenkm.status.collect() on the loop TestCollect builds, at a fixed
                  clock, with the version and the loop repo's commit normalised
    status.txt    tenkm.status.text() of status.json, in CET

Regenerate both after an intended change: GOLDEN_STATUS_UPDATE=1 python3 -m unittest
tests/test_status_json.py, then review the diff.
"""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from datetime import timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
import schemacheck  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_mcp import Client  # noqa: E402
from tenkm import control, loopdata, msm, runloop, status  # noqa: E402

GOLDEN = os.path.join(testenv.TESTS, "golden_status")
UPDATE = os.environ.get("GOLDEN_STATUS_UPDATE") == "1"
CET = timezone(timedelta(hours=1), "CET")
NOW = "2026-11-15T18:47:10Z"   # 19:47 CET
VERSION = {"tenkm": "0.2.0", "commit": "a1b2c3d"}


def dumps(data):
    return json.dumps(data, indent=1, sort_keys=True) + "\n"


def golden(name, text):
    """The golden file's text; with GOLDEN_STATUS_UPDATE=1, (re)write it first."""
    path = os.path.join(GOLDEN, name)
    if UPDATE:
        os.makedirs(GOLDEN, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_golden():
    with open(os.path.join(GOLDEN, "status.json"), encoding="utf-8") as f:
        return json.load(f)


class TestText(unittest.TestCase):
    """The text report is made from the JSON data alone: quick, no loop."""

    def test_golden_text(self):  # R10 R361 R396
        text = status.text(load_golden(), CET) + "\n"
        self.assertEqual(text, golden("status.txt", text))

    def test_golden_conforms_to_the_mcp_schema(self):  # R394 M114
        data = load_golden()
        self.assertEqual(schemacheck.validate(loopdata.OUT["status.get"], data), [])
        self.assertEqual(set(data), set(loopdata.OUT["status.get"]["required"]))
        self.assertLess(len(status.text(data, CET).splitlines()), 60)   # about a page

    def test_unknown_durations_and_no_cycle(self):  # R361
        data = load_golden()
        data["cycle"] = data["budget"] = None
        data["sessions"]["inactive"][0].update(ended_at=None, ran_secs=None)
        data["sessions"]["active"][0].update(running_secs=None, pid=None, handle=None)
        text = status.text(data, CET)
        self.assertNotIn("\nCycle ", text)
        self.assertNotIn("Budget:", text)
        self.assertRegex(text, r"\n  c1-w1-aaaa\s+started 19:00\s+running for \? of 1h30m\s+no handle\n")
        self.assertRegex(text, r"\n  op-alice-bbbb\s+started Nov 14 22:00\s+ran \?\s+done\n")

    def test_invalid_budget(self):  # R378
        data = load_golden()
        data["budget"] = {"valid": False, "error": "BUDGET_TOTAL 'lots' is not a number above 0",
                          "source": "config.json", "total": None, "spent": None, "unit": None,
                          "percent": None, "dollars_not_counted": False}
        self.assertEqual(schemacheck.validate(loopdata.OUT["status.get"], data), [])
        self.assertIn("\nBudget: BUDGET_TOTAL 'lots' is not a number above 0 (from config.json); "
                      "not checked\n", status.text(data, CET))


class TestCut(unittest.TestCase):
    def test_free_text_is_cut_with_dots(self):  # R394
        limit = status.LIMITS["title"]
        self.assertEqual(status._cut("t" * limit, "title"), "t" * limit)
        self.assertEqual(status._cut("t" * (limit + 1), "title"), "t" * (limit - 3) + "...")
        self.assertIsNone(status._cut(None, "title"))
        self.assertEqual(len(status._cut("\U0001F600" * 500, "report")), status.LIMITS["report"])


class TestCollect(LoopCase):
    env = {"WORKER_TIMEOUT": "5400", "BUDGET_TOTAL": "120"}

    def build(self):
        """A loop with something in every part of the report, at fixed times."""
        with self.m() as m:
            m.loop_start()
            db = m.db
            db.execute("UPDATE loop SET current_cycle = 1, phase = 'execute'")
            db.execute("INSERT INTO cycles (id, status, planned_at, headline) VALUES "
                       "(1, 'open', '2026-11-15T18:35:00Z', 'PH1: DEL2 and DEL3')")
            for seq, (short, task_status, session) in enumerate(
                    (("msm-fixes", "active", "c1-w1-aaaa"), ("docs", "waiting", None)), 1):
                db.execute("INSERT INTO tasks (id, seq, cycle, shortname, instructions, branch, "
                           "session, status, created_at) VALUES (?, ?, 1, ?, 'x', 'b', ?, ?, "
                           "'2026-11-15T18:35:00Z')", (f"1-{seq}-t", seq, short, session,
                                                       task_status))
            for row in (("c1-w1-aaaa", "worker", 1, "active", "process:999999999:Sun Nov 15 19:00:00 2026",
                         "2026-11-15T18:00:00Z", None),
                        ("op-run-cccc", "operator", None, "active", None, "2026-11-15T18:40:00Z", None),
                        ("op-alice-bbbb", "operator", None, "done", None, "2026-11-14T21:00:00Z",
                         "2026-11-14T22:05:00Z")):
                db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                           "ended_at) VALUES (?, ?, ?, ?, ?, ?, ?)", row)
            # (id, type, title, assigner_role, assignee_role, severity, status, created, answered)
            for row in ((1, "escalation", "Which parser?", "curator", "planner", "high", "open",
                         "2026-11-15T16:00:00Z", None),                  # another role's: a count
                        (2, "escalation", "Pick a licence", "curator", "operator", "blocking",
                         "open", "2026-11-14T18:00:00Z", None),
                        (3, "escalation", "Old question", "auditor", "operator", "high", "open",
                         "2026-11-13T18:00:00Z", None),                  # older, after blocking
                        (4, "backlog", "Faster tests", "operator", "planner", "low", "open",
                         "2026-11-15T10:00:00Z", None),
                        (5, "escalation", "Which way", "operator", "planner", "low", "answered",
                         "2026-11-15T17:00:00Z", "2026-11-15T18:30:00Z"),   # the operator's: listed
                        (6, "escalation", "Theirs", "curator", "planner", "low", "answered",
                         "2026-11-15T17:00:00Z", "2026-11-15T18:31:00Z")):  # not the operator's
                db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, "
                           "severity, status, created_at, answered_at) VALUES "
                           "(?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
            db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed, "
                       "schedule, report) VALUES ('auditor1-x', 'auditor', 'done', "
                       "'2026-11-15T11:00:00Z', '2026-11-15T12:00:00Z', 1, 'auditor', 's')")
            db.execute("UPDATE schedules SET due_at = '2026-11-16T07:00:00Z', "
                       "last_session = 'auditor1-x' WHERE name = 'auditor'")
        with open(os.path.join(self.cfg.state_dir, "dispatch.json"), "w") as f:
            json.dump({"started_at": "2026-11-15T18:46:28Z", "finished_at": "2026-11-15T18:46:30Z",
                       "result": "ok"}, f)
        with open(self.cfg.usage_log, "a") as f:
            f.write(json.dumps({"session": "c1-w0", "credits": 108}) + "\n")
        env = dict(os.environ, GIT_COMMITTER_DATE="2026-11-15T18:53:10+01:00",
                   GIT_AUTHOR_DATE="2026-11-15T18:53:10+01:00")
        subprocess.run(["git", "-C", self.cfg.repo_path("project"), "commit", "-q",
                        "--allow-empty", "-m", "Parser: split on spaces"], env=env, check=True)

    def normalised(self, data):
        """The data without what differs from run to run: 10km's own revision and
        the loop repo's commit (the template's), each repo's sha."""
        data["version"] = dict(VERSION)
        for r in data["repos"]:
            r["commit"] = "0123abc" if r["commit"] else None
            if r["name"] == "loop":
                r["committed_at"] = "2026-11-15T09:00:00Z"
        return data

    def test_golden_json(self):  # R394 R361 R396
        self.build()
        data = status.collect(self.cfg, now=NOW)
        self.assertEqual(schemacheck.validate(loopdata.OUT["status.get"], data), [])
        project = [r for r in data["repos"] if r["name"] == "project"][0]
        self.assertEqual(project["committed_at"], "2026-11-15T17:53:10Z")  # git's offset, as UTC
        self.assertEqual(set(data["version"]), {"tenkm", "commit"})
        got = dumps(self.normalised(data))
        self.assertEqual(got, golden("status.json", got))

    def test_command_prints_the_same_data(self):  # R394
        self.build()
        env = dict(os.environ, LOOP_ROOT=self.root)
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "status", "--json"], env=env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual(p.stdout.count("\n"), 1)   # compact: not a terminal
        data = json.loads(p.stdout)
        self.assertEqual(schemacheck.validate(loopdata.OUT["status.get"], data), [])
        want = status.collect(self.cfg, now=data["generated_at"])
        self.assertEqual(data, want)
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "status", "--yaml"], env=env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual((p.returncode, p.stdout), (1, ""))
        self.assertIn("usage: 10km status [--json]", p.stderr)

    def test_reads_without_a_write_lock(self):  # R394: a report waits for no writer
        self.build()
        writer = sqlite3.connect(self.cfg.db, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")   # as an msm call in progress
        writer.execute("UPDATE loop SET current_cycle = 7")
        data = status.collect(self.cfg, now=NOW)
        self.assertEqual(data["loop"]["cycle"], 1)   # the last committed state
        writer.execute("ROLLBACK")
        with msm.reading(self.cfg.db) as m:
            with self.assertRaises(sqlite3.OperationalError):
                m.db.execute("UPDATE loop SET current_cycle = 9")
        with msm.reading(self.cfg.db) as m:
            self.assertEqual(m.loop_get()["current_cycle"], 1)

    def test_dispatch_interval_as_run_loop_reads_it(self):  # R337
        self.build()
        for value, secs, overdue in (("", 60, False), ("90.5", 90.5, False), ("bad", 60, False),
                                     ("-5", 0, False), ("20", 20, False), ("100", 100, False)):
            with self.subTest(value=value):
                cfg = self.reload(DISPATCH_INTERVAL=value)
                self.assertEqual(runloop.dispatch_interval(cfg), secs)
                d = status.collect(cfg, now=NOW)["dispatcher"]
                self.assertEqual((d["interval_secs"], d["overdue"]), (secs, overdue))
        # The last pass ended at 18:46:30; three intervals of 90.5 s is past two minutes.
        cfg = self.reload(DISPATCH_INTERVAL="90.5")
        self.assertFalse(control.overdue(cfg, "2026-11-15T18:51:00Z"))   # 270 s < 271.5 s
        self.assertTrue(control.overdue(cfg, "2026-11-15T18:51:03Z"))
        self.assertIn("OVERDUE (DISPATCH_INTERVAL 90.5s)",
                      status.report(cfg, now="2026-11-15T18:51:03Z"))

    def test_long_non_ascii_text_is_cut_and_its_size_reasonable(self):  # R394 M57 M114
        """A busy loop: many tasks, sessions, repos and operator escalations, with long
        titles of accents and emoji (6 and 12 bytes each in escaped JSON), and every
        other free text long: all cut; status.get through `10km mcp`, against the 16 KB
        payload budget (M57)."""
        self.build()
        wide = "x\u00e9\U0001F600" * 700
        with self.m() as m:
            db = m.db
            db.execute("UPDATE cycles SET headline = ?, report = ?", (wide, wide))
            db.execute("UPDATE loop SET reason = ?", (wide,))
            db.execute("UPDATE tasks SET shortname = ?", (wide,))
            for n in range(20):
                db.execute("INSERT INTO tasks (id, seq, cycle, shortname, instructions, branch, status, "
                           "created_at) VALUES (?, ?, 1, ?, 'x', 'b', 'waiting', '2026-11-15T18:35:00Z')",
                           (f"1-{n + 10}-big", n + 10, f"{n} {wide}"))
            for n in range(15):
                for st, ended in (("active", None), ("done", "2026-11-15T18:30:00Z")):
                    db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, ended_at) "
                               "VALUES (?, 'worker', 1, ?, ?, '2026-11-15T18:00:00Z', ?)",
                               (f"cycle1-worker{n}-{st}-abcdefgh", st,
                                "process:999999999:Sun Nov 15 19:00:00 2026", ended))
            for n in range(8):
                for st, assigner, assignee in (("open", "curator", "operator"),
                                               ("answered", "operator", "planner")):
                    db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, severity, "
                               "status, created_at, answered_at) VALUES (?, 'escalation', ?, ?, ?, 'high', ?, "
                               "'2026-11-15T16:00:00Z', '2026-11-15T17:00:00Z')",
                               (100 + 2 * n + (st == "answered"), f"{n} {wide}", assigner, assignee, st))
        env = dict(os.environ, GIT_COMMITTER_DATE="2026-11-15T18:54:10+01:00",
                   GIT_AUTHOR_DATE="2026-11-15T18:54:10+01:00")
        for n in range(6):
            repo = self.cfg.repo_path(f"project{n}")
            testenv.project_repo(repo)
        for repo in ["project"] + [f"project{n}" for n in range(6)]:
            subprocess.run(["git", "-C", self.cfg.repo_path(repo), "commit", "-q",
                            "--allow-empty", "-m", wide], env=env, check=True)
        data = status.collect(self.cfg, now=NOW)
        self.assertEqual((len(data["escalations"]), len(data["answered"]), len(data["cycle"]["tasks"]),
                          len(data["sessions"]["active"]), len(data["sessions"]["inactive"]),
                          len(data["repos"])), (4, 4, 22, 17, 16, 8))   # four shown; other lists whole
        self.assertEqual((data["escalations_more"], data["answered_more"]),
                         ({"blocking": 0, "high": 6, "low": 0}, {"blocking": 0, "high": 4, "low": 1}))
        for text, field in ((data["escalations"][2]["title"], "title"), (data["answered"][-1]["title"], "title"),
                            (data["cycle"]["headline"], "headline"), (data["cycle"]["report"], "report"),
                            (data["loop"]["reason"], "reason"), (data["cycle"]["tasks"][0]["shortname"], "shortname"),
                            (data["repos"][1]["subject"], "subject")):
            with self.subTest(field=field):
                self.assertEqual(len(text), status.LIMITS[field])
                self.assertTrue(text.endswith("..."))
        env = dict(os.environ, LOOP_ROOT=self.root)
        p = subprocess.Popen([os.path.join(testenv.BIN, "10km"), "mcp", "--read-only"], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        client = Client(p.stdin, p.stdout)
        self.addCleanup(client.close)
        rid = client.request("tools/call", {"name": "status.get", "arguments": {}})
        result = client.reply(rid)["result"]
        self.assertFalse(result["isError"], result["content"])
        size = len(json.dumps(result, separators=(",", ":")).encode())
        # M57 exempts status.get from the 16 KB budget: what it lists grows with the loop
        # (its sessions, tasks and repos), but it stays reasonable: here, about 30 KB.
        self.assertLess(size, 4 * 16 * 1024, size)

    def test_operator_escalations_and_answers(self):  # R394
        """The four open escalations to the operator of highest severity,
        the most recent first, and the rest counted by severity; the same for the
        answered issues the operator raised, by their answer; other roles' escalations
        as a count, their answered issues not at all."""
        self.build()
        rows = [(7, "escalation", "To nobody", "curator", None, "low", "open",
                 "2026-11-15T17:00:00Z", None),
                (8, "backlog", "Later", "operator", "planner", "low", "answered",
                 "2026-11-15T17:00:00Z", "2026-11-15T18:40:00Z"),
                (9, "decision", "Any type", "auditor", "operator", "low", "open",   # R411: by assignee
                 "2026-11-15T08:00:00Z", None)]
        for n, sev in enumerate(("blocking", "high", "high", "low", "high")):
            rows.append((10 + n, "escalation", f"Op {n}", "curator", "operator", sev, "open",
                         f"2026-11-15T1{n}:00:00Z", None))
            rows.append((20 + n, "escalation", f"Answer {n}", "operator", "planner", sev, "answered",
                         "2026-11-15T09:00:00Z", f"2026-11-15T1{n}:30:00Z"))
        with self.m() as m:
            for row in rows:
                m.db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, severity, "
                             "status, created_at, answered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
        data = status.collect(self.cfg, now=NOW)
        # Open to the operator, whatever the type (R411): 2 (blocking, Nov 14), 3 (high,
        # Nov 13), 9 (a decision), 10..14; 7, with no assignee, is counted with the other
        # roles' issues (as R313 counts only the operator's).
        self.assertEqual([i["id"] for i in data["escalations"]], [10, 2, 14, 12])   # blocking, most recent first
        self.assertEqual(data["escalations_more"], {"blocking": 0, "high": 2, "low": 2})
        self.assertEqual(data["other_issues"], [
            {"assignee_role": None, "type": "escalation", "count": 1},
            {"assignee_role": "planner", "type": "backlog", "count": 1},
            {"assignee_role": "planner", "type": "escalation", "count": 1}])
        # Answered, raised by the operator: 5 (low, 18:30), 8 (low, 18:40), 20..24.
        self.assertEqual([i["id"] for i in data["answered"]], [20, 24, 22, 21])
        self.assertEqual(data["answered_more"], {"blocking": 0, "high": 0, "low": 3})
        text = status.text(data, CET)
        self.assertIn("\nOpen escalations to the operator: 8\n", text)
        self.assertIn("\n  and 4 more: 2 high, 2 low\n", text)
        self.assertIn("\nOther open issues: 3\n  unassigned: 1 escalation\n"
                      "  planner: 1 backlog, 1 escalation\n", text)
        self.assertIn("\nAnswered, for the operator to resolve: 7\n", text)
        self.assertIn("\n  and 3 more: 3 low\n", text)
        self.assertIn("\n  issue20 [blocking escalation] Answer 0  answered ", text)
        data["escalations"][0]["type"] = "decision"
        self.assertIn("\n  issue10 [blocking decision] Op 0  raised ", status.text(data, CET))

    def test_reading_never_masks_the_error_that_ended_it(self):  # R394
        self.build()
        with self.assertRaises(KeyError):
            with msm.reading(self.cfg.db) as m:
                m.db.execute("ROLLBACK")   # the transaction is gone: no second ROLLBACK
                raise KeyError("the real error")
        with self.assertRaises(ValueError):
            with msm.reading(self.cfg.db):
                raise ValueError("the real error")

    def test_without_a_database(self):  # R399
        os.remove(self.cfg.db)
        env = dict(os.environ, LOOP_ROOT=self.root)
        for args in ((), ("--json",)):
            with self.subTest(args=args):
                p = subprocess.run([os.path.join(testenv.BIN, "10km"), "status", *args], env=env,
                                   capture_output=True, text=True, stdin=subprocess.DEVNULL)
                self.assertNotEqual(p.returncode, 0)
                self.assertEqual(p.stdout, "")
                self.assertIn("no database", p.stderr)
                self.assertNotIn("Traceback", p.stderr)
                self.assertFalse(os.path.exists(self.cfg.db))


if __name__ == "__main__":
    unittest.main()
