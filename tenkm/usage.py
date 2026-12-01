"""tenkm.usage: each agent run's harness usage, kept in Config.usage_log (R26, R267).

One JSON object per finished agent run: session, role, cycle, recorded_at (UTC),
harness, harness_session_id and the FIGURES the harness reports (omitted, not
zero, when it doesn't). The figures come from the end of agent.log, read by the
harness's parser (PARSERS, by harness_name): Claude Code's JSON result with
`--output-format json`, or kiro-cli's events with `--output-format stream-json`
(credits, time and turns, no tokens). Other harnesses get the Claude parser. A session
is recorded once. An operator session's kind is on its session record (R360).
"""
import json
import math
import os
import re
import stat
import shlex
from datetime import datetime, timezone

from .locks import lock

TAIL_BYTES = 1 << 20  # the result is at the end of the log
RESULT = ("duration_ms", "num_turns", "total_cost_usd")  # top-level in the result
TOKENS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
          "cache_creation_input_tokens")
FIGURES = RESULT + TOKENS + ("credits",)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Commands that run another command (R403), with their options that take an
# argument: short ones (letters, which may end a bundle: `-iu NAME`, `-uNAME`) and
# long ones (`--unset NAME`, `--unset=NAME`). env's -S/--split-string holds the
# command itself; timeout's first operand is its duration.
WRAPPERS = {
    "env": ("uCPSa", ("--unset", "--chdir", "--split-string", "--argv0")),
    "exec": ("a", ()),
    "command": ("", ()),
    "nohup": ("", ()),
    "nice": ("n", ("--adjustment",)),
    "timeout": ("sk", ("--signal", "--kill-after")),
    "stdbuf": ("ioe", ("--input", "--output", "--error")),
}
SPLIT = ("S", "--split-string")  # env: the option whose argument is the command


def harness_name(command):
    """The harness of an agent command (R403): the basename of the program it runs,
    after any leading NAME=value assignments and wrappers (WRAPPERS) with their
    options: `X=1 claude ...`, `env -u Y X=1 claude ...` and `exec nice -n 5 timeout
    1h claude ...` are all claude. env's -S string is read as the command it holds."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        words = (command or "").split()
    while words:
        name = os.path.basename(words[0])
        if ASSIGNMENT.match(words[0]):
            words = words[1:]
        elif name in WRAPPERS:
            words = _after_options(name, words[1:])
        else:
            return name
    return ""


def _split(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _after_options(name, words):
    """The words a wrapper runs, after its options (and timeout's duration, nice's
    old `-N`); env's -S string split into words in their place."""
    short, long_ = WRAPPERS[name]
    while words and words[0].startswith("-") and words[0] != "-":
        word = words.pop(0)
        if word == "--":
            break
        if word.startswith("--"):
            option, eq, value = word.partition("=")
            if option in long_ and not eq:
                value = words.pop(0) if words else ""
            if option == "--split-string":
                return _split(value) + words
            continue
        if name == "nice" and word[1:].isdigit():  # nice -10: the old form of -n 10
            continue
        for i, letter in enumerate(word[1:], 1):
            if letter in short:
                value = word[i + 1:] or (words.pop(0) if words else "")
                if name == "env" and letter == "S":
                    return _split(value) + words
                break
    if name == "env" and words and words[0] == "-":  # an old form of -i
        words = words[1:]
    if name == "timeout" and words:  # its duration
        words = words[1:]
    return words


