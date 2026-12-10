"""Schedules (R414-R418): their times, msm's `schedule` commands, the Dispatcher's runs
of prompts, `10km schedule run` and run-loop's SIGUSR1, and what the
Curator, the status report and the MCP read tools make of them.

Due times are tested on a fixed clock (Pass(now=...)); a test loop's auditor
schedule has no clock time (testenv.QUIET_AUDITOR), so no pass finds it due by
chance."""
import json
import os
import signal
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from io import StringIO
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import BIN  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_scripts import ScriptCase  # noqa: E402
from tenkm import control, cron, curate, dispatch, loopdata, msm, notify, sessions, status  # noqa: E402


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class TestCron(unittest.TestCase):
    def test_fields_lists_ranges_steps_and_macros(self):  # 
        after = utc(2026, 11, 14, 10, 7)  # a Saturday
        for times, want in ((["*/15 * * * *"], utc(2026, 11, 14, 10, 15)),
                            (["5,50 * * * *"], utc(2026, 11, 14, 10, 50)),
                            (["0 9-17/4 * * *"], utc(2026, 11, 14, 13, 0)),
                            (["@hourly"], utc(2026, 11, 14, 11, 0)),
                            (["@daily"], utc(2026, 11, 15, 0, 0)),
                            (["@weekly"], utc(2026, 11, 15, 0, 0)),      # Sunday
                            (["@monthly"], utc(2026, 12, 1, 0, 0)),
                            (["0 6 * * 1-5"], utc(2026, 11, 16, 6, 0)),   # Monday
                            (["0 6 * * 7"], utc(2026, 11, 15, 6, 0)),     # 7 is Sunday too
                            (["0 6 13 * 1"], utc(2026, 11, 16, 6, 0)),    # day OR weekday
                            (["@daily", "30 10 * * *"], utc(2026, 11, 14, 10, 30))):  # any fires
            with self.subTest(times=times):
                self.assertEqual(cron.next_time(cron.check_times(times), None, after), want)

    def test_strictly_after_and_in_the_timezone(self):  # 
        self.assertEqual(cron.next_time(["0 7 * * *"], None, utc(2026, 11, 14, 7, 0)),
                         utc(2026, 11, 15, 7, 0))
        # 07:00 in Madrid is 06:00 UTC in November, 05:00 in July.
        self.assertEqual(cron.next_time(["0 7 * * *"], "Europe/Madrid", utc(2026, 11, 14, 5, 0)),
                         utc(2026, 11, 14, 6, 0))
        self.assertEqual(cron.next_time(["0 7 * * *"], "Europe/Madrid", utc(2026, 7, 14, 5, 0)),
                         utc(2026, 7, 15, 5, 0))
        # A time the clocks skip runs just after the change; a repeated one runs once.
        self.assertEqual(cron.next_time(["30 2 * * *"], "Europe/Madrid", utc(2026, 3, 29, 0, 0)),
                         utc(2026, 3, 29, 1, 30))
        first = cron.next_time(["30 2 * * *"], "Europe/Madrid", utc(2026, 10, 25, 0, 0))
        self.assertEqual(first, utc(2026, 10, 25, 0, 30))
        self.assertEqual(cron.next_time(["30 2 * * *"], "Europe/Madrid", first),
                         utc(2026, 10, 26, 1, 30))

    def test_a_late_run_in_the_repeated_hour_doesnt_fire_again(self):  # 
        # 02:30 in Oslo on the fall-back day: 00:30 UTC; a run started at 01:10 UTC (the
        # repeated hour, in its second pass) is next due the day after.
        self.assertEqual(cron.next_time(["30 2 * * *"], "Europe/Oslo", utc(2026, 10, 25, 1, 10)),
                         utc(2026, 10, 26, 1, 30))

    def test_cycles_have_no_clock_time(self):  # R416
        self.assertIsNone(cron.next_time(["@cycles 3"], None, utc(2026, 1, 1)))
        self.assertEqual(cron.cycles(["@daily", "@cycles 5", "@cycles 2"]), 2)
        self.assertIsNone(cron.cycles(["@daily"]))
        self.assertIsNone(cron.next_time(["0 0 31 2 *"], None, utc(2026, 1, 1)))  # never comes

    def test_vixie_day_fields(self):  # 
        # A `*`-led day field switches OR to AND; its values still count.
        after = utc(2026, 11, 14)  # a Saturday
        for times, want in ((["0 6 */2 * 1"], utc(2026, 11, 23, 6, 0)),   # odd day and Monday
                            (["0 0 */2 * *"], utc(2026, 11, 15)),          # odd days only
                            (["0 0 * * */2"], utc(2026, 11, 15)),          # Sun, Tue, Thu, Sat
                            (["0 0 */10 * 1"], utc(2026, 12, 21)),         # 1, 11, 21, 31 and Monday
                            (["0 0 13 * 5"], utc(2026, 11, 20))):          # both restricted: OR
            with self.subTest(times=times):
                self.assertEqual(cron.next_time(times, None, after), want)
        self.assertEqual(cron.next_time(["0 0 */2 * *"], None, utc(2026, 11, 15)), utc(2026, 11, 17))
        self.assertEqual(cron.next_time(["0 0 * * */2"], None, utc(2026, 11, 15)), utc(2026, 11, 17))
        self.assertEqual(cron.next_time(["0 0 29 2 *"], None, utc(2097, 3, 1)),
                         utc(2104, 2, 29, 0, 0))  # 2100 is no leap year

    def test_bad_times_and_zones(self):  # 
        for times in ([], "@daily", [""], [3], ["* * * *"], ["60 * * * *"], ["* 24 * * *"],
                      ["* * 0 * *"], ["* * * 13 *"], ["* * * * 8"], ["5-1 * * * *"],
                      ["*/0 * * * *"], ["a * * * *"], ["@yearly"], ["@cycles"], ["@cycles 0"],
                      ["@cycles x"], ["@cycles 1 2"], ["0 0 30 2 *"], ["0 0 31 4 *"]):
            with self.subTest(times=times), self.assertRaises(ValueError):
                cron.check_times(times)
        for zone in ("", "Mars/Base", 5, "../etc/passwd"):
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                cron.check_timezone(zone)
        self.assertEqual(cron.check_timezone("Europe/Oslo"), "Europe/Oslo")
        self.assertIsNone(cron.check_timezone(None))


