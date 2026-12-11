"""10km: the loop's command-line entry point.

  10km create <dir> [--agent NAME] [--branch NAME]
                                  a new loop in <dir>, from this 10km checkout
  10km init                       create the database, or migrate a version 4 one;
                                  register the central repos
  10km kickoff [-- message]       set up the loop with OPERATOR_AGENT
  10km status [--json]            status report (--json: as JSON)
  10km version, 10km --version    the 10km version and the loop's code revision
  10km start                      start run-loop unless one runs; start or resume the loop
  10km pause [--now] [reason]     stop the loop; run-loop keeps running
  10km resume                     resume a stopped loop
  10km stop [--now]               stop the loop and run-loop
                                  (--now: also stop running agents and their gates)
  10km metrics [--cycle N] [--json]
                                  sessions, times, commits and usage per cycle and role
  10km dispatch                   one Dispatcher pass (refused in a session)
  10km schedule run <name>        run a schedule once, now: make it due and wake
                                  run-loop (msm schedule ...: the rest)
  10km config get KEY             a setting's effective value and where it comes from
  10km config set KEY VALUE       set it in <root>/.10km/config.json (operator)
  10km config unset KEY           remove it from config.json: back to its default
  10km config show                the settings agents get, NAME=value, shell-quoted
                                  (eval "$(10km config show)"); no commands
  10km config list                every setting, as `config get` shows it
                                  (KEY: BUDGET_TOTAL or budget.total)
  10km session start <username> [--no-agent] [-- message]
                                  start an operator session
  10km session start <username> --detach -- <message>
                                  start a one-shot session, its agent detached;
                                  prints the session name
  10km session start <username> --terminal [--cols N] [--rows N]
                                  start an interactive session, its agent detached on a
                                  terminal (terminal.log, terminal.in); prints the name
  10km session run <name> --terminal
                                  start an interactive session's exited agent again
  10km session stop <name>        stop an operator session's agent; the session stays
  10km session cancel <name>      end an operator session without merging it
                                  (keeps its branches; uncommitted changes are lost)
  10km session create <role> [username]
                                  create a session (prints JSON)
  10km session done <name>        mark a session done
  10km notify [--priority critical|default|passive] [--key K] [--] <title> [body]
  10km doctor [--fix]             check that the loop can run (--fix: what it safely can)
  10km launch-test [role] [--timeout SECONDS]
                                  launch a trivial agent outside the loop state
  10km mcp [--read-only]          serve the loop over MCP on stdin and stdout
  10km msm ...                    the state machine
"""
import json
import os
import subprocess
import sys

from . import (config, control, dispatch, doctor, gitutil, init, launchtest, metrics, msm,
               notify, opsessions, sessions, status)


def _session(argv, cfg):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 1
    verb, args = argv[0], argv[1:]
    if verb == "create":
        if not 1 <= len(args) <= 2:
            print(json.dumps({"code": msm.EINVAL,
                              "message": "usage: session create <role> [username]"}),
                  file=sys.stderr)
            return msm.EINVAL
        try:
            s = sessions.create(cfg, *args[:2])
        except sessions.SessionError as e:
            print(json.dumps({"code": e.code, "message": e.message}), file=sys.stderr)
            return e.code
        print(json.dumps(s))
        return 0
    if verb == "done":
        return msm.main(["session", "done", *args])
    if verb in ("stop", "cancel"):  # M80, M81
        if len(args) != 1:
            print(f"usage: 10km session {verb} <name>", file=sys.stderr)
            return 1
        try:
            return (opsessions.stop_agent if verb == "stop" else opsessions.cancel)(cfg, args[0])
        except (opsessions.OpError, msm.MSMError) as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
    if verb == "run":  # M94
        if len(args) != 2 or args[1] != "--terminal":
            print("usage: 10km session run <name> --terminal", file=sys.stderr)
            return 1
        try:
            return opsessions.restart_interactive(cfg, args[0])
        except (opsessions.OpError, msm.MSMError) as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
    if verb == "start" and "--terminal" in args:  # M90
        return _start_terminal(cfg, args)
    if verb == "start":
        message = []
        if "--" in args:
            i = args.index("--")
            args, message = args[:i], args[i + 1:]
        no_agent = "--no-agent" in args
        detach = "--detach" in args
        args = [a for a in args if a not in ("--no-agent", "--detach")]
        if len(args) != 1 or (no_agent and detach):
            print("usage: 10km session start <username> [--no-agent | --detach] [-- message]",
                  file=sys.stderr)
            return 1
        if detach:  # M86, M87
            try:
                return opsessions.start_one_shot(cfg, args[0], " ".join(message))
            except opsessions.OpError as e:
                print(f"{e.code}: {e.message}", file=sys.stderr)
                return e.code
        try:
            s = sessions.create(cfg, "operator", args[0])
        except sessions.SessionError as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
        print(f"Session {s['name']} in {s['working_directory']}")
        print(f"When finished: 10km session done {s['name']}")
        if no_agent:
            return 0
        loop = os.path.join(s["working_directory"], "loop")
        intro = opsessions.intro(s)
        if message:
            intro += f"\n\nThe operator's instructions: {' '.join(message)}"
        return run_operator_agent(cfg, loop, intro, session=s["name"], one_shot=bool(message))
    print(__doc__, file=sys.stderr)
    return 1


