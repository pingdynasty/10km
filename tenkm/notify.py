"""tenkm.notify: operator notifications.

Every command in NOTIFY_CMD (one per line) runs, with the bash on this process's
PATH (else /bin/bash), with TENKM_PRIORITY (critical, default or passive), TENKM_TITLE, TENKM_BODY
and TENKM_PROJECT set, in the environment of whoever notifies: the agent's, the
operator's (`10km notify`), the Dispatcher's. loop.env isn't sourced for them. With
no commands, the notification is appended to NOTIFICATIONS.md in the central loop
worktree (gitignored).

A notification with a key is sent once: later calls with the same key are skipped.
A failed send is not recorded, so the next call retries it. With several commands,
each command's success is recorded (as a hash of the command, never its text, which
may hold a secret), so a retry runs only the commands that failed.
"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

from . import config
from .locks import lock

PRIORITIES = ("critical", "default", "passive")


def _sent_path(cfg):
    return os.path.join(cfg.state_dir, "notices.json")


def _load(cfg):
    try:
        with open(_sent_path(cfg)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(cfg, sent):
    os.makedirs(cfg.state_dir, exist_ok=True)
    tmp = _sent_path(cfg) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sent, f, indent=1)
    os.replace(tmp, _sent_path(cfg))


def forget(cfg, prefix):
    """Forget keys starting with prefix, so their notifications can be sent again."""
    with lock(cfg, "notify"):
        sent = _load(cfg)
        kept = {k: v for k, v in sent.items() if not k.startswith(prefix)}
        if kept != sent:
            _save(cfg, kept)


def send(cfg, title, body="", priority="default", key=None):
    """Notify the operator. Returns True if sent (or already sent for this key)."""
    with lock(cfg, "notify"):
        return _send(cfg, title, body, priority, key)


def _digest(command):
    return hashlib.sha256(command.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _send(cfg, title, body, priority, key):
    if priority not in PRIORITIES:
        priority = "default"
    sent = _load(cfg)
    record = sent.get(key) if key else None
    if isinstance(record, str):  # sent through every command
        return True
    done = set(record.get("commands", [])) if isinstance(record, dict) else set()
    commands = cfg.lines("NOTIFY_CMD")
    ok = True
    if commands:
        env = {**os.environ, "TENKM_PRIORITY": priority, "TENKM_TITLE": title,
               "TENKM_BODY": body, "TENKM_PROJECT": cfg.project_name}
        for command in commands:
            digest = _digest(command)
            if digest in done:  # succeeded on an earlier call with this key
                continue
            try:  # bash from 10km's PATH: the environment's (AGENT_PATH) may lack it
                if subprocess.run([config.bash(), "-c", command], env=env).returncode == 0:
                    done.add(digest)
                else:
                    ok = False
            except OSError as e:  # never ran: a failed send, retried next call. Not
                # naming the command, which may hold a secret (a webhook).
                print(f"notify: a notification command did not start: {e}", file=sys.stderr)
                ok = False
    else:
        path = os.path.join(cfg.central, "loop", "NOTIFICATIONS.md")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with open(path, "a") as f:
                f.write(f"## {stamp} [{priority}] {title}\n\n{body}\n\n" if body
                        else f"## {stamp} [{priority}] {title}\n\n")
        except OSError:
            ok = False
    if key and ok:
        sent[key] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _save(cfg, sent)
    elif key and done:  # some commands succeeded: don't send through them again
        sent[key] = {"commands": sorted(done)}
        _save(cfg, sent)
    return ok
