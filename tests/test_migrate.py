"""`10km init`'s migration of a version 3 loop.db to version 4 (tenkm.migrate; R84,
R359, R409). The migration is in the code and the changelog, not the requirements.

Each test builds a version 3 database as 10km 0.3 made it (its schema, copied here),
holding what a loop has: agents' and the Dispatcher's escalations, backlog items,
uuids in task instructions, issue descriptions and resolutions and cycle reports,
and notices keyed by issue uuids.
"""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from tenkm import dispatch, init, migrate, msm  # noqa: E402

V3_SCHEMA = """
CREATE TABLE loop (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  current_cycle INTEGER NOT NULL,
  last_audit INTEGER NOT NULL,
  empty_cycles INTEGER NOT NULL,
  phase TEXT NOT NULL CHECK (phase IN ('plan','execute','curate')),
  stopped INTEGER NOT NULL,
  reason TEXT,
  updated_at TEXT NOT NULL);
CREATE TABLE sessions (
  name TEXT PRIMARY KEY,
  role TEXT NOT NULL CHECK (role IN ('planner','worker','curator','auditor','operator')),
  cycle INTEGER,
  status TEXT NOT NULL CHECK (status IN ('active','done','expired','cancelled')),
  handle TEXT,
  working_directory TEXT,
  kind TEXT CHECK (kind IN ('one_shot','interactive')),
  started_at TEXT NOT NULL,
  ended_at TEXT,
  closed INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL,
  credits REAL,
  agent_log TEXT);
CREATE TABLE cycles (
  id INTEGER PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('open','closed')),
  planner_session TEXT,
  planned_at TEXT NOT NULL,
  headline TEXT,
  report TEXT,
  curator_session TEXT,
  curated_at TEXT);
CREATE TABLE tasks (
  id TEXT PRIMARY KEY,
  seq INTEGER NOT NULL,
  cycle INTEGER NOT NULL,
  shortname TEXT NOT NULL,
  instructions TEXT NOT NULL,
  branch TEXT NOT NULL,
  session TEXT,
  report TEXT,
  status TEXT NOT NULL CHECK (status IN ('waiting','active','done','expired','accepted','rejected')),
  created_at TEXT NOT NULL,
  started_at TEXT,
  done_at TEXT,
  curated_at TEXT);
CREATE TABLE issues (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL CHECK (type IN ('escalation','backlog')),
  title TEXT NOT NULL,
  description TEXT,
  assigner_session TEXT,
  assigner_role TEXT NOT NULL
    CHECK (assigner_role IN ('planner','curator','auditor','operator','worker')),
  assignee_role TEXT CHECK (assignee_role IN ('planner','curator','auditor','operator')),
  severity TEXT NOT NULL DEFAULT 'low' CHECK (severity IN ('low','high','blocking')),
  urgent_if TEXT,
  status TEXT NOT NULL CHECK (status IN ('open','answered','resolved')),
  branch TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  resolved_at TEXT,
  resolution TEXT);
CREATE TABLE audits (
  id INTEGER PRIMARY KEY,
  period TEXT NOT NULL,
  summary TEXT NOT NULL,
  created_at TEXT NOT NULL);
"""

# (key, type, title, assigner_session, assigner_role, assignee_role, severity, status, created_at)
ISSUES = (
    ("c", "escalation", "ESC2: Which parser?", "cycle2-planner-aaaa", "planner", "operator", "high",
     "open", "2026-11-02T00:00:00Z"),
    ("a", "backlog", "Faster tests", None, "operator", "planner", "low", "open", "2026-11-01T00:00:00Z"),
    ("b", "escalation", "ESC1: Budget reached: 130 of 120 credits spent", None, "operator", "operator",
     "blocking", "resolved", "2026-11-02T00:00:00Z"),   # same time as c: by rowid, after it
    ("d", "escalation", "ESC3: Budget nearly reached: 108 of 120 credits spent (90%)", None, "operator",
     "operator", "high", "open", "2026-11-03T00:00:00Z"),
    ("e", "escalation", "ESC4: Agent may still be running: cycle3-worker1-bbbb", None, "operator",
     "operator", "high", "open", "2026-11-04T00:00:00Z"),
    ("f", "escalation", "ESC5: Budget reached: an agent's, not the Dispatcher's",
     "cycle3-curator-cccc", "curator", "operator", "low", "open", "2026-11-05T00:00:00Z"),
)
WANT_IDS = {"a": 1, "c": 2, "b": 3, "d": 4, "e": 5, "f": 6}


