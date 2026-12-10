"""`10km init`'s migration of a version 4 loop.db to version 5 (tenkm.migrate; R359,
R414, R417). The migration is in the code and the changelog, not the
requirements.

Each test builds a version 4 database as 10km 0.4 made it (its schema, copied here),
holding what a loop has: Auditor sessions and their audits, an audit made outside
any Auditor session, sessions, issues, and the operator's AUDIT_* settings.
"""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from tenkm import config, cron, dispatch, init, migrate, msm  # noqa: E402

V4_SCHEMA = """
CREATE TABLE loop (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  current_cycle INTEGER NOT NULL,
  last_audit INTEGER NOT NULL,
  last_issue INTEGER NOT NULL DEFAULT 0,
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
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL CHECK (length(trim(type)) > 0),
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

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
# (name, started_at, ended_at, status, closed)
AUDITORS = (("auditor1-aaaa", "2026-11-10T07:00:00Z", "2026-11-10T08:00:00Z", "done", 1),
            ("auditor2-bbbb", "2026-11-12T07:00:00Z", "2026-11-12T07:30:00Z", "expired", 1),
            ("auditor3-cccc", "2026-11-18T06:00:00Z", "2026-11-18T07:00:00Z", "done", 0))
# (id, period from, period to, summary, created_at)
# (all dropped by the migration; the backup keeps them).
AUDITS = ((1, "2026-11-01T00:00:00Z", "2026-11-10T07:00:00Z", "first", "2026-11-10T07:50:00Z"),
          (2, "2026-11-10T07:00:00Z", "2026-11-12T07:00:00Z", "late", "2026-11-12T09:00:00Z"),
          (3, "2026-11-12T07:00:00Z", "2026-11-18T06:00:00Z", "third", "2026-11-18T06:40:00Z"),
          (4, "2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z", "orphan", "2026-10-02T00:00:00Z"))


class MigrateCase(LoopCase):
    """A loop whose database is version 4, with AUDITORS and AUDITS in it."""

    settings = {"AUDIT_TIME": "06:30", "AUDIT_TIMEZONE": "Europe/Oslo", "AUDIT_CYCLES_LIMIT": "3",
                "AUDITOR_AGENT": "agent --model x", "AUDITOR_TIMEOUT": "1200"}

    def setUp(self):
        super().setUp()
        for path in (self.cfg.db, self.cfg.db + "-wal", self.cfg.db + "-shm"):
            if os.path.exists(path):
                os.remove(path)
        db = sqlite3.connect(self.cfg.db)
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(V4_SCHEMA)
        db.execute("PRAGMA user_version = 4")
        db.execute("INSERT INTO loop VALUES (1, 3, 4, 1, 'plan', 1, 'upgrade', '2026-11-05T00:00:00Z')")
        for c, at in ((1, "2026-11-09T10:00:00Z"), (2, "2026-11-15T10:00:00Z")):
            db.execute("INSERT INTO cycles (id, status, planned_at, curated_at) VALUES (?, 'closed', ?, ?)",
                       (c, at, at))
        for name, started, ended, status, closed in AUDITORS:
            db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed, "
                       "working_directory) VALUES (?, 'auditor', ?, ?, ?, ?, '/x')",
                       (name, status, started, ended, closed))
        db.execute("INSERT INTO sessions (name, role, status, started_at, working_directory) VALUES "
                   "('operator-alice-aaaa', 'operator', 'active', '2026-11-05T00:00:00Z', '/x')")
        db.execute("INSERT INTO issues (id, type, title, assigner_session, assigner_role, assignee_role, "
                   "status, created_at) VALUES (1, 'backlog', 'Tidy', 'auditor1-aaaa', 'auditor', "
                   "'planner', 'open', '2026-11-10T07:30:00Z')")
        for i, fr, to, summary, at in AUDITS:
            db.execute("INSERT INTO audits VALUES (?, ?, ?, ?)",
                       (i, json.dumps({"from": fr, "to": to}), summary, at))
        db.commit()
        db.close()
        stored, _ = config.read_store_file(self.root)
        testenv.write_settings(self.root, **{k: v for k, v in stored.items()
                                             if k not in self.settings})
        with open(self.cfg.store_path) as f:   # as 10km 0.4's `config set` left them
            data = json.load(f)
        data.update(self.settings)
        with open(self.cfg.store_path, "w") as f:
            json.dump(data, f)

    def migrate(self, now=NOW):
        result = migrate.run(self.cfg, now=now)
        init.run(self.cfg)
        return result

    def session(self, name):
        with msm.transaction(self.cfg.db) as m:
            return msm.to_dict(m.get_row("session", name))

    def schedule(self):
        with msm.transaction(self.cfg.db) as m:
            return msm.to_dict(m.get_row("schedule", "auditor"))

    def stored(self):
        return config.read_store_file(self.root)[0]

    def backups(self):
        d = os.path.dirname(self.cfg.db)
        return sorted(n for n in os.listdir(d) if n.startswith("loop.db.v4-") and n.endswith(".bak"))

    def version(self):
        with sqlite3.connect(self.cfg.db) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]


class TestMigration(MigrateCase):
    def test_other_commands_refuse_version_4_saying_to_run_init(self):  # R359
        with self.assertRaises(msm.MSMError) as e:
            with msm.transaction(self.cfg.db) as m:
                m.loop_get()
        self.assertEqual(e.exception.code, msm.EPERM)
        self.assertIn("version 4", e.exception.message)
        self.assertIn("`10km init`", e.exception.message)
        with self.assertRaises(msm.MSMError):  # kickoff, start: init without the migration
            init.run(self.cfg)

    def test_the_auditor_schedule_from_the_settings(self):  # R414
        result = self.migrate()
        self.assertEqual((result["from"], result["to"]), (4, 5))
        s = self.schedule()
        self.assertEqual((s["times"], s["timezone"], s["prompt"], s["enabled"]),
                         (["30 6 * * *", "@cycles 3"], "Europe/Oslo", "prompts/auditor.md", True))
        self.assertEqual(s["last_session"], "auditor3-cccc")
        self.assertEqual([self.session(n)["cycle"] for n, *_ in AUDITORS], [1, 1, 2])  # R417
        # The first 06:30 in Oslo (05:30 UTC in November) after the last run started.
        self.assertEqual(s["due_at"], "2026-11-19T05:30:00Z")
        for k in migrate.OLD_SETTINGS + tuple(migrate.RENAMED):
            self.assertNotIn(k, self.stored())
        self.assertEqual((self.stored()["SCHEDULE_AGENT"], self.stored()["SCHEDULE_TIMEOUT"]),
                         ("agent --model x", "1200"))  # renamed
        self.assertIn("LOOP_AGENT", self.stored())   # the other settings stay

    def test_audits_are_dropped(self):
        result = self.migrate()
        self.assertEqual(result["audits_dropped"], 4)  # the backup keeps them
        with msm.transaction(self.cfg.db) as m:
            self.assertIsNone(m.one("SELECT name FROM sqlite_master WHERE name = 'audits'"))
            self.assertEqual({s["name"]: s["role"] for s in m.list("session")},
                             {"auditor1-aaaa": "auditor", "auditor2-bbbb": "auditor",
                              "auditor3-cccc": "auditor", "operator-alice-aaaa": "operator"})

    def test_rows_kept_and_the_schema_is_version_5(self):  # R359
        self.migrate()
        self.assertEqual(self.version(), 5)
        with msm.transaction(self.cfg.db) as m:
            loop = m.loop_get()
            self.assertEqual((loop["reason"], loop["current_cycle"], loop["last_issue"],
                              loop["phase"], loop["stopped"]), ("upgrade", 3, 1, "plan", True))
            self.assertNotIn("last_audit", loop)
            self.assertEqual(m.get_row("issue", 1)["title"], "Tidy")
            for table in ("loop", "sessions", "issues", "schedules"):  # as msm creates them
                sql = m.one("SELECT sql FROM sqlite_master WHERE name = ?", table)["sql"]
                self.assertEqual(sql.replace(f'"{table}"', table, 1), migrate.table_sql(table), table)
            # Version 5's roles: a prompt schedule's run and the issue it raises.
            m.schedule_create({"name": "digest", "times": ["@hourly"], "prompt": "p.md"})
            m.loop_resume()
            s = m.session_create("digest")
            self.assertEqual((s["name"][:18], s["kind"], s["role"]), ("schedule-digest-1-", None, "digest"))
        with msm.transaction(self.cfg.db, caller=s["name"]) as m:
            self.assertEqual(m.create("issue", {"type": "backlog", "title": "t",
                                                "assignee_role": "auditor"})["assigner_role"], "digest")
        with msm.transaction(self.cfg.db) as m:  # numbered after the migrated ones
            m.session_close("auditor3-cccc")
            self.assertTrue(m.session_create("auditor")["name"].startswith("schedule-auditor-1-"))  # by name

    def test_old_defaults_when_the_settings_were_never_set(self):
        stored = {k: v for k, v in self.stored().items() if k not in migrate.OLD_SETTINGS}
        testenv.write_settings(self.root, **{})
        with open(self.cfg.store_path, "w") as f:
            json.dump(stored, f)
        self.migrate()
        s = self.schedule()
        self.assertEqual((s["times"], s["timezone"], s["enabled"]), (["0 7 * * *"], None, True))
        self.assertEqual(s["due_at"], "2026-11-18T07:00:00Z")  # missed: due, to run once

    def test_no_trigger_gives_a_disabled_schedule(self):
        with open(self.cfg.store_path) as f:
            data = json.load(f)
        data.update(AUDIT_TIME="", AUDIT_CYCLES_LIMIT="0")
        with open(self.cfg.store_path, "w") as f:
            json.dump(data, f)
        result = self.migrate()
        s = self.schedule()
        self.assertEqual((s["times"], s["enabled"]), (["0 7 * * *"], False))
        self.assertTrue(any("disabled" in n for n in result["notes"]))

    def test_without_auditor_sessions_due_at_its_next_time(self):
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("DELETE FROM sessions WHERE role = 'auditor'")
        result = self.migrate()
        self.assertEqual(result["audits_dropped"], 4)
        s = self.schedule()
        self.assertIsNone(s["last_session"])
        self.assertEqual(s["due_at"], cron.iso(cron.next_time(s["times"], s["timezone"], NOW)))

    def test_a_backup_first(self):
        self.migrate()
        [name] = self.backups()
        backup = sqlite3.connect(os.path.join(os.path.dirname(self.cfg.db), name))
        try:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(backup.execute("SELECT COUNT(*) FROM audits").fetchone()[0], 4)
        finally:
            backup.close()

    def test_idempotent(self):
        first = init.run(self.cfg, migrate=True)
        schedule, session = self.schedule(), self.session("auditor1-aaaa")
        again = init.run(self.cfg, migrate=True)
        self.assertEqual((first["database"], again["database"]), ("migrated", "existing"))
        self.assertEqual((self.schedule(), self.session("auditor1-aaaa")), (schedule, session))
        self.assertEqual(len(self.backups()), 1)

    def test_a_failure_before_the_commit_changes_nothing(self):
        with mock.patch.object(migrate.cron, "next_time", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                migrate.run(self.cfg, now=NOW)
        self.assertEqual(self.version(), 4)
        self.assertEqual(self.stored()["AUDIT_TIME"], "06:30")  # removed only after the commit
        self.migrate()
        self.assertEqual(self.schedule()["times"], ["30 6 * * *", "@cycles 3"])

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
        self.assertEqual(self.version(), 4)
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.stored()["AUDIT_TIME"], "06:30")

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
        version 4, so its session is still active, its agent gone."""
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
        with msm.transaction(self.cfg.db) as m:  # no run by chance on the real clock
            m.schedule_update("auditor", dict(testenv.QUIET_AUDITOR))
        dispatch.run_pass(self.reload(LOOP_AGENT="", START_GRACE="180",
                                      CURATOR_TIMEOUT="3600"))  # R159: expired as not running
        with msm.transaction(self.cfg.db) as m:
            self.assertEqual(m.get_row("session", name)["status"], "expired")
        with open(msm.action_log_path(self.cfg.db)) as f:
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
        """On version 4 nothing times sessions out: one a crash left without a handle
        would hold the migration for ever. The first pass after it expires it (R155)."""
        self.cfg = self.reload(CURATOR_TIMEOUT="3600")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("INSERT INTO sessions (name, role, cycle, status, handle, started_at, "
                       "working_directory) VALUES ('cycle3-curator-ffff', 'curator', 3, 'active', "
                       "'pending:999999999', '2026-11-05T00:00:00Z', '/x')")
        self.assertEqual(init.run(self.cfg, migrate=True)["database"], "migrated")

    def test_an_auditor_past_its_old_time_out_doesnt_hold_it(self):
        """Version 4's AUDITOR_TIMEOUT (1200 here, renamed only after the commit) is the
        Auditor's time-out, not SCHEDULE_TIMEOUT's default."""
        started = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("UPDATE sessions SET status = 'active', closed = 0, handle = "
                       "'pending:999999999', started_at = ? WHERE name = 'auditor3-cccc'", (started,))
        self.assertEqual(init.run(self.cfg, migrate=True)["database"], "migrated")

    def test_an_unset_zero_or_invalid_old_time_out_is_the_default(self):
        """AUDITOR_TIMEOUT unset, 0 or not a number: the role's time-out as 10km reads
        it now (SESSION_TIMEOUT, 3600 here), so a 30-minute-old Auditor still holds it."""
        started = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(self.cfg.db) as db:
            db.execute("UPDATE sessions SET status = 'active', closed = 0, handle = "
                       "'pending:999999999', started_at = ? WHERE name = 'auditor3-cccc'", (started,))
        for value in (None, "0", "soon"):
            with self.subTest(value=value):
                with open(self.cfg.store_path) as f:
                    data = json.load(f)
                data.pop("AUDITOR_TIMEOUT", None)
                if value is not None:
                    data["AUDITOR_TIMEOUT"] = value
                with open(self.cfg.store_path, "w") as f:
                    json.dump(data, f)
                with self.assertRaises(msm.MSMError) as e:
                    init.run(self.reload(SESSION_TIMEOUT="3600"), migrate=True)
                self.assertIn("auditor3-cccc", e.exception.message)

    def test_10km_init_migrates(self):
        env = dict(os.environ, LOOP_ROOT=self.root)
        env.pop("LOOP_SESSION", None)
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "init"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["database"], "migrated")
        p = subprocess.run([os.path.join(testenv.BIN, "msm"), "schedule", "get", "auditor"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout)["times"], ["30 6 * * *", "@cycles 3"])


if __name__ == "__main__":
    unittest.main()