class TestMsmSchedules(LoopCase):
    def run_msm(self, *args, session=None):
        with msm.transaction(self.cfg.db, caller=session or "") as m:
            return msm.run(m, list(args))

    def fails(self, code, *args, session=None):
        with self.assertRaises(msm.MSMError) as e:
            self.run_msm(*args, session=session)
        self.assertEqual(e.exception.code, code, e.exception.message)
        return e.exception.message

    def test_create_get_list_update_remove(self):  # R414
        s = self.run_msm("schedule", "create", json.dumps(
            {"name": "health", "times": ["*/15 * * * *"], "prompt": "prompts/health.md",
             "timezone": "Europe/Oslo", "timeout": 120}))
        self.assertEqual((s["name"], s["times"], s["timezone"], s["prompt"], s["timeout"], s["enabled"]),
                         ("health", ["*/15 * * * *"], "Europe/Oslo", "prompts/health.md", 120, True))
        self.assertIsNotNone(s["due_at"])
        self.assertIsNone(s["last_session"])
        self.assertNotIn("created_by", s)
        self.assertEqual(self.run_msm("schedule", "get", "health"), s)
        self.assertEqual([r["name"] for r in self.run_msm("schedule", "list")], ["auditor", "health"])
        self.assertEqual([r["name"] for r in self.run_msm("schedule", "list", '{"enabled": true}')],
                         ["auditor", "health"])
        u = self.run_msm("schedule", "update", "health", '{"times": ["@cycles 2"], "timeout": null}')
        self.assertEqual((u["times"], u["due_at"], u["timeout"]), (["@cycles 2"], None, None))
        u = self.run_msm("schedule", "update", "health", '{"enabled": false}')
        self.assertFalse(u["enabled"])
        with self.m() as m:
            m.db.execute("UPDATE schedules SET times = '[\"@hourly\"]', "
                         "due_at = '2026-01-01T00:00:00Z' WHERE name = 'health'")
        u = self.run_msm("schedule", "update", "health", '{"enabled": true}')
        self.assertGreater(u["due_at"], cron.iso(datetime.now(timezone.utc)))  # waits again
        self.assertEqual(self.run_msm("schedule", "remove", "health"), {"removed": "health"})
        self.fails(msm.ENOENT, "schedule", "get", "health")

    def test_names(self):  # R414
        def create(name):
            return self.run_msm("schedule", "create", json.dumps(
                {"name": name, "times": ["@daily"], "prompt": "p.md"}))
        for name in ("a-b", "cycle", "a1", "operator-x"):  # session names are schedule-<name>-...
            create(name)
        for name in ("planner", "worker", "curator", "operator", "all",
                     "Upper", "1st", "-x", "a_b", "a b", "", 5):
            with self.subTest(name=name):
                with self.assertRaises(msm.MSMError) as e:
                    create(name)
                self.assertEqual(e.exception.code, msm.EINVAL)
        for name in ("auditor", "a-b"):
            with self.subTest(name=name):
                with self.assertRaises(msm.MSMError) as e:
                    create(name)
                self.assertEqual(e.exception.code, msm.EPERM)

    def test_fields_checked(self):  #  R414
        base = {"name": "x", "times": ["@daily"], "prompt": "p.md"}
        for bad in ({"times": ["61 * * * *"]}, {"timezone": "Nowhere/Here"}, {"prompt": " "},
                    {"prompt": 5}, {"run": "script x"}, {"timeout": 0}, {"timeout": "60"}, {"enabled": 1},
                    {"color": "red"}):
            with self.subTest(bad=bad):
                self.fails(msm.EINVAL, "schedule", "create", json.dumps(dict(base, **bad)))
        for missing in ("name", "times", "prompt"):
            with self.subTest(missing=missing):
                self.fails(msm.EINVAL, "schedule", "create",
                           json.dumps({k: v for k, v in base.items() if k != missing}))
        for state in ("due_at", "last_session", "created_at"):
            with self.subTest(state=state):
                self.fails(msm.EPERM, "schedule", "create", json.dumps(dict(base, **{state: None})))
                self.fails(msm.EPERM, "schedule", "update", "auditor", json.dumps({state: None}))
        self.fails(msm.EPERM, "schedule", "update", "auditor", '{"name": "other"}')  # no renaming
        self.fails(msm.EINVAL, "schedule", "update", "auditor", '{"times": null}')

    def test_due_at_from_times_on_create_and_on_change(self):  # 
        before = datetime.now(timezone.utc).replace(microsecond=0)
        s = self.run_msm("schedule", "create", json.dumps(
            {"name": "x", "times": ["@hourly"], "prompt": "p.md"}))
        due = cron.parse_iso(s["due_at"])
        self.assertTrue(before < due <= before + timedelta(hours=1), s["due_at"])
        self.assertEqual((due.minute, due.second), (0, 0))
        s = self.run_msm("schedule", "update", "x", '{"prompt": "q.md"}')
        self.assertEqual(cron.parse_iso(s["due_at"]), due)  # unchanged: not a change of times
        s = self.run_msm("schedule", "update", "x", '{"times": ["0 7 * * *"], "timezone": "Asia/Tokyo"}')
        self.assertEqual(cron.parse_iso(s["due_at"]).astimezone(timezone(timedelta(hours=9))).hour, 7)
        self.run_msm("schedule", "update", "x", '{"timeout": 60}')
        s = self.run_msm("schedule", "update", "x", '{"timezone": null, "timeout": null}')  # R58
        self.assertEqual((s["timezone"], s["timeout"]), (None, None))
        self.assertEqual(cron.parse_iso(s["due_at"]).hour, 7)  # 07:00 UTC now

    def test_due_and_the_auditor_stays(self):  # R414
        s = self.run_msm("schedule", "due", "auditor")
        self.assertLessEqual(cron.parse_iso(s["due_at"]), datetime.now(timezone.utc))
        self.fails(msm.EPERM, "schedule", "remove", "auditor")
        self.run_msm("schedule", "update", "auditor", '{"enabled": false}')
        self.fails(msm.EPERM, "schedule", "due", "auditor")
        self.fails(msm.ENOENT, "schedule", "due", "nope")

    def test_agents_use_them_as_the_operator_does(self):  # R414 R417
        with self.m() as m:
            m.loop_start()
        planner = sessions.create(self.cfg, "planner")["name"]
        s = self.run_msm("schedule", "create", json.dumps(
            {"name": "digest", "times": ["@daily"], "prompt": "prompts/digest.md"}),
            session=planner)
        self.assertEqual(s["name"], "digest")
        self.run_msm("schedule", "due", "digest", session=planner)
        with self.m() as m:
            run = m.session_create("digest", None, self.cfg.root)
        self.assertRegex(run["name"], rf"^schedule-digest-1-{testenv.SUFFIX}$")  # R122 R124
        self.assertEqual((run["role"], run["kind"]), ("digest", None))
        self.assertEqual(self.run_msm("schedule", "get", "digest")["last_session"], run["name"])
        with msm.transaction(self.cfg.db, caller=run["name"]) as m:
            issue = m.create("issue", {"type": "backlog", "title": "t", "assignee_role": "planner"})
        self.assertEqual(issue["assigner_role"], "digest")  # its role, the schedule's name
        with self.m() as m:
            m.session_status(planner, "expired")
        self.fails(msm.EPERM, "schedule", "update", "digest", '{"enabled": false}', session=planner)

    def test_issues_are_assigned_to_fixed_roles_and_prompt_schedules(self):  # R417
        self.run_msm("schedule", "create", json.dumps(
            {"name": "digest", "times": ["@daily"], "prompt": "p.md"}))
        for role in ("planner", "curator", "operator", "auditor", "digest", None):
            with self.subTest(role=role), self.m() as m:
                m.create("issue", {"type": "backlog", "title": "t", "assignee_role": role})
        for role in ("worker", "nobody", 5):
            with self.subTest(role=role), self.assertRaises(msm.MSMError) as e:
                with self.m() as m:
                    m.create("issue", {"type": "backlog", "title": "t", "assignee_role": role})
            self.assertEqual(e.exception.code, msm.EINVAL)
        with self.m() as m:
            issue = m.create("issue", {"type": "escalation", "title": "x", "assignee_role": "digest"})
        self.fails(msm.EPERM, "schedule", "remove", "digest")
        self.run_msm("schedule", "update", "digest", '{"enabled": false}')  # disabling is fine
        self.fails(msm.EINVAL, "issue", "update", str(issue["id"]), '{"assignee_role": "nobody"}')
        with self.m() as m:
            for i in m.list("issue", '{"assignee_role": "digest"}'):
                m.update("issue", i["id"], {"status": "resolved", "resolution": "ok"})
        self.run_msm("schedule", "remove", "digest")

    def test_session_create_for_a_schedule(self):  # R93 R417
        self.run_msm("schedule", "create", json.dumps(
            {"name": "digest", "times": ["@daily"], "prompt": "p.md"}))
        with self.m() as m:
            for args, code in ((("digest",), msm.EPERM), (("auditor",), msm.EPERM),  # stopped
                               (("nope",), msm.EINVAL), (("digest", "x"), msm.EINVAL)):
                with self.subTest(args=args):
                    with self.assertRaises(msm.MSMError) as e:
                        m.session_create(*args)
                    self.assertEqual(e.exception.code, code)
            m.loop_start()
            s = m.session_create("digest", None, self.cfg.root)
            self.assertEqual((s["kind"], s["role"], msm.schedule_of(s["name"])),
                             (None, "digest", "digest"))
            self.assertRegex(s["name"], rf"^schedule-digest-1-{testenv.SUFFIX}$")
            with self.assertRaises(msm.MSMError) as e:  # one open run
                m.session_create("digest", None, self.cfg.root)
            self.assertEqual(e.exception.code, msm.EPERM)