class MigrateCase(LoopCase):
    """A loop whose database is version 3, with ISSUES in it."""

    def setUp(self):
        super().setUp()
        for path in (self.cfg.db, self.cfg.db + "-wal", self.cfg.db + "-shm"):
            if os.path.exists(path):
                os.remove(path)
        self.uuids = {key: str(uuid.uuid4()) for key, *_ in ISSUES}
        u = self.uuids
        db = sqlite3.connect(self.cfg.db)
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(V3_SCHEMA)
        db.execute("PRAGMA user_version = 3")
        db.execute("INSERT INTO loop VALUES (1, 3, 1, 0, 'plan', 1, 'upgrade', '2026-11-05T00:00:00Z')")
        for key, *row in ISSUES:
            db.execute("INSERT INTO issues (id, type, title, assigner_session, assigner_role, assignee_role, "
                       "severity, status, created_at, description, resolution) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (u[key], *row, f"See {u['a']} and {u['c'].upper()}.",
                        f"Done with {u['b']}." if key == "b" else None))
        db.execute("INSERT INTO cycles (id, status, planned_at, report) VALUES "
                   "(1, 'closed', '2026-11-01T00:00:00Z', ?)", (f"Resolved {u['a']}; unknown 00000000-0000-0000-0000-000000000000.",))
        db.execute("INSERT INTO tasks (id, seq, cycle, shortname, instructions, branch, status, created_at) "
                   "VALUES ('t-1', 0, 1, 'tests', ?, 'b', 'accepted', '2026-11-01T00:00:00Z')",
                   (f"Do backlog item {u['a']}.",))
        db.execute("INSERT INTO sessions (name, role, status, started_at, working_directory) VALUES "
                   "('operator-alice-aaaa', 'operator', 'active', '2026-11-05T00:00:00Z', '/x')")
        db.commit()
        db.close()
        with open(os.path.join(self.cfg.state_dir, "notices.json"), "w") as f:
            json.dump({f"escalation-{u['c']}": "2026-11-02T00:00:01Z",
                       f"budget-reached-{u['b']}": {"commands": ["abc"]},
                       "db-missing": "2026-11-01T00:00:00Z",
                       "launch-held-worker-cycle1-worker1-x": "2026-11-01T00:00:00Z"}, f)
        self.log = msm.action_log_path(self.cfg.db)

    def issues(self):
        with msm.transaction(self.cfg.db) as m:
            return {i["id"]: i for i in m.list("issue")}

    def notices(self):
        with open(os.path.join(self.cfg.state_dir, "notices.json")) as f:
            return json.load(f)

    def log_lines(self):
        with open(self.log) as f:
            return [json.loads(line) for line in f if '"issue migrate"' in line]

    def backups(self):
        d = os.path.dirname(self.cfg.db)
        return sorted(n for n in os.listdir(d) if n.startswith("loop.db.v3-") and n.endswith(".bak"))