def is_number(value):
    """A finite JSON number of sane size (agent logs are untrusted)."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and abs(value) < 1e12)


def _objects(candidates):
    """The JSON objects among text candidates; others are skipped."""
    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            yield data


def parse_result(text):
    """The figures in the last JSON line (or whole text) with "type": "result", or {}."""
    for data in _objects([text] + text.splitlines()[::-1]):
        if data.get("type") == "result":
            return _figures(data)
    return {}


def _figures(data):
    out = {}
    if isinstance(data.get("session_id"), str):
        out["harness_session_id"] = data["session_id"]
    for key in RESULT:
        if is_number(data.get(key)):
            out[key] = data[key]
    usage = data.get("usage")
    if isinstance(usage, dict):
        for key in TOKENS:
            if is_number(usage.get(key)):
                out[key] = usage[key]
    return out


def _credits(items, key):
    """The sum of the credit amounts (`key`) in a list of usage items, or None."""
    if not isinstance(items, list):
        return None
    found = [i[key] for i in items if isinstance(i, dict) and i.get("unit") == "credit"
             and is_number(i.get(key))]
    return sum(found) if found else None


def _kiro_event(kind, data):
    """(turn ms, turn credits, session credits, kiro kind) of a kiro-cli event."""
    if kind == "metadata":  # engine v2, at the end of each turn
        return data.get("turnDurationMs"), _credits(data.get("meteringUsage"), "value"), None, None
    kiro = data.get("update")
    for key in ("_meta", "kiro"):
        kiro = kiro.get(key) if isinstance(kiro, dict) else None
    if not isinstance(kiro, dict):
        return None, None, None, None
    kiro_kind = kiro.get("kind")
    if kiro_kind == "turn_completion":  # engine v3
        return (kiro.get("elapsedTime"), _credits(kiro.get("promptTurnSummaries"), "usage"),
                None, kiro_kind)
    if kiro_kind == "session_usage":
        return None, None, _credits(kiro.get("credits"), "usage"), kiro_kind
    return None, None, None, kiro_kind if isinstance(kiro_kind, str) else None


def kiro_figures(text):
    """`parse_kiro`'s figures, and whether its credits are kiro's own session
    total (v3's `session_usage`) rather than a sum of the turns read."""
    out, session_credits = {}, None
    sources = {"metadata": ([], []), "turn_completion": ([], [])}  # (ms, credits) of turns
    kinds = {"turn_end": 0, "turn_completion": 0}
    for event in _objects(text.splitlines()):
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("sessionId"), str):
            out["harness_session_id"] = data["sessionId"]
        turn_ms, turn_credits, total, kind = _kiro_event(event.get("type"), data)
        ms, credits = sources["metadata" if event.get("type") == "metadata" else "turn_completion"]
        if is_number(turn_ms):
            ms.append(turn_ms)
        if turn_credits is not None:
            credits.append(turn_credits)
        if total is not None:
            session_credits = total
        if kind in kinds:
            kinds[kind] += 1
    # kiro-cli 3 reports each turn twice, in turn_completion and in metadata: one source only
    ms, credits = sources["turn_completion" if kinds["turn_completion"] else "metadata"]
    if ms and is_number(sum(ms)):
        out["duration_ms"] = sum(ms)
    total = session_credits if session_credits is not None else sum(credits) if credits else None
    if is_number(total):
        out["credits"] = total
    count = kinds["turn_end"] or kinds["turn_completion"]  # R368
    if count:
        out["num_turns"] = count
    return out, session_credits is not None and "credits" in out


def parse_kiro(text):
    """The figures in kiro-cli's `--output-format stream-json` events, or {}: turn
    times and credits summed (v3's turn_completion events, else v2's metadata), v3's
    last session credit total preferred, and the turns: v3's `turn_end` events, or
    its `turn_completion` events when there are none (R368). kiro-cli reports no
    tokens."""
    return kiro_figures(text)[0]


PARSERS = {"kiro-cli": parse_kiro}


def parse_log(harness, text):
    """The figures in an agent log, read by the harness's parser."""
    return PARSERS.get(harness, parse_result)(text)


def read_log(path):
    """The tail of an agent log as text, or None if it can't be read."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        size = os.fstat(fd)
        if not stat.S_ISREG(size.st_mode):  # a fifo or device must not block or flood a pass
            return None
        f.seek(max(0, size.st_size - TAIL_BYTES))
        return f.read(TAIL_BYTES).decode("utf-8", "replace")


def recorded(cfg):
    """Names of the sessions already in the usage log."""
    names = set()
    try:
        with open(cfg.usage_log) as f:
            for line in f:
                try:
                    names.add(json.loads(line)["session"])
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return names


def make_record(cfg, session, log_text, now=None):
    now = now or datetime.now(timezone.utc)
    rec = {"session": session["name"], "role": session.get("role"),
           "cycle": session.get("cycle"),
           "recorded_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "harness": harness_name(cfg.agent_command(session.get("role") or ""))}
    rec.update(parse_log(rec["harness"], log_text or ""))
    return rec


def record(cfg, session, now=None):
    """Append a session's usage record from its agent.log, once; the record, or None.

    Skips sessions without an agent.log: operator sessions have one only when
    their agent ran through the launcher (M77).
    """
    directory = session.get("working_directory") or os.path.join(cfg.root, session["name"])
    text = read_log(os.path.join(directory, "agent.log"))
    if text is None:
        return None
    with lock(cfg, "usage"):
        if session["name"] in recorded(cfg):
            return None
        rec = make_record(cfg, session, text, now)
        os.makedirs(os.path.dirname(os.path.abspath(cfg.usage_log)), exist_ok=True)
        with open(cfg.usage_log, "a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def costs(cfg, name):
    """H1: (cost_usd, credits) of a session: the sums of its usage records'
    total_cost_usd and credits, kept apart (M69); each None when no record has it."""
    cost = credits = None
    try:
        with open(cfg.usage_log) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get("session") != name:
                    continue
                c, k = rec.get("total_cost_usd"), rec.get("credits")
                if isinstance(c, (int, float)) and not isinstance(c, bool):
                    cost = (cost or 0) + c
                if isinstance(k, (int, float)) and not isinstance(k, bool):
                    credits = (credits or 0) + k
    except OSError:
        pass
    return cost, credits


def safe_record(cfg, session, log=None):
    """`record`, but never raises: usage must not stop a pass or a removal."""
    try:
        return record(cfg, session)
    except Exception as e:  # a bad log or an unwritable file only loses a record
        if log:
            log(f"usage for {session.get('name')} not recorded: {e}")
        return None