class PassCase(LoopCase):
    NOW = utc(2026, 11, 14, 12, 0)

    def schedule(self, name, times, prompt="p.md", file=True, **fields):
        """A schedule due 5 minutes ago; its prompt file in central/loop unless file is
        False."""
        if file:
            path = os.path.join(self.cfg.central, "loop", prompt)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if not os.path.exists(path):
                with open(path, "w") as f:
                    f.write(f"# {name}\n")
        with self.m() as m:
            m.schedule_create(dict(name=name, times=times, prompt=prompt, **fields))
            m.schedule_set_due(name, self.NOW - timedelta(minutes=5))

    def due_at(self, name, at):
        with self.m() as m:
            m.schedule_set_due(name, at)

    def get(self, name):
        with self.m() as m:
            return msm.to_dict(m.get_row("schedule", name))

    def order(self, p, refuse=()):
        """The launches a pass tries, launching nothing: a schedule's run counts as
        started unless its name is in `refuse`; the roles' launches fail."""
        order = []

        def launch(role, schedule=None):
            order.append(schedule["name"] if schedule else role)
            return schedule is not None and schedule["name"] not in refuse
        with mock.patch.object(p, "launch", side_effect=launch):
            p.run()
        return order


class TestDispatchOrder(PassCase):
    def test_a_due_run_goes_first_and_one_per_pass(self):  # R325 R417
        self.start_loop()
        p = dispatch.Pass(self.reload(MAX_CONCURRENT_AGENTS="1"), now=self.NOW)
        self.assertEqual(self.order(p), ["curator", "planner"])
        self.due_at("auditor", self.NOW - timedelta(minutes=1))
        self.schedule("health", ["@hourly"])  # due 5 minutes ago: longer overdue
        self.assertEqual(self.order(p), ["health", "curator", "planner"])
        self.due_at("health", self.NOW + timedelta(minutes=1))
        self.assertEqual(self.order(p), ["auditor", "curator", "planner"])

    def test_one_that_cant_start_doesnt_hold_up_the_others(self):  # R417
        self.start_loop()
        self.schedule("digest", ["@daily"], prompt="p.md")
        self.schedule("health", ["@hourly"])
        self.due_at("digest", self.NOW - timedelta(hours=1))  # longer overdue, but held
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.assertEqual(self.order(p, refuse={"digest"}), ["digest", "health", "curator", "planner"])

    def test_a_run_that_expired_doesnt_demote_its_schedule(self):  # R325 R401
        """Only the launch backoff holds a failing schedule: an expired last run keeps
        its place before the Curator, so it is never starved."""
        self.start_loop()
        with self.m() as m:
            m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed) "
                         "VALUES ('auditor1-x', 'auditor', 'expired', "
                         "'2026-11-14T10:00:00Z', '2026-11-14T11:00:00Z', 1)")
            m.db.execute("UPDATE schedules SET last_session = 'auditor1-x' WHERE name = 'auditor'")
        self.due_at("auditor", self.NOW - timedelta(hours=1))
        p = dispatch.Pass(self.reload(MAX_CONCURRENT_AGENTS="1"), now=self.NOW)
        self.assertEqual(self.order(p), ["auditor", "curator", "planner"])

    def test_discarding_a_failed_run_restores_the_last_one(self):  # R417
        self.start_loop()
        with self.m() as m:
            first = m.session_create("auditor", None, self.cfg.root)["name"]
            m.session_close(first)
            second = m.session_create("auditor", None, self.cfg.root)["name"]
        self.assertEqual(self.get("auditor")["last_session"], second)
        with self.m() as m:
            m.session_discard(second)  # its setup failed (R131)
        self.assertEqual(self.get("auditor")["last_session"], first)

    def test_discarding_the_first_run_leaves_none(self):  # R417
        self.start_loop()
        with self.m() as m:
            only = m.session_create("auditor", None, self.cfg.root)["name"]
            m.session_discard(only)
        self.assertIsNone(self.get("auditor")["last_session"])

    def test_discarding_restores_an_auditor_session_from_before_schedules(self):  # R417
        self.start_loop()
        with self.m() as m:  # as version 4 named them, and the migration kept them
            m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed) "
                         "VALUES ('auditor7-abcd1234', 'auditor', 'done', '2026-11-01T07:00:00Z', "
                         "'2026-11-01T08:00:00Z', 1)")
            m.db.execute("UPDATE schedules SET last_session = 'auditor7-abcd1234'")
            new = m.session_create("auditor", None, self.cfg.root)["name"]
            self.assertTrue(new.startswith("schedule-auditor-1-"))
            m.session_discard(new)
        self.assertEqual(self.get("auditor")["last_session"], "auditor7-abcd1234")

    def test_not_due_disabled_open_or_while_stopped(self):  # R417 R418
        self.schedule("health", ["@hourly"])
        self.schedule("digest", ["@daily"])
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.assertEqual(self.order(p), [])  # stopped: nothing
        with self.m() as m:
            m.schedule_update("health", {"enabled": False})
        self.start_loop()
        self.assertEqual(self.order(p), ["digest", "curator", "planner"])
        with self.m() as m:
            m.session_create("digest", None, self.cfg.root)
        self.assertEqual(self.order(p), ["curator", "planner"])  # its run is open
        self.due_at("digest", self.NOW + timedelta(seconds=1))
        with self.m() as m:
            m.schedule_update("health", {"enabled": True})
        self.due_at("health", self.NOW + timedelta(seconds=1))
        self.assertEqual(self.order(p), ["curator", "planner"])

    def current(self, cycle):
        with self.m() as m:
            m.db.execute("UPDATE loop SET current_cycle = ?", (cycle,))

    def test_cycles(self):  # R416
        self.start_loop()
        with self.m() as m:
            m.schedule_update("auditor", {"times": ["@cycles 2"]})
            m.db.execute("UPDATE schedules SET created_at = '2026-11-01T00:00:00Z'")
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.close_cycle("2026-10-01T00:00:00Z")  # cycle 1: the loop's when it was created
        self.current(2)
        self.assertEqual(self.order(p), ["curator", "planner"])
        self.current(3)
        self.assertEqual(self.order(p), ["auditor", "curator", "planner"])  # 1 + 2
        self.assertEqual(self.get("auditor")["due_at"], cron.iso(self.NOW))
        with self.m() as m:  # its last run: in cycle 3, by its session
            m.db.execute("INSERT INTO sessions (name, role, cycle, status, started_at, closed) "
                         "VALUES ('auditor1-x', 'auditor', 3, 'done', '2026-11-10T00:00:00Z', 1)")
            m.db.execute("UPDATE schedules SET due_at = NULL, last_session = 'auditor1-x'")
        self.current(4)
        self.assertEqual(self.order(p), ["curator", "planner"])
        self.current(5)
        self.assertEqual(self.order(p), ["auditor", "curator", "planner"])

    def test_a_prompt_run_and_its_state(self):  # R416 R418
        self.start_loop()
        self.close_cycle()
        os.makedirs(os.path.join(self.cfg.central, "loop", "prompts"), exist_ok=True)
        with open(os.path.join(self.cfg.central, "loop", "prompts", "digest.md"), "w") as f:
            f.write("# Digest\n\nWrite the digest.\n")
        self.schedule("digest", ["0 7 * * *"], prompt="prompts/digest.md")
        p = dispatch.Pass(self.reload(LOOP_AGENT="sleep 30"), now=self.NOW)
        self.assertTrue(p.run_schedule(self.get("digest")))
        [run] = self.sessions("digest")  # R417: its role is the schedule's name
        self.assertEqual(run["role"], "digest")
        self.assertTrue(run["handle"].startswith("process:"))
        self.assertTrue(os.path.isdir(os.path.join(run["working_directory"], "loop")))  # worktrees
        with open(os.path.join(run["working_directory"], "prompt.txt")) as f:
            prompt = f.read()
        self.assertIn("Role: digest\n", prompt)  # how it knows its issues (prompts/common.md)
        self.assertIn("Write the digest.", prompt)
        self.assertNotIn("report", prompt.split("# Working in a 10km loop")[0])  # no report hint
        self.assertEqual(run["cycle"], 0)  # R417: the loop's current cycle
        s = self.get("digest")
        self.assertEqual((s["last_session"], s["due_at"]),
                         (run["name"], "2026-11-15T07:00:00Z"))  # no backfill
        curator = sessions.create(self.cfg, "curator")["name"]
        with mock.patch.dict(os.environ, LOOP_SESSION=curator):
            self.assertNotIn(run["name"], [s["name"] for s in curate.select(self.cfg)])  # active
            with self.m() as m:
                m.session_status(run["name"], "done")
            self.assertIn(run["name"], [s["name"] for s in curate.select(self.cfg)])  # R212

    def test_a_prompt_waits_for_its_file_without_failing(self):  # R418
        self.start_loop()
        self.schedule("digest", ["@daily"], prompt="prompts/digest.md", file=False)
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.assertEqual(self.order(p), ["curator", "planner"])
        self.assertEqual(p.notices, [])
        self.assertEqual(dispatch.launch_failures(self.cfg, "digest"), [])  # no failed launch
        self.assertEqual(self.sessions("digest"), [])
        self.schedule("digest-b", ["@daily"], prompt="prompts/digest.md")  # writes the file
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.assertEqual(self.order(p), ["digest", "curator", "planner"])  # still due: runs now
        self.assertEqual(p.notices, [])

    def test_launch_backoff_is_per_schedule(self):  # R401 R417
        self.start_loop()
        self.schedule("broken", ["@daily"], prompt="p.md")
        self.schedule("fine", ["@daily"], prompt="p.md")

        def strikes(n, first):
            with self.m() as m:
                for i in range(first, first + n):  # strikes of broken's runs, the newest a minute ago
                    at = self.NOW - timedelta(seconds=70 + 10 * (first + n - 1 - i))
                    m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed) "
                                 "VALUES (?, 'broken', 'expired', ?, ?, 1)",
                                 (f"schedule-broken-{i + 1}-abcdefgh", cron.iso(at),
                                  cron.iso(at + timedelta(seconds=10))))

        strikes(3, 0)
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=self.NOW)
            self.assertTrue(p.held("broken"))  # per role: a schedule's name
            self.assertFalse(p.held("fine"))
            self.assertEqual(p.notices, [])
            strikes(5, 3)  # eight in a row: the limit
            p = dispatch.Pass(self.cfg, now=self.NOW)
            p.held("broken")
        self.assertEqual([(n[0], n[2]) for n in p.notices],
                         [("broken: 8 strikes in a row", "critical")])
        self.assertIn("disabled the schedule", p.notices[0][1])
        self.assertFalse(self.get("broken")["enabled"])
        self.assertTrue(self.get("fine")["enabled"])
        with self.m() as m:
            self.assertFalse(m.loop_get()["stopped"])  # the loop runs on

    def test_a_failing_notice_doesnt_disable_a_schedule_again(self):  # R401 R300
        """At the limit the schedule is disabled once for its newest strike, though the
        notice fails; enabled again, it stays so until a new strike."""
        self.start_loop()
        self.schedule("broken", ["@daily"], prompt="p.md")
        cfg = self.reload(NOTIFY_CMD="exit 1")

        def strike(i):
            at = self.NOW - timedelta(seconds=600 - 10 * i)
            with self.m() as m:
                m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed) "
                             "VALUES (?, 'broken', 'expired', ?, ?, 1)",
                             (f"schedule-broken-{i + 1}-abcdefgh", cron.iso(at),
                              cron.iso(at + timedelta(seconds=5))))

        def run():
            p = dispatch.Pass(cfg, now=self.NOW)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                p.held("broken")
                p.flush()  # fails: NOTIFY_CMD exits 1
            return [n[0] for n in p.notices]

        for i in range(8):
            strike(i)
        self.assertEqual(run(), ["broken: 8 strikes in a row"])
        self.assertFalse(self.get("broken")["enabled"])
        with self.m() as m:
            m.schedule_update("broken", {"enabled": True})  # the operator's
        self.assertEqual(run(), ["broken: 8 strikes in a row"])  # sent again, until delivered
        self.assertTrue(self.get("broken")["enabled"])  # no new strike: left enabled
        strike(8)
        self.assertEqual(run(), ["broken: 9 strikes in a row"])
        self.assertFalse(self.get("broken")["enabled"])  # a new strike: disabled again

    def test_a_schedule_whose_runs_hang_doesnt_starve_the_others(self):  # R401 R417
        """An @hourly schedule whose runs hang until their time-out, at one agent: after
        three such runs its launches are held, so the Planner gets the place."""
        launched = []

        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            @staticmethod
            def launch(cfg, session, role, env, log_path):
                launched.append(session["name"])
                return f"fake:{session['name']}"

            alive = staticmethod(lambda cfg, handle: True)
            stop = staticmethod(lambda cfg, handle: True)

        with self.m() as m:
            m.loop_start()  # phase plan, no other work
        self.schedule("digest", ["@hourly"])
        with self.m() as m:
            for i in range(3):  # each ran an hour, until SCHEDULE_TIMEOUT
                at = self.NOW - timedelta(hours=3 - i)
                m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at, closed) "
                             "VALUES (?, 'digest', 'expired', ?, ?, 1)",
                             (f"schedule-digest-{i + 1}-abcdefgh", cron.iso(at),
                              cron.iso(at + timedelta(minutes=59, seconds=59))))
        cfg = self.reload(MAX_CONCURRENT_AGENTS="1", SCHEDULE_TIMEOUT="3599")
        with mock.patch("tenkm.launchers.get", return_value=Launcher), redirect_stdout(StringIO()):
            dispatch.Pass(cfg, now=self.NOW).run()
        self.assertEqual([n.split("-")[1] for n in launched], ["planner"])  # cycle1-planner-…
        self.assertEqual(self.sessions("digest"), [])  # held: its next run waits

    def test_a_roles_notices_are_its_own(self):  # R401
        """Forgetting `ab`'s launch notices keeps `ab-c`'s: keys end in `:`, which names
        can't hold."""
        for name in ("ab", "ab-c"):
            self.schedule(name, ["@hourly"], prompt="p.md")
        sent = {"launch-held-ab-c:schedule-ab-c-1-x": "t"}
        notify._save(self.cfg, dict(sent))
        p = dispatch.Pass(self.cfg, now=self.NOW)
        self.assertFalse(p.held("ab"))  # no streak: forgets ab's
        self.assertEqual(notify._load(self.cfg), sent)

    def test_schedule_settings(self):  # R417 R418
        cfg = self.reload(SCHEDULE_AGENT="agent-s", SCHEDULE_TIMEOUT="77", LOOP_AGENT="agent-l",
                          CURATOR_TIMEOUT="99")
        for role in ("auditor", "digest"):
            self.assertEqual(cfg.timeout(role), 77)
        self.assertEqual((cfg.timeout("curator"), cfg.agent_command("auditor"),
                          cfg.agent_command("digest"), cfg.agent_command("worker")),
                         (99, "agent-s", "agent-s", "agent-l"))

    def test_the_schedules_time_out(self):  # R417
        self.start_loop()
        self.schedule("digest", ["@daily"], prompt="p.md", timeout=60)
        with self.m() as m:
            run = m.session_create("digest", None, self.cfg.root)
            auditor = m.session_create("auditor", None, self.cfg.root)
        started = cron.parse_iso(run["started_at"])
        p = dispatch.Pass(self.reload(SESSION_TIMEOUT="3600"), now=started + timedelta(seconds=90))
        p.expire_sessions()
        with self.m() as m:
            self.assertEqual(m.get_row("session", run["name"])["status"], "expired")
            self.assertEqual(m.get_row("session", auditor["name"])["status"], "active")


