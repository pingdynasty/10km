"""Tests for tenkm.usage: usage records kept in usage.jsonl.

Run: python3 -m unittest tests.test_usage
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tenkm import dispatch, msm, usage  # noqa: E402
from tenkm.config import Config  # noqa: E402

CLAUDE_RESULT = {
    "type": "result", "subtype": "success", "is_error": False, "duration_ms": 61234,
    "duration_api_ms": 58000, "num_turns": 12, "result": "Done.",
    "session_id": "4f1c-abcd", "total_cost_usd": 1.375,
    "usage": {"input_tokens": 1200, "output_tokens": 3400,
              "cache_read_input_tokens": 450000, "cache_creation_input_tokens": 23000,
              "server_tool_use": {"web_search_requests": 0}}}
FIGURES = {"harness_session_id": "4f1c-abcd", "duration_ms": 61234, "num_turns": 12,
           "total_cost_usd": 1.375, "input_tokens": 1200, "output_tokens": 3400,
           "cache_read_input_tokens": 450000, "cache_creation_input_tokens": 23000}
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return f.read()


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("LOOP_SESSION", None)  # gates run the tests inside a session
        os.environ.pop("MSM_LOG", None)
        self.cfg = Config(LOOP_ROOT=self.root, MSM_DB=os.path.join(self.root, "db", "loop.db"),
                          LAUNCHER="process", LOOP_AGENT="claude -p --output-format json")

    def session(self, name="cycle1-worker1-abc", role="worker", log=None):
        directory = os.path.join(self.root, name)
        os.makedirs(directory, exist_ok=True)
        if log is not None:
            with open(os.path.join(directory, "agent.log"), "w") as f:
                f.write(log)
        return {"name": name, "role": role, "cycle": 1, "working_directory": directory}

    def lines(self):
        with open(self.cfg.usage_log) as f:
            return [json.loads(line) for line in f]

    # --- the path setting ----------------------------------------------------
    def test_path_defaults_next_to_database(self):
        self.assertEqual(self.cfg.usage_log, os.path.join(self.root, "db", "usage.jsonl"))

    def test_path_setting(self):
        self.cfg["USAGE_LOG"] = os.path.join(self.root, "elsewhere.jsonl")
        self.assertEqual(self.cfg.usage_log, os.path.join(self.root, "elsewhere.jsonl"))

    # --- parsing ---------------------------------------------------------------
    def test_parse_claude_result(self):
        self.assertEqual(usage.parse_result(json.dumps(CLAUDE_RESULT)), FIGURES)

    def test_parse_result_after_other_output(self):
        text = "warning: something\n" + json.dumps(CLAUDE_RESULT) + "\n"
        self.assertEqual(usage.parse_result(text), FIGURES)

    def test_parse_non_json_log(self):
        self.assertEqual(usage.parse_result("I did the task.\n{not json\n"), {})
        self.assertEqual(usage.parse_result('{"type": "message"}'), {})
        self.assertEqual(usage.parse_result(""), {})

    def test_missing_figures_are_omitted(self):
        partial = {"type": "result", "num_turns": 2, "usage": {"output_tokens": "many"}}
        self.assertEqual(usage.parse_result(json.dumps(partial)), {"num_turns": 2})

    # kiro-cli fixtures: captured with kiro-cli 2.37.0 --output-format stream-json
    def test_parse_kiro_v2_log(self):
        """R26 R267: engine v2."""
        self.assertEqual(usage.parse_kiro(fixture("kiro-v2-stream.jsonl")), {
            "harness_session_id": "742d77a6-c2e2-429c-9200-7324d02160ca",
            "duration_ms": 1879, "credits": 0.9612229740630184})

    def test_parse_kiro_v3_log(self):
        """R26 R267: engine v3."""
        self.assertEqual(usage.parse_kiro(fixture("kiro-v3-stream.jsonl")), {
            "harness_session_id": "sess_dbbb97e6-50d7-437d-85e6-46e591cdb838",
            "duration_ms": 4986, "credits": 0.4030556404311775, "num_turns": 1})

    def test_parse_kiro_acp_run_counts_turns(self):
        """R368: a kiro-cli 3 run of two turns: two turn_end events, each turn's time and
        credits counted once though both turn_completion and metadata report them."""
        self.assertEqual(usage.parse_kiro(fixture("kiro-acp-run.jsonl")), {
            "harness_session_id": "sess_alpha", "duration_ms": 3000, "credits": 3.75,
            "num_turns": 2})

    def test_parse_kiro_turns_without_turn_end(self):
        """R368: no turn_end events: the turns are the turn_completion events."""
        text = "\n".join(line for line in fixture("kiro-acp-run.jsonl").splitlines()
                         if '"turn_end"' not in line)
        self.assertEqual(usage.parse_kiro(text)["num_turns"], 2)
        self.assertNotIn("num_turns", usage.parse_kiro(fixture("kiro-v2-stream.jsonl")))

    def test_parse_kiro_sums_turns(self):
        turn = {"type": "metadata", "data": {"sessionId": "s", "turnDurationMs": 1000,
                "meteringUsage": [{"value": 1.5, "unit": "credit"},
                                  {"value": 9, "unit": "other"}]}}
        text = "\n".join([json.dumps(turn)] * 3)
        self.assertEqual(usage.parse_kiro(text),
                         {"harness_session_id": "s", "duration_ms": 3000, "credits": 4.5})

    def test_parse_kiro_untrusted(self):
        """Bad shapes, NaN and huge numbers are dropped; plain text reports nothing."""
        self.assertEqual(usage.parse_kiro("ok\n"), {})
        bad = ['{"type": "metadata", "data": {"turnDurationMs": NaN, "meteringUsage": 3}}',
               '{"type": "metadata", "data": {"meteringUsage": [{"value": 1e300, "unit": "credit"}]}}',
               '{"type": "sessionUpdate", "data": {"update": {"_meta": {"kiro": []}}}}',
               '{"type": "sessionUpdate", "data": {"update": "x"}}', '{"data": 5}', '[1]',
               '{"type": "metadata", "data": {"sessionId": 7, "turnDurationMs": true}}']
        self.assertEqual(usage.parse_kiro("\n".join(bad)), {})

    def test_record_kiro_run_by_harness(self):
        """The harness of the role's command picks the parser."""
        self.cfg["WORKER_AGENT"] = 'kiro-cli chat --output-format stream-json "$FIRST_MESSAGE"'
        rec = usage.record(self.cfg, self.session(log=fixture("kiro-v2-stream.jsonl")))
        self.assertEqual((rec["harness"], rec["credits"], rec["duration_ms"]),
                         ("kiro-cli", 0.9612229740630184, 1879))
        self.assertNotIn("input_tokens", rec)
        # A Claude result in a kiro log isn't read as kiro's, and vice versa.
        self.assertEqual(usage.parse_log("kiro-cli", json.dumps(CLAUDE_RESULT)), {})
        self.assertEqual(usage.parse_log("claude", fixture("kiro-v2-stream.jsonl")), {})

    def test_harness_name(self):
        self.assertEqual(usage.harness_name("/usr/bin/claude -p x"), "claude")
        self.assertEqual(usage.harness_name('codex exec "$FIRST_MESSAGE"'), "codex")
        self.assertEqual(usage.harness_name(""), "")

    def test_harness_name_skips_assignments_and_env(self):  # R403
        cases = {
            'BASH_DEFAULT_TIMEOUT_MS=1800000 B=2 claude -n "$SESSION" -p x': "claude",
            "env X=1 kiro-cli chat": "kiro-cli",
            "/usr/bin/env -i X=1 /opt/bin/claude -p x": "claude",
            "env -u HOME --unset=PAGER -C /tmp X=1 codex exec": "codex",
            "A=1 env B=2 env pi": "pi",
            'env -S "X=1 claude -p"': "claude",
            "env --split-string='hermes chat'": "hermes",
            "env - X=1 codex": "codex",
            "env -- claude": "claude",
            "X=1": "", "env": "", "env X=1": "",
            "./my-env X=1": "my-env",  # only env itself is skipped
            "X=1 claude": "claude",
            "env -iu NAME claude": "claude",       # a bundle ending in an option's letter
            "env -uNAME -i claude": "claude",
            "env -a name claude": "claude", "env --argv0 name claude": "claude",
            "env --argv0=name claude": "claude",
        }
        for command, harness in cases.items():
            self.assertEqual(usage.harness_name(command), harness, command)

    def test_harness_name_skips_wrappers(self):  # R403
        cases = {
            "exec claude -p x": "claude", "exec -a name claude": "claude",
            "exec -c claude": "claude", "exec -l claude": "claude", "exec -cla name claude": "claude",
            "command claude": "claude", "command -p claude": "claude",
            "nohup claude": "claude", "nohup -- claude": "claude",
            "nice claude": "claude", "nice -n 5 claude": "claude", "nice -n5 claude": "claude",
            "nice -n -5 claude": "claude", "nice -10 claude": "claude",
            "nice --adjustment=3 claude": "claude", "nice --adjustment 3 claude": "claude",
            "timeout 1h claude": "claude", "timeout -s KILL -k 10 1h claude": "claude",
            "timeout -sKILL -k10 1h claude": "claude",
            "timeout --signal=TERM --preserve-status --foreground 30m claude": "claude",
            "timeout --kill-after 5 30m claude": "claude",
            "stdbuf -oL -e0 claude": "claude", "stdbuf -o L -i 0 claude": "claude",
            "stdbuf --output=L --error 0 claude": "claude",
            "X=1 exec nice -n 5 timeout 1h env Y=2 stdbuf -oL kiro-cli chat": "kiro-cli",
            "exec": "", "timeout 1h": "", "nice -n 5": "",
        }
        for command, harness in cases.items():
            self.assertEqual(usage.harness_name(command), harness, command)

    def test_a_command_with_assignments_records_claude_usage(self):  # R403
        self.cfg["WORKER_AGENT"] = ("BASH_DEFAULT_TIMEOUT_MS=1800000 claude --output-format "
                                    'json -p "$FIRST_MESSAGE"')
        rec = usage.record(self.cfg, self.session(log=json.dumps(CLAUDE_RESULT)))
        self.assertEqual(rec["harness"], "claude")
        self.assertEqual(rec["total_cost_usd"], CLAUDE_RESULT["total_cost_usd"])

    def test_a_command_through_env_records_kiro_credits(self):  # R403
        self.cfg["WORKER_AGENT"] = ('env X=1 kiro-cli chat --output-format stream-json '
                                    '"$FIRST_MESSAGE"')
        rec = usage.record(self.cfg, self.session(log=fixture("kiro-v2-stream.jsonl")))
        self.assertEqual((rec["harness"], rec["credits"]), ("kiro-cli", 0.9612229740630184))

    # --- recording -------------------------------------------------------------
    def test_record_claude_run(self):
        usage.record(self.cfg, self.session(log=json.dumps(CLAUDE_RESULT)))
        [rec] = self.lines()
        self.assertRegex(rec.pop("recorded_at"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(rec, dict(FIGURES, session="cycle1-worker1-abc", role="worker",
                                   cycle=1, harness="claude"))

    def test_record_non_json_log(self):
        self.cfg["WORKER_AGENT"] = "fake-agent"
        usage.record(self.cfg, self.session(log="plain text\n"))
        [rec] = self.lines()
        self.assertEqual(set(rec), {"session", "role", "cycle", "recorded_at", "harness"})
        self.assertEqual(rec["harness"], "fake-agent")

    def test_no_duplicate_record(self):
        s = self.session(log=json.dumps(CLAUDE_RESULT))
        self.assertIsNotNone(usage.record(self.cfg, s))
        self.assertIsNone(usage.record(self.cfg, s))
        usage.record(self.cfg, self.session("cycle1-worker2-def", log="x"))
        self.assertEqual([r["session"] for r in self.lines()],
                         ["cycle1-worker1-abc", "cycle1-worker2-def"])

    def test_untrusted_logs(self):
        s = self.session(log='{"type": "result", "duration_ms": NaN, "num_turns": 1e300}')
        self.assertNotIn("duration_ms", usage.record(self.cfg, s))
        fifo = self.session("cycle1-worker2-def")
        os.mkfifo(os.path.join(fifo["working_directory"], "agent.log"))
        self.assertIsNone(usage.record(self.cfg, fifo))  # returns at once, doesn't block

    def test_skips_runs_without_log(self):
        self.assertIsNone(usage.record(self.cfg, self.session()))
        self.assertIsNone(usage.record(self.cfg, self.session("op-x", "operator")))
        self.assertFalse(os.path.exists(self.cfg.usage_log))

    def test_records_operator_agents(self):  # M77 R360
        """An operator session has an agent.log only when its agent ran through the
        launcher (`session start --detach`); its record says so. Its kind is on the
        session record, not in the usage line (R360)."""
        one_shot = self.session("operator-b-y", "operator", log=json.dumps(CLAUDE_RESULT))
        rec = usage.record(self.cfg, one_shot)
        self.assertEqual((rec["role"], rec["total_cost_usd"]), ("operator", CLAUDE_RESULT["total_cost_usd"]))
        self.assertNotIn("kind", rec)

    def test_safe_record_never_raises(self):
        self.cfg["USAGE_LOG"] = os.path.join(self.root, "is-a-dir")
        os.makedirs(self.cfg["USAGE_LOG"])
        self.assertIsNone(usage.safe_record(self.cfg, self.session(log="x")))

    # --- the Dispatcher ----------------------------------------------------------
    def test_dispatcher_records_finished_sessions_once(self):
        with msm.transaction(self.cfg.db, create=True) as m:
            m.init()
            m.loop_start()
            s = m.session_create("auditor", None, self.root)
        directory = s["working_directory"]
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "agent.log"), "w") as f:
            f.write(json.dumps(CLAUDE_RESULT))
        p = dispatch.Pass(self.cfg)
        with mock.patch.object(dispatch, "log"):
            p.record_usage()  # still active: not recorded
            self.assertFalse(os.path.exists(self.cfg.usage_log))
            with msm.transaction(self.cfg.db) as m:
                m.session_status(s["name"], "done")
            p.record_usage()
            p.record_usage()
        [rec] = self.lines()
        self.assertEqual((rec["session"], rec["role"], rec["num_turns"]),
                         (s["name"], "auditor", 12))

    def test_dispatcher_survives_bad_usage_log(self):
        os.makedirs(self.cfg.usage_log)  # unreadable as a file
        p = dispatch.Pass(self.cfg)
        with mock.patch.object(dispatch, "log"):
            p.record_usage()  # no database either: logs and returns


if __name__ == "__main__":
    unittest.main()