class TestMigration(MigrateCase):
    def test_other_commands_refuse_version_3_saying_to_run_init(self):  # R359
        with self.assertRaises(msm.MSMError) as e:
            with msm.transaction(self.cfg.db) as m:
                m.loop_get()
        self.assertEqual(e.exception.code, msm.EPERM)
        self.assertIn("version 3", e.exception.message)
        self.assertIn("`10km init`", e.exception.message)
        with self.assertRaises(msm.MSMError):  # kickoff, start: init without the migration
            init.run(self.cfg)

    def test_issues_numbered_by_creation_ties_by_rowid(self):  # R84 R409
        result = init.run(self.cfg, migrate=True)
        self.assertEqual(result["database"], "migrated")
        self.assertEqual((result["migration"]["from"], result["migration"]["to"],
                          result["migration"]["issues"]), (3, 4, 6))
        issues = self.issues()
        by_title = {i["title"]: n for n, i in issues.items()}
        for key, _, title, *_ in ISSUES:
            want = migrate.BUDGET_TITLE.sub("", title) if key in "bd" else title
            self.assertEqual(by_title[want], WANT_IDS[key], key)
        with msm.transaction(self.cfg.db) as m:
            self.assertEqual(m.loop_get()["last_issue"], 6)
            loop = m.loop_get()
            self.assertEqual((loop["reason"], loop["current_cycle"], loop["last_audit"],
                              loop["phase"], loop["stopped"]), ("upgrade", 3, 1, "plan", 1))
            self.assertNotIn("empty_cycles", loop)  # version 4 drops it
            self.assertEqual(m.db.execute("PRAGMA user_version").fetchone()[0], 4)
            new = m.create("issue", {"type": "backlog", "title": "next"})
        self.assertEqual(new["id"], 7)

    def test_titles_kept_but_the_dispatchers_budget_label(self):  # R375 R376
        init.run(self.cfg, migrate=True)
        titles = {n: i["title"] for n, i in self.issues().items()}
        self.assertEqual(titles[3], "Budget reached: 130 of 120 credits spent")
        self.assertEqual(titles[4], "Budget nearly reached: 108 of 120 credits spent (90%)")
        self.assertEqual(titles[2], "ESC2: Which parser?")              # an agent's label stays
        self.assertEqual(titles[5], "ESC4: Agent may still be running: cycle3-worker1-bbbb")
        self.assertEqual(titles[6], "ESC5: Budget reached: an agent's, not the Dispatcher's")

    def test_uuids_in_text_become_issue_ids(self):  # R409
        init.run(self.cfg, migrate=True)
        issues = self.issues()
        self.assertEqual(issues[2]["description"], "See issue1 and issue2.")
        self.assertEqual(issues[3]["resolution"], "Done with issue3.")
        with msm.transaction(self.cfg.db) as m:
            self.assertEqual(m.get_row("task", "t-1")["instructions"], "Do backlog item issue1.")
            self.assertEqual(m.cycle_get(1)["report"],
                             "Resolved issue1; unknown 00000000-0000-0000-0000-000000000000.")

    def test_notices_renamed_and_mapping_logged(self):  # R89
        init.run(self.cfg, migrate=True)
        self.assertEqual(self.notices(), {
            "escalation-2": "2026-11-02T00:00:01Z", "budget-reached-3": {"commands": ["abc"]},
            "db-missing": "2026-11-01T00:00:00Z",
            "launch-held-worker-cycle1-worker1-x": "2026-11-01T00:00:00Z"})
        lines = self.log_lines()
        self.assertEqual({(e["uuid"], e["id"]) for e in lines},
                         {(self.uuids[k], n) for k, n in WANT_IDS.items()})
        self.assertEqual(len(lines), 6)

    def test_a_backup_first(self):
        init.run(self.cfg, migrate=True)
        [name] = self.backups()
        backup = sqlite3.connect(os.path.join(os.path.dirname(self.cfg.db), name))
        try:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(sorted(r[0] for r in backup.execute("SELECT id FROM issues")),
                             sorted(self.uuids.values()))
        finally:
            backup.close()

    def test_idempotent(self):
        first = init.run(self.cfg, migrate=True)
        issues, notices, lines = self.issues(), self.notices(), self.log_lines()
        again = init.run(self.cfg, migrate=True)
        self.assertEqual((first["database"], again["database"]), ("migrated", "existing"))
        self.assertEqual((self.issues(), self.notices(), self.log_lines()), (issues, notices, lines))
        self.assertEqual(len(self.backups()), 1)

    def test_a_rerun_after_a_failed_commit_gives_the_same_result(self):
        """The notices and the action log are written before the commit: a migration that
        fails after them, then runs again, renames and logs nothing twice."""
        real = migrate.log_mapping

        def then_fail(*a, **k):
            real(*a, **k)
            raise OSError("crash before the commit")
        with mock.patch.object(migrate, "log_mapping", then_fail):
            with self.assertRaises(OSError):
                init.run(self.cfg, migrate=True)
        with sqlite3.connect(self.cfg.db) as db:   # rolled back: still version 3
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
        init.run(self.cfg, migrate=True)
        self.assertEqual(len(self.log_lines()), 6)
        self.assertIn("escalation-2", self.notices())
        self.assertEqual(sorted(self.issues()), [1, 2, 3, 4, 5, 6])

    def test_refused_while_an_agent_session_is_active(self):
        self.cfg = self.reload(WORKER_TIMEOUT="3600")
        started = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("INSERT INTO sessions (name, role, cycle, status, started_at, working_directory) "
                       "VALUES ('cycle3-worker1-bbbb', 'worker', 3, 'active', ?, '/x')", (started,))
        with self.assertRaises(msm.MSMError) as e:
            init.run(self.cfg, migrate=True)
        self.assertEqual(e.exception.code, msm.EPERM)
        self.assertIn("cycle3-worker1-bbbb", e.exception.message)
        with sqlite3.connect(self.cfg.db) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
        self.assertEqual(self.backups(), [])
        self.assertIn(f"escalation-{self.uuids['c']}", self.notices())
        self.assertFalse(os.path.exists(self.log) and self.log_lines())

    def test_runs_while_the_loop_runs(self):
        """Once the release is merged the loop may be running: only active agent
        sessions hold the migration."""
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("UPDATE loop SET stopped = 0, reason = NULL")
        self.assertEqual(init.run(self.cfg, migrate=True)["database"], "migrated")
        with msm.transaction(self.cfg.db) as m:
            self.assertFalse(m.loop_get()["stopped"])

    def test_a_session_whose_agent_exited_doesnt_hold_it(self):
        """The Curator that merged the release: its last msm calls were refused on
        version 3, so its session is still active, its agent gone."""
        name = "cycle3-curator-dddd"
        self.cfg = self.reload(START_GRACE="180", CURATOR_TIMEOUT="3600")
        # Past START_GRACE, well within the Curator's time-out: expired as not running.
        started = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                       "working_directory) VALUES (?, 'curator', 3, 'active', "
                       "'process:999999999:Sun Nov 15 19:00:00 2026', ?, '/x')",
                       (name, started))
            db.execute("UPDATE loop SET stopped = 0, reason = NULL")
        self.assertEqual(init.run(self.cfg, migrate=True)["database"], "migrated")
        dispatch.run_pass(self.reload(LOOP_AGENT="", START_GRACE="180",
                                      CURATOR_TIMEOUT="3600"))  # R159: expired as not running
        with msm.transaction(self.cfg.db) as m:
            self.assertEqual(m.get_row("session", name)["status"], "expired")
        with open(self.log) as f:
            self.assertIn('"reason": "not running"', f.read())

    def test_a_session_whose_agent_may_run_holds_it(self):
        """A handle its launcher can't check (no start time, a launch in progress) may
        still run its agent."""
        self.cfg = self.reload(CURATOR_TIMEOUT="3600")
        started = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for handle in ("process:999999999:", "pending:999999999", None):
            with self.subTest(handle=handle):
                with sqlite3.connect(self.cfg.db) as db:
                    db.execute("DELETE FROM sessions WHERE role = 'curator'")
                    db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                               "working_directory) VALUES ('cycle3-curator-eeee', 'curator', 3, "
                               "'active', ?, ?, '/x')", (handle, started))
                with self.assertRaises(msm.MSMError) as e:
                    init.run(self.cfg, migrate=True)
                self.assertIn("cycle3-curator-eeee", e.exception.message)

    def test_a_session_past_its_time_out_doesnt_hold_it(self):
        """On version 3 nothing times sessions out: one a crash left without a handle
        would hold the migration for ever. The first pass after it expires it (R155)."""
        self.cfg = self.reload(CURATOR_TIMEOUT="3600")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                       "working_directory) VALUES ('cycle3-curator-ffff', 'curator', 3, 'active', "
                       "'pending:999999999', '2026-11-05T00:00:00Z', '/x')")
        self.assertEqual(init.run(self.cfg, migrate=True)["database"], "migrated")

    def test_10km_init_migrates(self):
        env = dict(os.environ, LOOP_ROOT=self.root)
        env.pop("LOOP_SESSION", None)
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "init"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["database"], "migrated")
        p = subprocess.run([os.path.join(testenv.BIN, "msm"), "issue", "get", "issue2"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout)["title"], "ESC2: Which parser?")


if __name__ == "__main__":
    unittest.main()
