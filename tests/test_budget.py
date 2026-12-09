"""`10km config` (R370-R373) and the budget (R374-R379): the operator's settings in
.10km/config.json, their precedence (R14), and the Dispatcher's budget check, its
escalations and notification, the resume flow and the status line."""
import glob
import io
import json
import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_loop import LoopCase  # noqa: E402
from test_scripts import ScriptCase  # noqa: E402
from tenkm import budget, config, configcmd, dispatch, doctor, status  # noqa: E402


def write_usage(path, *records):
    """Append usage records (dicts) to a usage log, as tenkm.usage does."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        for i, rec in enumerate(records):
            f.write(json.dumps(dict({"session": f"s{i}-{len(rec)}", "role": "worker"}, **rec))
                    + "\n")


class ConfigCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.store = os.path.join(self.loop.root, ".10km", "config.json")

    def config(self, *args, env=None):
        """`10km config`, with env as is in its environment (not as settings)."""
        return self.loop.run("10km", "config", *args, environ=env)

    def get(self, key, env=None):
        p = self.config("get", key, env=env)
        self.assertExit(p, 0)
        return p.stdout.strip()

    def stored(self):
        with open(self.store) as f:
            return json.load(f)


@testenv.slow
class TestConfigCommand(ConfigCase):
    def setUp(self):
        super().setUp()
        os.remove(self.store)  # ScriptLoop's settings: these tests start without any
    def test_set_get_unset_with_either_key_form(self):  # R370 R371
        self.assertEqual(self.get("no.such.setting"), "NO_SUCH_SETTING is not set")
        empty = r"^BUDGET_TOTAL=  \(defaults\.env: .*defaults\.env\)$"  # the default
        self.assertRegex(self.get("budget.total"), empty)
        p = self.config("set", "budget.total", "120")
        self.assertExit(p, 0)
        self.assertEqual(self.stored(), {"BUDGET_TOTAL": "120"})
        line = f"BUDGET_TOTAL=120  (config.json: {self.store})"
        self.assertEqual(self.get("BUDGET_TOTAL"), line)
        self.assertEqual(self.get("budget.total"), line)
        self.assertExit(self.config("set", "WORKER_TIMEOUT", "600"), 0)
        self.assertEqual(self.get("worker.timeout"), f"WORKER_TIMEOUT=600  (config.json: {self.store})")
        p = self.config("unset", "budget.total")
        self.assertExit(p, 0)
        self.assertIn("removed", p.stdout)
        self.assertRegex(p.stdout, r"(?m)^now BUDGET_TOTAL=  \(defaults\.env: ")  # its default
        self.assertEqual(self.stored(), {"WORKER_TIMEOUT": "600"})  # the others are kept
        self.assertRegex(self.get("budget.total"), empty)
        p = self.config("unset", "budget.total")  # again: nothing to do
        self.assertExit(p, 0)
        self.assertIn("is not in", p.stdout)

    def test_get_names_its_source_and_never_the_environment(self):  # R370 R14
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write('GATE_WAIT=100\n')
        loop_env = os.path.join(self.loop.repo("loop"), "loop.env")
        self.assertRegex(self.get("dispatch.interval"),
                         r"^DISPATCH_INTERVAL=60  \(defaults\.env: .*defaults\.env\)$")
        self.assertEqual(self.get("gate.wait"), f"GATE_WAIT is the loop's own setting, in "
                         f"{loop_env}: 10km doesn't read it; agents get it in their "
                         "environment at launch")
        self.assertEqual(self.get("msm.db"), "MSM_DB is not a setting: it says where the "
                         "loop's state is, from the environment only")
        self.assertExit(self.config("set", "dispatch.interval", "30"), 0)  # over the default
        line = f"DISPATCH_INTERVAL=30  (config.json: {self.store})"
        self.assertEqual(self.get("dispatch.interval"), line)
        self.assertEqual(self.get("dispatch.interval", env={"DISPATCH_INTERVAL": "5"}), line)
        self.assertEqual(self.get("gate.wait", env={"GATE_WAIT": "5"}),
                         self.get("gate.wait"))  # the environment sets no setting
        p = self.config("set", "dispatch.interval", "40", env={"DISPATCH_INTERVAL": "5"})
        self.assertExit(p, 0)
        self.assertEqual(p.stderr, "")

    def test_list_shows_every_setting(self):  # R370
        self.assertExit(self.config("set", "budget.total", "7.5"), 0)
        p = self.config("list")
        self.assertExit(p, 0)
        names = [line.split("=")[0].split(" ")[0] for line in p.stdout.splitlines()]
        self.assertEqual(sorted(names), sorted(config.read_defaults()))
        for name in ("BUDGET_TOTAL", "MAX_TASKS_PER_CYCLE", "PLANNER_TIMEOUT",
                     "NOTIFY_CMD", "DISPATCH_INTERVAL", "LOOP_AGENT", "AGENT_PATH"):
            self.assertIn(name, names)
        for name in ("WORKER_GATES", "GATE_WAIT", "MSM_DB", "USAGE_LOG"):
            self.assertNotIn(name, names)  # loop.env's and the environment's: not settings
        self.assertIn(f"BUDGET_TOTAL=7.5  (config.json: {self.store})", p.stdout.splitlines())

    def test_unknown_and_refused_keys_and_values(self):  # R372
        for args, message in [
                (("nosuch.key", "1"), "unknown setting NOSUCH_KEY"),
                (("WORKER_GATES", "x"), "WORKER_GATES is the loop's own setting: change "
                                        "it in"),
                (("gate.wait", "1"), "GATE_WAIT is the loop's own setting"),
                (("msm.db", "x"), "MSM_DB says where the loop's state is"),
                (("PATH", "/x"), "unknown setting PATH"),
                (("Budget.Total", "1"), "is not a setting name"),
                (("budget.total", "abc"), "is not a number above 0"),
                (("budget.total", "0"), "is not a number above 0"),
                (("budget.total", "-5"), "is not a number above 0"),
                (("budget.total", "inf"), "is not a number above 0")]:
            p = self.config("set", *args)
            self.assertExit(p, 1)
            self.assertIn(message, p.stderr)
        self.assertFalse(os.path.exists(self.store))
        self.assertExit(self.config("frobnicate"), 1)
        self.assertExit(self.config("set", "budget.total"), 1)
        self.assertExit(self.config("set", "budget.total", ""), 0)  # empty: no budget
        self.assertExit(self.config("set", "LOOP_AGENT", "my-agent"), 0)  # the operator's
        self.assertExit(self.config("set", "agent.path", "/usr/bin:/bin"), 0)

    def test_only_the_operator_changes_settings(self):  # R372
        self.loop.start()
        auditor = self.loop.session("auditor")["name"]
        for args in (("set", "budget.total", "1000"), ("unset", "budget.total")):
            p = self.loop.run("10km", "config", *args, session=auditor)
            self.assertExit(p, 1)
            self.assertIn(f"only the operator changes settings; session {auditor} is a "
                          "auditor's", p.stderr)
        p = self.loop.run("10km", "config", "set", "budget.total", "1", session="no-such")
        self.assertExit(p, 1)
        self.assertIn("no longer active", p.stderr)
        self.assertFalse(os.path.exists(self.store))
        p = self.loop.run("10km", "config", "get", "budget.total", session=auditor)
        self.assertExit(p, 0)  # reading is open to all
        self.assertExit(self.loop.run("10km", "config", "list", session=auditor), 0)
        p = self.loop.run("10km", "config", "show", session=auditor)
        self.assertExit(p, 0)
        self.assertRegex(p.stdout, r"(?m)^BACKLOG_SIZE=50$")
        operator = self.loop.session("operator", "alice")["name"]
        p = self.loop.run("10km", "config", "set", "budget.total", "50", session=operator)
        self.assertExit(p, 0)
        self.assertEqual(self.stored(), {"BUDGET_TOTAL": "50"})
        self.loop.msm("session", "expired", auditor)
        self.loop.msm("session", "expired", operator)
        p = self.loop.run("10km", "config", "unset", "budget.total", session=operator)
        self.assertExit(p, 1)  # R87: an expired session changes nothing

    def test_file_is_the_operators_and_writes_leave_no_temporary_files(self):  # R373
        self.assertExit(self.config("set", "budget.total", "1"), 0)
        self.assertExit(self.config("set", "max.tasks.per.cycle", "3"), 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.store).st_mode), 0o600)
        self.assertEqual(self.stored(), {"BUDGET_TOTAL": "1", "MAX_TASKS_PER_CYCLE": "3"})
        self.assertEqual(glob.glob(os.path.join(self.loop.root, ".10km", ".config.json.*")), [])

    def test_broken_file_is_reported_ignored_and_not_replaced(self):  # R373
        os.makedirs(os.path.dirname(self.store), exist_ok=True)
        with open(self.store, "w") as f:
            f.write('{"BUDGET_TOTAL": ')
        p = self.config("set", "budget.total", "5")
        self.assertExit(p, 1)
        self.assertIn("fix or remove it first", p.stderr)
        with open(self.store) as f:
            self.assertEqual(f.read(), '{"BUDGET_TOTAL": ')
        self.assertExit(self.config("unset", "budget.total"), 1)
        doctor = self.loop.run("10km", "doctor").stdout
        self.assertRegex(doctor, r"(?m)^FAIL config\.json: .*config\.json: ")
        self.assertRegex(doctor, r"(?m)^ok   loop\.env: ")  # not loop.env's fault
        self.loop.start()
        self.assertIn("config error", self.dispatch())  # the loop runs on
        self.assertFalse(self.loop.msm("loop", "get")["stopped"])
        with open(self.store, "w") as f:
            f.write('{"BUDGET_TOTAL": ["x"]}')
        self.assertIn("is not a setting name with a string value", self.dispatch())


class TestStore(LoopCase):
    def store(self, data):
        os.makedirs(self.cfg.state_dir, exist_ok=True)
        with open(self.cfg.store_path, "w") as f:
            json.dump(data, f)

    def test_precedence_and_nothing_exported(self):  # R14 R338
        self.store({"MAX_TASKS_PER_CYCLE": "5", "BACKLOG_SIZE": 8, "LOOP_ROOT": "/elsewhere",
                    "IDLE_CYCLE_LIMIT": "3"})
        before = dict(os.environ)
        cfg = config.load()
        self.assertEqual(cfg.int("MAX_TASKS_PER_CYCLE", 0), 5)
        self.assertEqual(cfg.int("BACKLOG_SIZE", 0), 8)  # over the default 50
        self.assertNotIn("IDLE_CYCLE_LIMIT", cfg)  # no longer a setting: ignored
        self.assertIn("IDLE_CYCLE_LIMIT", cfg.store_ignored)
        self.assertEqual(cfg.root, self.root)  # config.json can't move the loop
        self.assertEqual((cfg.source("MAX_TASKS_PER_CYCLE"), cfg.source("HISTORY_LOGS"),
                          cfg.source("NO_SUCH")), ("config.json", "defaults.env", None))
        self.assertEqual(dict(os.environ), before)
        with mock.patch.dict(os.environ, MAX_TASKS_PER_CYCLE="7"):
            cfg = config.load()
        self.assertEqual((cfg.int("MAX_TASKS_PER_CYCLE", 0), cfg.source("MAX_TASKS_PER_CYCLE")),
                         (5, "config.json"))  # the environment sets no setting (R14)

    def test_settings_set_would_refuse_are_ignored_and_reported(self):  # R373
        self.store({"MSM_DB": "elsewhere.db", "WORKER_GATES": "evil", "PATH": "/evil",
                    "PYTHONPATH": "/evil", "BACKLOG_SIZE": "7", "LOOP_AGENT": "mine"})
        cfg = config.load()
        self.assertEqual(cfg.int("BACKLOG_SIZE", 0), 7)
        self.assertEqual(cfg.db, os.path.join(self.root, ".10km", "loop.db"))
        self.assertNotEqual(cfg.get("WORKER_GATES"), "evil")
        self.assertNotEqual(cfg.get("PATH"), "/evil")
        self.assertNotEqual(cfg.get("PYTHONPATH"), "/evil")
        self.assertEqual(cfg.store_ignored, ["MSM_DB", "PATH", "PYTHONPATH", "WORKER_GATES"])
        self.assertNotIn("TENKM_STORE_ERROR", cfg)  # readable: ignored, not broken
        [check] = [c for c in doctor.check_config(cfg) if c[1] == "config.json"]
        self.assertEqual(check[0], doctor.WARN)
        self.assertIn("holds MSM_DB, PATH, PYTHONPATH, WORKER_GATES", check[2])
        for name in ("MSM_DB", "WORKER_GATES", "PATH", "PYTHONPATH"):
            configcmd.unset(cfg, name)  # unset removes them
        with open(self.cfg.store_path) as f:
            self.assertEqual(json.load(f), {"BACKLOG_SIZE": "7", "LOOP_AGENT": "mine"})
        self.assertEqual(config.load().store_ignored, [])

    def test_a_child_reads_the_files_itself(self):  # R338 R371
        """A long-running parent (run-loop, 10km mcp) passes no settings on: its
        children read config.json, and see a change made after the parent loaded."""
        config.load()  # the parent

        def child(*args, env=None):
            return subprocess.run([os.path.join(testenv.BIN, "10km"), *args],
                                  env=dict(os.environ, **(env or {})), capture_output=True,
                                  text=True, timeout=testenv.DEADLINE)
        self.assertRegex(child("config", "get", "budget.total").stdout,
                         r"^BUDGET_TOTAL=  \(defaults\.env: ")
        self.assertEqual(child("config", "set", "budget.total", "200").returncode, 0)
        p = child("config", "get", "budget.total")
        self.assertEqual(p.stdout.strip(),
                         f"BUDGET_TOTAL=200  (config.json: {self.cfg.store_path})")
        cfg = config.load()  # the parent again, as run-loop each interval
        self.assertEqual((cfg["BUDGET_TOTAL"], cfg.source("BUDGET_TOTAL")), ("200", "config.json"))
        self.assertNotIn("BUDGET_TOTAL", os.environ)  # nothing exported
        p = child("config", "get", "budget.total", env={"BUDGET_TOTAL": "5"})
        self.assertEqual(p.stdout.strip(),  # a caller's environment sets no setting
                         f"BUDGET_TOTAL=200  (config.json: {self.cfg.store_path})")

    def test_show_round_trips_through_bash(self):  # R370
        tricky = 'say "it\'s $HOME" `x` \\ \n  second line\t* \'\'\n'
        self.store({"PROJECT_NAME": tricky, "BUDGET_TOTAL": "12.5"})
        os.environ.pop("BUDGET_TOTAL", None)
        cfg = config.load()
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(configcmd.main(cfg, ["show"]), 0)
        text = out.getvalue()
        expected = config.shown_settings(cfg)
        self.assertEqual((expected["PROJECT_NAME"], expected["BUDGET_TOTAL"]), (tricky, "12.5"))
        env_file = os.path.join(self.tmp.name, "settings.env")
        with open(env_file, "w") as f:
            f.write(text)
        # eval it, or source it as an env file (bash 3.2 can't source <(...)).
        for script in ('eval "$1"', 'set -a; . "$2"; set +a'):
            p = subprocess.run([config.bash(), "-c", script + '; for n in "${@:3}"; do '
                                'printf "%s=%s\\0" "$n" "${!n}"; done', "show", text,
                                env_file, *expected], env={"PATH": os.environ["PATH"]},
                               capture_output=True, check=True, timeout=testenv.DEADLINE)
            got = dict(item.split("=", 1) for item in p.stdout.decode().split("\0") if item)
            self.assertEqual(got, expected)

    def test_show_leaves_out_commands_agent_path_and_loop_settings(self):  # R370
        self.store({"NOTIFY_CMD": "curl secret", "WORKER_AGENT": "agent --key k",
                    "LAUNCHER": "process", "AGENT_PATH": "/bin"})
        with open(config.loop_env_path(self.root), "w") as f:
            f.write('WORKER_GATES="make test"\n')
        cfg = config.load()
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            configcmd.main(cfg, ["show"])
        names = [line.split("=", 1)[0] for line in out.getvalue().splitlines()]
        self.assertEqual(names, list(config.shown_settings(cfg)))
        for name in ("NOTIFY_CMD", "LAUNCHER", "AGENT_PATH", "WORKER_GATES", "VALIDATION_GATES",
                     "GATE_WAIT") + tuple(n for n in config.keys() if n.endswith("_AGENT")):
            self.assertNotIn(name, names)
        self.assertNotIn("secret", out.getvalue())
        self.assertEqual(set(names), {n for n in config.keys() if config.shown(n)})
        self.assertIn("BUDGET_TOTAL", names)

    def test_show_gives_numbers_as_the_dispatcher_applies_them(self):  # R370 R384
        cfg = config.Config(LOOP_ROOT=self.root, BACKLOG_SIZE="9", MAX_TASKS_PER_CYCLE="many",
                            SESSION_TIMEOUT="", WORKER_TIMEOUT="60")
        got = config.shown_settings(cfg)
        self.assertEqual((got["BACKLOG_SIZE"], got["MAX_TASKS_PER_CYCLE"], got["SESSION_TIMEOUT"],
                          got["WORKER_TIMEOUT"], got["PLANNER_TIMEOUT"], got["BUDGET_TOTAL"]),
                         ("9", "0", "3600", "60", "3600", ""))  # unset: empty

    def test_a_change_applies_to_the_next_load(self):  # R371
        self.assertIsNone(self.cfg.get("BUDGET_TOTAL") or None)
        configcmd.set_(self.cfg, "BUDGET_TOTAL", "50")
        self.assertEqual(config.load()["BUDGET_TOTAL"], "50")
        configcmd.unset(self.cfg, "BUDGET_TOTAL")
        self.assertEqual(config.load().get("BUDGET_TOTAL"), "")  # the default

    def test_a_failed_write_leaves_the_file_as_it_was(self):  # R373
        configcmd.set_(self.cfg, "BUDGET_TOTAL", "50")
        before = testenv.read(self.cfg.store_path)
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                configcmd.set_(self.cfg, "BUDGET_TOTAL", "60")
        self.assertEqual(testenv.read(self.cfg.store_path), before)
        self.assertEqual(json.loads(before)["BUDGET_TOTAL"], "50")
        self.assertEqual(os.listdir(self.cfg.state_dir).count("config.json"), 1)
        self.assertEqual([n for n in os.listdir(self.cfg.state_dir)
                          if n.startswith(".config.json.")], [])


class TestSpend(LoopCase):
    def test_unit_is_credits_if_any_run_reported_credits(self):  # R374
        self.assertEqual(budget.spent(self.cfg), (0, "dollars"))  # no log yet
        write_usage(self.cfg.usage_log, {"total_cost_usd": 1.5}, {"total_cost_usd": 2.25},
                    {"duration_ms": 9})
        self.assertEqual(budget.spent(self.cfg), (3.75, "dollars"))
        with open(self.cfg.usage_log, "a") as f:
            f.write("not json\n[1]\n")
        write_usage(self.cfg.usage_log, {"credits": 10.5}, {"credits": 2})
        self.assertEqual(budget.spent(self.cfg), (12.5, "credits"))  # never added to dollars

    def test_values_and_text(self):  # R374 R379
        self.assertIsNone(budget.parse(""))
        self.assertEqual(budget.parse(" 12.5 "), 12.5)
        for bad in ("x", "0", "-1", "nan", "inf"):
            with self.assertRaises(budget.BadBudget):
                budget.parse(bad)
        self.assertEqual(budget.spent_text(123.4, 120, "credits"), "123.4 of 120 credits spent")
        self.assertEqual(budget.spent_text(12.3, 120, "dollars"), "$12.30 of $120.00 spent")
        self.assertEqual(budget.percent(107.99, 120), 89)

    def test_status_line_only_with_a_budget(self):  # R379
        now = "2026-01-01T12:00:00Z"
        self.assertNotIn("Budget:", status.report(self.cfg, now=now))
        write_usage(self.cfg.usage_log, {"credits": 108})
        cfg = self.reload(BUDGET_TOTAL="120")
        self.assertIn("\nBudget: 108 of 120 credits spent (90%)\n", status.report(cfg, now=now))
        write_usage(self.cfg.usage_log, {"total_cost_usd": 3})
        self.assertIn("\nBudget: 108 of 120 credits spent (90%) (credits: some runs report "
                      "credits; dollars are not counted)\n", status.report(cfg, now=now))
        cfg = self.reload(BUDGET_TOTAL="lots")
        self.assertIn("\nBudget: BUDGET_TOTAL 'lots' is not a number above 0 (from config.json); "
                      "not checked\n", status.report(cfg, now=now))


class TestCheckFailure(LoopCase):
    def test_a_failed_check_never_stops_the_pass(self):  # R375
        self.start_loop()
        p = dispatch.Pass(self.reload(BUDGET_TOTAL="10"))
        with mock.patch("tenkm.budget._check", side_effect=RuntimeError("disk on fire")):
            p.run()
        self.assertEqual(len(self.sessions("curator")), 1)  # launched as usual
        self.assertEqual([(t, pr, k) for t, _, pr, k in p.notices],
                         [("Budget check failed", "critical", "budget-check-failed")])


@testenv.slow
class TestBudgetCheck(ConfigCase):
    def setUp(self):
        super().setUp()
        self.notices = os.path.join(self.tmp, "notices")
        self.loop.set(NOTIFY_CMD=f'echo "$TENKM_PRIORITY|$TENKM_TITLE" >> {self.notices}')
        self.usage = os.path.join(self.loop.base, "state", "usage.jsonl")
        self.loop.start()

    def spend(self, **figures):
        write_usage(self.usage, figures)

    def sent(self):
        return (testenv.read(self.notices) or "").splitlines()

    def escalations(self, title, status=None):
        filt = {"type": "escalation", "assignee_role": "operator"}
        if status:
            filt["status"] = status
        return [i for i in self.loop.msm("issue", "list", json.dumps(filt)) if title in i["title"]]

    def loop_state(self):
        loop = self.loop.msm("loop", "get")
        return loop["stopped"], loop["reason"]

    def status(self):
        return self.loop.ok("10km", "status")

    def test_below_the_budget_the_loop_runs_on(self):  # R375 R379
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(total_cost_usd=50)
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))
        self.assertEqual(self.escalations("Budget"), [])
        self.assertEqual([s["role"] for s in self.loop.active()], ["planner"])
        self.assertIn("Budget: $50.00 of $120.00 spent (41%)", self.status())
        self.assertEqual(self.sent(), [])

    def test_no_budget_no_check_and_no_line(self):  # R374 R379
        self.spend(total_cost_usd=10 ** 6)
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))
        self.assertNotIn("Budget", self.status())

    def test_near_the_budget_one_high_escalation_per_total(self):  # R376
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(credits=108)
        self.dispatch()
        self.dispatch()
        [issue] = self.escalations("Budget nearly reached")
        self.assertRegex(issue["title"],
                         r"^Budget nearly reached: 108 of 120 credits spent \(90%\)$")
        self.assertEqual((issue["severity"], issue["assigner_session"]), ("high", None))
        self.assertEqual(self.loop_state(), (0, None))  # runs on
        self.assertEqual(self.sent(), [])  # no notification
        self.loop.msm("issue", "update", issue["id"], '{"status": "resolved"}')
        self.dispatch()  # resolved without raising: it doesn't come back
        self.assertEqual(len(self.escalations("Budget nearly reached")), 1)
        self.loop.ok("10km", "config", "set", "budget.total", "200")
        self.spend(credits=72)  # 180 of 200
        self.dispatch()
        [new] = self.escalations("Budget nearly reached", "open")
        self.assertIn("180 of 200 credits spent (90%)", new["title"])

    def test_at_the_budget_stop_escalate_and_notify_once(self):  # R375
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(credits=100)
        self.spend(credits=23.4)
        self.dispatch()
        self.dispatch()
        self.assertEqual(self.loop_state(), (1, "budget reached: 123.4 of 120 credits spent"))
        [issue] = self.escalations("Budget reached")
        self.assertEqual(issue["title"], "Budget reached: 123.4 of 120 credits spent")
        self.assertEqual((issue["severity"], issue["status"]), ("blocking", "open"))
        self.assertIn("10km config set budget.total", issue["description"])
        self.assertEqual(self.sent(), ["critical|Budget reached: 123.4 of 120 credits spent"])
        self.assertEqual(self.loop.active(), [])  # nothing launched
        self.assertIn("Budget: 123.4 of 120 credits spent (102%)", self.status())

    def test_exactly_at_the_budget_is_reached(self):  # R375
        self.loop.ok("10km", "config", "set", "budget.total", "12.5")
        self.spend(total_cost_usd=12.5)
        self.dispatch()
        self.assertEqual(self.loop_state(), (1, "budget reached: $12.50 of $12.50 spent"))

    def test_a_stopped_loop_keeps_its_reason_and_is_escalated(self):  # R375 R382
        self.loop.ok("10km", "pause", "for", "lunch")
        self.loop.ok("10km", "config", "set", "budget.total", "1")
        self.spend(total_cost_usd=2)
        self.dispatch()
        self.assertEqual(self.loop_state(), (1, "for lunch"))
        self.dispatch()
        self.assertEqual(len(self.escalations("Budget reached", "open")), 1)
        self.assertEqual(len(self.sent()), 1)
        self.assertExit(self.loop.run("10km", "resume"), 2)  # R313

    def test_resume_is_refused_until_resolved_then_raising_lets_it_run(self):  # R377 R313
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(credits=123.4)
        self.dispatch()
        self.assertExit(self.loop.run("10km", "resume"), 2)  # EPERM: the escalation is open
        self.loop.ok("10km", "config", "set", "budget.total", "200")  # while stopped
        [issue] = self.escalations("Budget reached")
        self.loop.msm("issue", "update", issue["id"], '{"status": "resolved", '
                      '"resolution": "Budget raised to 200"}')
        self.assertExit(self.loop.run("10km", "resume"), 0)
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))
        self.assertEqual([s["role"] for s in self.loop.active()], ["planner"])
        self.assertIn("Budget: 123.4 of 200 credits spent (61%)", self.status())
        self.assertEqual(len(self.sent()), 1)

    def test_resolving_before_raising_brings_a_new_escalation(self):  # R377 R375
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(credits=130)
        self.dispatch()
        [issue] = self.escalations("Budget reached")
        self.loop.msm("issue", "update", issue["id"], '{"status": "resolved", '
                      '"resolution": "raising it"}')  # before raising the budget
        self.dispatch()
        self.assertEqual(len(self.escalations("Budget reached", "open")), 1)   # a new one
        self.assertExit(self.loop.run("10km", "resume"), 2)  # R313
        self.loop.ok("10km", "config", "set", "budget.total", "300")
        [issue] = self.escalations("Budget reached", "open")
        self.loop.msm("issue", "update", issue["id"], '{"status": "resolved", '
                      '"resolution": "raised to 300"}')
        self.dispatch()
        self.assertEqual(self.escalations("Budget reached", "open"), [])
        self.assertExit(self.loop.run("10km", "resume"), 0)
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))

    def test_only_the_dispatchers_escalations_count(self):  # R375 R376
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        auditor = self.loop.session("auditor")["name"]
        for title in ("Budget reached: 1 of 120 credits spent",
                      "Budget nearly reached: 108 of 120 credits spent (90%)"):
            self.loop.msm("issue", "create", json.dumps(
                {"type": "escalation", "title": title, "assignee_role": "operator",
                 "severity": "high"}), session=auditor)
        self.spend(credits=110)
        self.dispatch()
        near = [i for i in self.escalations("Budget nearly reached")
                if i["assigner_session"] is None]
        self.assertEqual(len(near), 1)
        self.spend(credits=20)
        self.dispatch()
        reached = [i for i in self.escalations("Budget reached")
                   if i["assigner_session"] is None]
        self.assertEqual([i["severity"] for i in reached], ["blocking"])
        self.assertEqual(self.loop_state(), (1, "budget reached: 130 of 120 credits spent"))
        self.assertEqual(len(self.sent()), 1)

    def test_the_budgets_issues_by_assignee_and_title_whatever_the_type(self):  # R375 R376 R411
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        # Without an assigner_session and assigned to the operator, any type is the
        # budget's; the same titles assigned to the Planner are not.
        for kind, assignee, title in (
                ("budget", "operator", "Budget nearly reached: 1 of 120 credits spent (1%)"),
                ("budget", "operator", "Budget reached: 1 of 120 credits spent"),
                ("escalation", "planner", "Budget reached: 2 of 120 credits spent")):
            self.loop.msm("issue", "create", json.dumps(
                {"type": kind, "title": title, "assignee_role": assignee, "severity": "blocking"}))
        self.spend(credits=130)
        self.dispatch()
        titles = [i["title"] for i in self.loop.msm("issue", "list")]
        self.assertEqual(len(titles), 3)  # nothing new: the open budget issue is the budget's
        self.assertEqual(self.loop_state(), (1, "budget reached: 130 of 120 credits spent"))
        self.assertEqual(self.sent(), ["critical|Budget reached: 130 of 120 credits spent"])

    def test_a_budget_still_reached_stops_the_loop_again(self):  # R377
        self.loop.ok("10km", "config", "set", "budget.total", "120")
        self.spend(credits=130)
        self.dispatch()
        [first] = self.escalations("Budget reached")
        self.loop.msm("issue", "update", first["id"], '{"status": "answered", '
                      '"resolution": "carry on"}')  # answered, not raised
        self.assertExit(self.loop.run("10km", "resume"), 0)
        self.dispatch()
        self.assertEqual(self.loop_state(), (1, "budget reached: 130 of 120 credits spent"))
        [second] = self.escalations("Budget reached", "open")
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["id"], first["id"] + 1)
        self.assertEqual(second["title"], "Budget reached: 130 of 120 credits spent")  # R409: no number
        self.assertEqual(len(self.sent()), 2)  # once for each escalation
        self.assertEqual(self.loop.active(), [])

    def test_unset_removes_the_budget(self):  # R377
        self.loop.ok("10km", "config", "set", "budget.total", "1")
        self.spend(total_cost_usd=5)
        self.dispatch()
        self.loop.ok("10km", "config", "unset", "budget.total")
        [issue] = self.escalations("Budget reached")
        self.loop.msm("issue", "update", issue["id"], '{"status": "resolved"}')
        self.assertExit(self.loop.run("10km", "resume"), 0)
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))
        self.assertNotIn("Budget", self.status())

    def test_an_invalid_budget_is_not_checked_and_notified_once(self):  # R378
        os.makedirs(os.path.dirname(self.store), exist_ok=True)
        testenv.write_settings(self.loop.root, BUDGET_TOTAL="12O")  # by hand: `set` refuses it
        self.spend(total_cost_usd=500)
        self.dispatch()
        self.dispatch()
        self.assertEqual(self.loop_state(), (0, None))
        self.assertEqual(self.sent(), ["critical|Budget not checked"])
        self.assertIn("Budget: BUDGET_TOTAL '12O' is not a number above 0 (from config.json); "
                      "not checked", self.status())
        self.loop.ok("10km", "config", "unset", "budget.total")
        self.dispatch()  # no budget: the notice may be sent again next time
        testenv.write_settings(self.loop.root, BUDGET_TOTAL="x")
        self.dispatch()
        self.assertEqual(self.sent(), ["critical|Budget not checked"] * 2)


if __name__ == "__main__":
    unittest.main()
