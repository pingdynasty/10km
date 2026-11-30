"""tenkm.agentexit: records a one-shot operator agent's exit code
(docs/requirements-mcp.md, Operator Sessions: M110).

    python3 -I agentexit.py <session dir> <grace> <bash>
    (the agent command in TENKM_ONE_SHOT_AGENT)

10km starts it through LAUNCHER in place of OPERATOR_AGENT (tenkm/opsessions.py),
with the agent's environment, directory and agent.log. It runs the agent command
with <bash> (config.bash() of the 10km that launched it: bash on its PATH, else
/bin/bash; the agent's PATH may hold none) as its child, in the launcher's process
group (so the launcher's `alive` and `stop` see and reach both), and when the
agent exits writes
<session dir>/agent.json, atomically: {code, started_at, exited_at}, `code`
being the agent's exit status, 128 + n for signal n, as tenkm/termhost.py
records it. It writes nothing to agent.log, whose end usage.jsonl parses.

The launcher's stop sends SIGTERM to the whole group, so the agent gets it
directly; the wrapper waits for it, and sends it SIGKILL after <grace> seconds
(half of KILL_GRACE, before the launcher's own SIGKILL), so a stopped agent's
code is recorded too.

Run as a script, with only the standard library: it doesn't import tenkm.
"""
import json
import os
import signal
import subprocess
import sys
import time

STATUS = "agent.json"
AGENT_VAR = "TENKM_ONE_SHOT_AGENT"


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def save(directory, status):
    tmp = os.path.join(directory, STATUS + ".tmp")
    with open(tmp, "w") as f:
        json.dump(status, f)
    os.replace(tmp, os.path.join(directory, STATUS))


def code_of(returncode):
    """subprocess's returncode (-n for signal n) as a shell's exit code."""
    return 128 - returncode if returncode < 0 else returncode


def run(directory, command, grace, bash="bash"):
    status = {"code": None, "started_at": now(), "exited_at": None}
    stopping = []

    def on_term(signum, frame):
        if not stopping:
            stopping.append(time.monotonic())

    # A handler, not SIG_IGN: the agent gets the default action again when it execs.
    signal.signal(signal.SIGTERM, on_term)
    env = {k: v for k, v in os.environ.items() if k != AGENT_VAR}
    agent = subprocess.Popen([bash, "-c", command], env=env)
    status["agent_pid"] = agent.pid
    save(directory, status)
    killed = False
    while True:
        try:
            returncode = agent.wait(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            pass
        if stopping and not killed and time.monotonic() - stopping[0] >= grace:
            killed = True
            try:
                agent.kill()
            except OSError:
                pass
    status.update(code=code_of(returncode), exited_at=now())
    save(directory, status)
    return status["code"]


def main(argv):
    if len(argv) != 3 or not os.environ.get(AGENT_VAR):
        print(f"usage: {AGENT_VAR}=<command> agentexit.py <session dir> <grace> <bash>",
              file=sys.stderr)
        return 2
    code = run(argv[0], os.environ[AGENT_VAR], float(argv[1]), argv[2])
    return code if 0 <= code < 256 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