TERMINAL_USAGE = "usage: 10km session start <username> --terminal [--cols N] [--rows N]"


def _start_terminal(cfg, args):
    """`10km session start <username> --terminal [--cols N --rows N]` (M90)."""
    size = {"--cols": opsessions.DEFAULT_COLS, "--rows": opsessions.DEFAULT_ROWS}
    rest, i = [], 0
    while i < len(args):
        a = args[i]
        if a in size:
            if i + 1 == len(args) or not args[i + 1].isdigit():
                print(TERMINAL_USAGE, file=sys.stderr)
                return 1
            size[a] = int(args[i + 1])
            i += 2
            continue
        if a != "--terminal":
            rest.append(a)
        i += 1
    if len(rest) != 1 or rest[0].startswith("-"):
        print(TERMINAL_USAGE, file=sys.stderr)
        return 1
    try:
        return opsessions.start_interactive(cfg, rest[0], size["--cols"], size["--rows"])
    except opsessions.OpError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return e.code


def run_operator_agent(cfg, cwd, message="", session=None, one_shot=False):
    """Run OPERATOR_AGENT in cwd with FIRST_MESSAGE set to message (may be empty),
    with config.bash(): bash on this process's PATH, else /bin/bash (the agent's PATH,
    AGENT_PATH, may hold none).
    ONE_SHOT=1 asks for a non-interactive run."""
    env = opsessions.operator_env(cfg, session, message, one_shot)
    command = cfg.agent_command("operator")
    if not command:
        print("no agent command for the operator: `10km config set OPERATOR_AGENT <command>`",
              file=sys.stderr)
        return 1
    return subprocess.call([config.bash(), "-c", command], cwd=cwd, env=env)


def _kickoff(argv, cfg):
    """Kickoff: create the database if needed, register the central repos, then run
    the operator's agent in the central loop worktree, with no session."""
    message = []
    if "--" in argv:
        i = argv.index("--")
        argv, message = argv[:i], argv[i + 1:]
    if argv:
        print("usage: 10km kickoff [-- message]", file=sys.stderr)
        return 1
    try:
        print(json.dumps(init.run(cfg)))
    except msm.MSMError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return e.code
    except gitutil.BranchNotSet as e:  # kickoff sets up the repos: the agent can fix it
        print(f"warning: {e}", file=sys.stderr)
    except gitutil.GitError as e:
        print(e, file=sys.stderr)
        return 1
    loop = cfg.repo_path("loop")
    intro = (f"You are running the kickoff of a 10km loop, as the operator's agent, in the "
             f"central loop worktree {loop}. Read prompts/kickoff.md there and follow it.")
    if message:
        intro += f"\n\nThe operator's instructions: {' '.join(message)}"
    rc = run_operator_agent(cfg, loop, intro, one_shot=bool(message))
    if rc:
        return rc
    interactive = not message and sys.stdin.isatty() and sys.stdout.isatty()
    return control.offer_start(cfg, interactive)


NOTIFY_USAGE = "usage: 10km notify [--priority P] [--key K] [--] <title> [body]"


