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

    def test_answered_without_an_assigner_role(self):  # R10
        data = load_golden()
        data["answered"][0]["assigner_role"] = None
        self.assertIn("[escalation] Which way  -> ?  answered", status.text(data, CET))

    def test_invalid_budget(self):  # R378
        data = load_golden()
        data["budget"] = {"valid": False, "error": "BUDGET_TOTAL 'lots' is not a number above 0",
                          "source": "config.json", "total": None, "spent": None, "unit": None,
                          "percent": None, "dollars_not_counted": False}
        self.assertEqual(schemacheck.validate(loopdata.OUT["status.get"], data), [])
        self.assertIn("\nBudget: BUDGET_TOTAL 'lots' is not a number above 0 (from config.json); "
                      "not checked\n", status.text(data, CET))


class TestBounds(unittest.TestCase):
    def test_lists_capped_and_text_cut(self):  # R394
        data = load_golden()
        many = 3 * status.LIST_CAP
        data["repos"] = [dict(data["repos"][0], name=f"r{n}", subject="s" * 500) for n in range(many)]
        data["escalations"] = [dict(data["escalations"][0], id=f"e{n}", title="t" * 500)
                               for n in range(many)]
        data["cycle"]["report"] = "r" * 5000
        for key in [k for k in data if k.endswith("_total")] + ["truncated"]:
            del data[key]
        status._bound(data)
        self.assertTrue(data["truncated"])
        self.assertEqual((len(data["repos"]), data["repos_total"]), (status.LIST_CAP, many))
        self.assertEqual(data["escalations_total"], many)
        self.assertEqual(data["escalations"][0]["title"], "t" * (status.TEXT_CAP - 3) + "...")
        self.assertEqual(len(data["cycle"]["report"]), status.REPORT_CAP)
        self.assertTrue(data["cycle"]["report"].endswith(status.CUT))
        text = status.text(data, CET)
        self.assertIn("\nOpen escalations: 30\n", text)
        self.assertEqual(text.count(f"... and {many - status.LIST_CAP} more"), 2)  # escalations, repos
        self.assertFalse(load_golden()["truncated"])


class TestCollect(LoopCase):
    env = {"WORKER_TIMEOUT": "5400", "BUDGET_TOTAL": "120"}

    def build(self):
        """A loop with something in every part of the report, at fixed times."""
        with self.m() as m:
            m.loop_start()
            db = m.db
            db.execute("UPDATE loop SET current_cycle = 1, phase = 'execute', empty_cycles = 1")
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
            for row in (("e-high", "escalation", "Which parser?", "planner", "high", "open",
                         "2026-11-15T16:00:00Z", None),
                        ("e-block", "escalation", "Pick a licence", "operator", "blocking", "open",
                         "2026-11-13T18:00:00Z", None),
                        ("b-1", "backlog", "Faster tests", "planner", "low", "open",
                         "2026-11-15T10:00:00Z", None),
                        ("e-done", "escalation", "Which way", "operator", "low", "answered",
                         "2026-11-15T17:00:00Z", "2026-11-15T18:30:00Z")):
                db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, "
                           "severity, status, created_at, answered_at) VALUES "
                           "(?, ?, ?, 'curator', ?, ?, ?, ?, ?)", row)
            db.execute("INSERT INTO audits (period, summary, created_at) VALUES "
                       "('{}', 's', '2026-11-15T12:00:00Z')")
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
        writer.execute("UPDATE loop SET empty_cycles = 7")
        data = status.collect(self.cfg, now=NOW)
        self.assertEqual(data["loop"]["empty_cycles"], 1)   # the last committed state
        writer.execute("ROLLBACK")
        with msm.reading(self.cfg.db) as m:
            with self.assertRaises(sqlite3.OperationalError):
                m.db.execute("UPDATE loop SET empty_cycles = 9")
        with msm.reading(self.cfg.db) as m:
            self.assertEqual(m.loop_get()["empty_cycles"], 1)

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

    def test_a_large_loop_is_capped_and_under_the_payload_budget(self):  # R394 M57 M114
        self.build()
        many, long = 4 * status.LIST_CAP, "x" * 2000
        with self.m() as m:
            db = m.db
            db.execute("UPDATE cycles SET headline = ?, report = ?", (long, long))
            db.execute("UPDATE loop SET reason = ?", (long,))
            for n in range(many):
                db.execute("INSERT INTO tasks (id, seq, cycle, shortname, instructions, branch, status, "
                           "created_at) VALUES (?, ?, 1, ?, 'x', 'b', 'waiting', '2026-11-15T18:35:00Z')",
                           (f"1-{n + 10}-big", n + 10, f"task-{n}-" + long))
                for status_, ended in (("active", None), ("done", "2026-11-15T18:30:00Z")):
                    db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                               "ended_at) VALUES (?, 'worker', 1, ?, ?, '2026-11-15T18:00:00Z', ?)",
                               (f"cycle1-worker{n}-{status_}-{'k' * 40}", status_,
                                f"process:999999999:{'h' * 40}", ended))
                for kind, st in (("escalation", "open"), ("escalation", "answered")):
                    db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, severity, "
                               "status, created_at, answered_at) VALUES (?, ?, ?, 'curator', 'operator', "
                               "'high', ?, '2026-11-15T16:00:00Z', '2026-11-15T17:00:00Z')",
                               (f"{st}-{n}-{'i' * 20}", kind, f"{st} {n} " + long, st))
        data = status.collect(self.cfg, now=NOW)
        self.assertTrue(data["truncated"])
        self.assertEqual((data["sessions"]["active_total"], len(data["sessions"]["active"])),
                         (many + 2, status.LIST_CAP))
        self.assertEqual((data["cycle"]["tasks_total"], data["escalations_total"], data["answered_total"]),
                         (many + 2, many + 2, many + 1))
        env = dict(os.environ, LOOP_ROOT=self.root)
        p = subprocess.Popen([os.path.join(testenv.BIN, "10km"), "mcp", "--read-only"], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        client = Client(p.stdin, p.stdout)
        self.addCleanup(client.close)
        rid = client.request("tools/call", {"name": "status.get", "arguments": {}})
        message = client.reply(rid)
        result = message["result"]
        self.assertFalse(result["isError"], result["content"])
        self.assertTrue(result["structuredContent"]["truncated"])
        size = len(json.dumps(result, separators=(",", ":")).encode())
        self.assertLess(size, 16 * 1024, size)

    def test_answered_newest_first(self):  # R394: a capped list keeps the newest
        self.build()
        with self.m() as m:
            m.db.execute("INSERT INTO issues (id, type, title, assigner_role, assignee_role, severity, "
                         "status, created_at, answered_at) VALUES ('e-new', 'escalation', 'Later', "
                         "'curator', 'operator', 'low', 'answered', '2026-11-15T17:00:00Z', "
                         "'2026-11-15T18:40:00Z')")
        ids = [i["id"] for i in status.collect(self.cfg, now=NOW)["answered"]]
        self.assertEqual(ids, ["e-new", "e-done"])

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