class TestScheduleRun(ScriptCase):
    def test_10km_schedule_run_makes_it_due_and_wakes_run_loop(self):  # R414
        with mock.patch.dict(os.environ, self.loop.env, clear=True):
            cfg = control.config.load(self.loop.root)
        kills = []
        with mock.patch.object(control.runloop, "running", return_value=4242), \
                redirect_stdout(StringIO()) as out:
            with mock.patch.dict(os.environ, self.loop.env, clear=True):
                self.assertEqual(control.schedule_run(cfg, "auditor",
                                                      kill=lambda *a: kills.append(a)), 0)
        self.assertEqual(kills, [(4242, signal.SIGUSR1)])
        self.assertIn("run-loop (pid 4242)", out.getvalue())
        s = self.loop.msm("schedule", "get", "auditor")
        self.assertLessEqual(cron.parse_iso(s["due_at"]), datetime.now(timezone.utc))
        for pid in (None, 0, 1):  # none, or none to signal: never pid 0 or 1
            with self.subTest(pid=pid), mock.patch.object(control.runloop, "running", return_value=pid), \
                    mock.patch.dict(os.environ, self.loop.env, clear=True), \
                    redirect_stdout(StringIO()) as out:
                kills.clear()
                self.assertEqual(control.schedule_run(cfg, "auditor",
                                                      kill=lambda *a: kills.append(a)), 0)
                self.assertEqual(kills, [])
                self.assertIn("next Dispatcher pass", out.getvalue())

    def test_unknown_or_disabled(self):  # R414
        p = self.loop.run("10km", "schedule", "run", "nope")
        self.assertExit(p, msm.ENOENT)
        self.loop.msm("schedule", "update", "auditor", '{"enabled": false}')
        p = self.loop.run("10km", "schedule", "run", "auditor")
        self.assertExit(p, msm.EPERM)
        self.assertIn("disabled", p.stderr)
        self.assertExit(self.loop.run("10km", "schedule", "due", "auditor"), 1)  # only `run`

    def test_sigusr1_ends_run_loops_wait(self):  # R414
        """The test's own run-loop, with an hour between passes: SIGUSR1 brings the
        next pass at once."""
        log = os.path.join(self.tmp, "passes.log")
        fake = os.path.join(self.loop.central, "loop", "bin", "dispatch")
        with open(fake, "w") as f:
            f.write(f"#!{sys.executable}\nwith open({log!r}, 'a') as f:\n    f.write('pass\\n')\n")
        os.chmod(fake, 0o755)
        self.loop.set(DISPATCH_INTERVAL="3600")

        def passes():
            try:
                with open(log) as f:
                    return f.read().count("pass")
            except OSError:
                return 0
        p = subprocess.Popen([os.path.join(BIN, "run-loop")], start_new_session=True,
                             env=self.loop.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(testenv.wait_for(lambda: passes() == 1, interval=0.05))
            self.assertTrue(testenv.wait_for(
                lambda: control.runloop.running(control.config.load(self.loop.root)) == p.pid,
                interval=0.05))
            self.assertGreater(p.pid, 1)
            os.kill(p.pid, signal.SIGUSR1)  # the run-loop this test started
            self.assertTrue(testenv.wait_for(lambda: passes() == 2, interval=0.05))
            self.assertIsNone(p.poll())  # still running: it only woke
        finally:
            p.kill()
            p.wait()


class TestDoctor(PassCase):
    def test_doctor_warns_about_runs_that_cant_start(self):
        """`10km doctor`: an enabled schedule's prompt file is missing, or a disabled
        one has open issues assigned to it: a warning."""
        from tenkm import doctor
        self.schedule("present", ["@daily"], prompt="prompts/present.md")
        self.schedule("absent", ["@daily"], prompt="prompts/absent.md", file=False)
        self.schedule("off", ["@daily"], prompt="prompts/off.md", file=False)
        self.schedule("idle", ["@daily"], prompt="prompts/idle.md")
        with self.m() as m:
            m.create("issue", {"type": "backlog", "title": "t", "assignee_role": "idle"})
            m.schedule_update("off", {"enabled": False})
            m.schedule_update("idle", {"enabled": False})
        got = {name: ok for ok, name, _ in doctor.check_schedules(self.cfg)}
        self.assertEqual(got, {"schedule auditor": True, "schedule present": True,
                               "schedule absent": doctor.WARN,
                               "schedule idle": doctor.WARN})  # disabled, issues waiting
        self.assertIn("schedule absent", {name for _, name, _ in doctor.checks(self.cfg)})


class TestReports(PassCase):
    def test_status_shows_a_runs_own_time_out_and_waiting_issues(self):  # R361 R414
        self.start_loop()
        self.schedule("digest", ["@daily"], prompt="p.md", timeout=600)
        with self.m() as m:
            run = m.session_create("digest", None, self.cfg.root)
            m.create("issue", {"type": "backlog", "title": "t", "assignee_role": "digest"})
            m.schedule_update("digest", {"enabled": False})
        data = status.collect(self.cfg)
        [active] = [a for a in data["sessions"]["active"] if a["name"] == run["name"]]
        self.assertEqual(active["timeout_secs"], 600)  # the schedule's, as expiry applies it
        [row] = [r for r in data["schedules"] if r["name"] == "digest"]
        self.assertEqual((row["enabled"], row["open_issues"]), (False, 1))
        self.assertRegex(status.text(data), r"digest: disabled, last .*\(active\); 1 open issue\(s\) "
                                            r"assigned, waiting")

    def test_status_and_the_read_tools(self):  # R414 M115 M50
        self.start_loop()
        self.schedule("health", ["@hourly"])
        with self.m() as m:
            run = m.session_create("health", None, self.cfg.root)
            m.session_status(run["name"], "done")
            m.schedule_started("health", self.NOW)
            m.db.execute("UPDATE sessions SET started_at = ? WHERE name = ?",
                         (cron.iso(self.NOW), run["name"]))
        data = status.collect(self.cfg, now=cron.iso(self.NOW))
        self.assertEqual([(r["name"], r["last_status"]) for r in data["schedules"]],
                         [("auditor", None), ("health", "done")])
        text = status.text(data, timezone.utc)
        self.assertIn("Schedules: 2\n  auditor: due after cycles\n  health: due 13:00, last 12:00", text)
        d = loopdata.LoopData(self.cfg.root)
        tools = {t["name"]: t["handler"] for t in loopdata.read_tools(d)}
        rows = tools["schedules.list"]({})["rows"]
        self.assertEqual([(r["name"], r["last_status"], r["times"]) for r in rows],
                         [("auditor", None, ["@cycles 1000000"]), ("health", "done", ["@hourly"])])
        self.assertEqual(tools["schedules.get"]({"name": "health"})["last_session"], run["name"])
        got = tools["sessions.get"]({"name": run["name"]})["session"]
        self.assertNotIn("report", got)
        found = tools["sessions.search"]({"role": "health"})
        self.assertEqual([r["name"] for r in found["rows"]], [run["name"]])
        live = tools["loop.live"]({})
        self.assertEqual([(r["name"], r["enabled"]) for r in live["schedules"]],
                         [("auditor", True), ("health", True)])


if __name__ == "__main__":
    unittest.main()
