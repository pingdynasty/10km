"""tenkm.presets: agent commands for the harnesses 10km knows (R153).

Agent commands are this host's settings: they go in host.env. There is no
default: with none set, launches fail and say so.

LOOP_AGENT runs every role, with SESSION, PROMPT_FILE and FIRST_MESSAGE set; it
must run without asking. Usage figures reach USAGE_LOG only from harnesses that
print them: Claude Code with --output-format json, kiro-cli with
--output-format stream-json. OPERATOR_AGENT runs kickoff and operator sessions,
interactively, or without asking when ONE_SHOT=1. Both run with the harness's
permission checks off, as LOOP_AGENT does (M79); 10km adds no limits of its own.
PERMISSION_FLAGS names each preset's flag (None: pi asks none; codex unknown).
"""

PRESETS = {
    "claude": {
        "LOOP_AGENT": 'claude --no-session-persistence --dangerously-skip-permissions '
                      '--output-format json -n "$SESSION" -p "$FIRST_MESSAGE"',
        "OPERATOR_AGENT": 'claude --dangerously-skip-permissions ${SESSION:+-n "$SESSION"} '
                          '${ONE_SHOT:+-p} ${FIRST_MESSAGE:+"$FIRST_MESSAGE"}',
    },
    "kiro": {
        "LOOP_AGENT": 'kiro-cli chat --no-interactive --output-format stream-json '
                      '--trust-all-tools "$FIRST_MESSAGE"',
        "OPERATOR_AGENT": 'kiro-cli chat --trust-all-tools ${ONE_SHOT:+--no-interactive} '
                          '${FIRST_MESSAGE:+"$FIRST_MESSAGE"}',
    },
    # codex: its LOOP_AGENT has no permission flag and codex isn't on this host to check
    # one in --help, so OPERATOR_AGENT doesn't turn its checks off yet (M79).
    "codex": {
        "LOOP_AGENT": 'codex exec "$FIRST_MESSAGE"',
        "OPERATOR_AGENT": 'codex ${ONE_SHOT:+exec} ${FIRST_MESSAGE:+"$FIRST_MESSAGE"}',
    },
    "pi": {  # pi asks no permissions
        "LOOP_AGENT": 'pi --no-session -n "$SESSION" -p "$FIRST_MESSAGE"',
        "OPERATOR_AGENT": 'pi ${SESSION:+-n "$SESSION"} ${ONE_SHOT:+-p} '
                          '${FIRST_MESSAGE:+"$FIRST_MESSAGE"}',
    },
    "hermes": {
        "LOOP_AGENT": 'hermes chat --oneshot --quiet --yolo -q "$FIRST_MESSAGE"',
        "OPERATOR_AGENT": 'hermes chat --yolo ${ONE_SHOT:+--oneshot --quiet} '
                          '${FIRST_MESSAGE:+-q "$FIRST_MESSAGE"}',
    },
}

# M79: the flag turning a harness's permission checks off, in every command of its preset.
PERMISSION_FLAGS = {"claude": "--dangerously-skip-permissions", "kiro": "--trust-all-tools",
                    "codex": None, "pi": None, "hermes": "--yolo"}


def command(name, setting):
    """A preset's command for LOOP_AGENT or OPERATOR_AGENT."""
    return PRESETS[name][setting]


def host_env_lines(name):
    """host.env lines setting a preset's commands, unless the environment does."""
    lines = [f"# Agent commands: the {name} preset."]
    for setting, cmd in PRESETS[name].items():
        assert "'" not in cmd
        lines.append(f"[ -n \"${{{setting}+x}}\" ] || {setting}='{cmd}'")
    return lines