def _notify(argv, cfg):
    """`10km notify`: --help prints the usage and sends nothing; any other option it
    doesn't know is a usage error (exit 1), as is no title. `--` ends the options, for
    a title that starts with "-"."""
    priority, key, rest = "default", None, []
    i, options = 0, True
    while i < len(argv):
        arg = argv[i]
        if options and arg in ("-h", "--help"):
            print(NOTIFY_USAGE)
            return 0
        if options and arg in ("--priority", "--key") and i + 1 == len(argv):
            print(f"{arg} needs a value", file=sys.stderr)
            return 1
        if options and arg == "--priority":
            priority, i = argv[i + 1], i + 2
        elif options and arg == "--key":
            key, i = argv[i + 1], i + 2
        elif options and arg == "--":
            options, i = False, i + 1
        elif options and arg.startswith("-") and arg != "-":
            print(f"10km notify: unknown option {arg}\n{NOTIFY_USAGE}", file=sys.stderr)
            return 1
        else:
            rest.append(arg)
            i += 1
    if not rest:
        print(NOTIFY_USAGE, file=sys.stderr)
        return 1
    return 0 if notify.send(cfg, rest[0], " ".join(rest[1:]), priority, key) else 1


def _metrics(argv, cfg):
    as_json, cycle, i = False, None, 0
    while i < len(argv):
        if argv[i] == "--json":
            as_json, i = True, i + 1
        elif argv[i] == "--cycle" and i + 1 < len(argv) and argv[i + 1].isdigit():
            cycle, i = int(argv[i + 1]), i + 2
        else:
            print("usage: 10km metrics [--cycle N] [--json]", file=sys.stderr)
            return 1
    try:
        data = metrics.collect(cfg, cycle)
    except msm.MSMError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return e.code
    print(json.dumps(data, indent=1) if as_json else metrics.text(data))
    return 0


def _status(argv, cfg):
    """`10km status [--json]` (R10, R394)."""
    if argv not in ([], ["--json"]):
        print("usage: 10km status [--json]", file=sys.stderr)
        return 1
    try:
        data = status.collect(cfg)
    except msm.MSMError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return e.code
    if not argv:
        print(status.text(data))
    elif sys.stdout.isatty():  # for reading
        print(json.dumps(data, indent=1))
    else:  # for programs: compact (status.get's payload, M57)
        print(json.dumps(data, separators=(",", ":")))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    command, args = argv[0], argv[1:]
    if command in ("version", "--version"):  # R396: needs no loop
        if args:
            print(f"usage: 10km {command}", file=sys.stderr)
            return 1
        from . import version
        print(version.info()["text"])
        return 0
    if command == "msm":
        return msm.main(args)
    if command == "create":  # before loading any loop's config
        from . import create
        return create.main(args)
    cfg = config.load()
    if command == "init":
        try:
            print(json.dumps(init.run(cfg, migrate=True)))
        except msm.MSMError as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
        except gitutil.GitError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if command == "status":
        return _status(args, cfg)
    if command in ("start", "pause", "resume", "stop"):
        return control.main(cfg, command, args)
    if command == "metrics":
        return _metrics(args, cfg)
    if command == "dispatch":  # R384: acts for the operator, not for a session
        return dispatch.refused_in_session("dispatch") or dispatch.run_pass(cfg)
    if command == "schedule":  # R414
        if len(args) != 2 or args[0] != "run":
            print("usage: 10km schedule run <name>  (msm schedule create|get|list|update|"
                  "remove|due: the rest)", file=sys.stderr)
            return 1
        return control.schedule_run(cfg, args[1])
    if command == "config":
        from . import configcmd
        return configcmd.main(cfg, args)
    if command == "session":
        return _session(args, cfg)
    if command == "kickoff":
        return _kickoff(args, cfg)
    if command == "notify":
        return _notify(args, cfg)
    if command == "doctor":
        return doctor.main(cfg, args)
    if command == "launch-test":
        return launchtest.main(cfg, args)
    if command == "mcp":
        from . import mcp
        return mcp.main(cfg, args)
    print(f"unknown command {command}\n{__doc__}", file=sys.stderr)  # M6
    return 1


if __name__ == "__main__":
    sys.exit(main())
