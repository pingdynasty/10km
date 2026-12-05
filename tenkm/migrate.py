"""tenkm.migrate: `10km init`'s migration of a version 3 loop.db to version 4.

Version 4 numbers issues: an issue's id is `Loop.last_issue + 1` (R84, R409), where
version 3 gave it a uuid. Every other command refuses a version 3 database (R359);
only `10km init` runs this, once the release is merged: until then the Dispatcher
launches nothing on a version 3 database. In one IMMEDIATE transaction, refused while
an agent session (any role but operator) is active and its agent may still run (one
its launcher says has exited, or past its role's time-out, doesn't count), whether
or not the loop is stopped, it:

- backs up the database first, next to it, as `<name>.v3-<UTC time>.bak`;
- numbers the issues 1, 2, ... by `created_at`, ties by rowid, and sets
  `Loop.last_issue` to the last number;
- drops the loop's `empty_cycles` column, which version 4 doesn't keep;
- keeps every title, except that the Dispatcher's own budget escalations (no
  `assigner_session`, title `ESC<n>: Budget reached: ...` or `ESC<n>: Budget
  nearly reached: ...`) lose their `ESC<n>: `, so R375 and R376 find them;
- replaces each issue uuid with `issue<id>` in task instructions, issue
  descriptions and resolutions, and cycle reports;
- renames the keys of `.10km/notices.json` that name an issue uuid (e.g.
  `escalation-<uuid>`, `budget-reached-<uuid>`) to name its id;
- appends one action log line per issue, mapping its uuid to its id (R89).

The notices and the action log are written before the commit, under the lock, so a
rerun after a crash at any point gives the same result: the numbering is the same,
renamed keys hold no uuid any more, and action log lines already written aren't
written again. On a version 4 database it changes nothing.
"""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone

from . import launchers, msm, notify
from .locks import lock

FROM, TO = 3, 4
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
BUDGET_TITLE = re.compile(r"^ESC\d+: (?=Budget reached: |Budget nearly reached: )")
LOG_COMMAND = "issue migrate"


def table_sql(name):
    """msm.SCHEMA's CREATE TABLE statement for table `name`."""
    for statement in msm.SCHEMA.split(";"):
        if re.match(rf"\s*CREATE TABLE {name} \(", statement):
            return statement.strip()
    raise KeyError(name)


def holds_migration(cfg, session, now):
    """Whether an active agent session holds the migration: unless its launcher says
    its agent has exited, or it has run past its role's time-out. The Curator that
    merges this release ends on it, its last `msm` calls refused on version 3, its
    session left active; on version 3 nothing expires a session. The first pass
    after the migration expires both kinds (R155, R159)."""
    try:
        started = datetime.strptime(session["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
        if (now - started).total_seconds() > cfg.timeout(session["role"]):
            return False
    except (TypeError, ValueError):
        pass
    handle = session["handle"]
    launcher = launchers.for_handle(handle) if handle else None
    if launcher is None:
        return True
    try:
        return launcher.alive(cfg, handle) is not False
    except Exception:  # noqa: BLE001: can't tell, so it may run
        return True


def backup_path(db_path, now):
    base = f"{db_path}.v{FROM}-{now:%Y%m%dT%H%M%SZ}"
    path, n = base + ".bak", 1
    while os.path.exists(path):
        n += 1
        path = f"{base}-{n}.bak"
    return path


def renumber(text, ids):
    """`text` with each issue uuid in `ids` replaced by `issue<id>`; None stays None."""
    if not text:
        return text
    return UUID.sub(lambda m: f"issue{ids[m.group(0).lower()]}"
                    if m.group(0).lower() in ids else m.group(0), text)


def run(cfg, now=None):
    """Migrate cfg's database from version 3 to 4 if it is version 3. Returns None
    when there is nothing to migrate, else {"from", "to", "issues", "backup"}.
    MSMError (EPERM) while an agent session is active, or for another old version."""
    path = cfg.db
    if not os.path.exists(path):
        return None
    now = now or datetime.now(timezone.utc)
    # The notify lock first, then the database's: a notification being sent (which
    # holds the notify lock while its commands run) delays the migration, never the
    # loop's other writers.
    with lock(cfg, "notify"):
        db = msm.connect(path)
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                result = _migrate(cfg, db, path, now)
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()
    return result


def _migrate(cfg, db, path, now):
    if not db.execute("SELECT name FROM sqlite_master WHERE name = 'loop'").fetchone():
        return None
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version >= TO:
        return None
    if version != FROM:
        raise msm.MSMError(msm.EPERM, msm.older_version_message(version))
    active = [r["name"] for r in db.execute(
        "SELECT name, role, handle, started_at FROM sessions WHERE status = 'active' "
        "AND role != 'operator' AND closed = 0 ORDER BY name").fetchall()
              if holds_migration(cfg, r, datetime.now(timezone.utc))]
    if active:
        raise msm.MSMError(msm.EPERM, "can't migrate the database while agent sessions are "
                                      f"active ({', '.join(active)}): let them finish, or wait "
                                      "for their time-out, then run `10km init` again")
    backup = backup_path(path, now)
    reader, copy = sqlite3.connect(path, timeout=30), sqlite3.connect(backup)
    try:  # another connection: ours holds the write lock, readers still read
        reader.backup(copy)
    finally:
        copy.close()
        reader.close()

    rows = db.execute("SELECT rowid AS r, * FROM issues ORDER BY created_at, rowid").fetchall()
    ids = {row["id"].lower(): n for n, row in enumerate(rows, 1)}
    columns = [c for c in rows[0].keys() if c != "r"] if rows else []

    db.execute(table_sql("issues").replace("CREATE TABLE issues", "CREATE TABLE issues_v4", 1))
    for n, row in enumerate(rows, 1):
        values = dict(row)
        values.pop("r")
        values["id"] = n
        if values["assigner_session"] is None:
            values["title"] = BUDGET_TITLE.sub("", values["title"])
        values["description"] = renumber(values["description"], ids)
        values["resolution"] = renumber(values["resolution"], ids)
        db.execute(f"INSERT INTO issues_v4 ({', '.join(columns)}) VALUES "
                   f"({', '.join('?' for _ in columns)})", [values[c] for c in columns])
    db.execute("DROP TABLE issues")
    db.execute("ALTER TABLE issues_v4 RENAME TO issues")

    db.execute(table_sql("loop").replace("CREATE TABLE loop", "CREATE TABLE loop_v4", 1))
    kept = {r[1] for r in db.execute("PRAGMA table_info(loop_v4)")}
    loop_cols = [r[1] for r in db.execute("PRAGMA table_info(loop)") if r[1] in kept]
    db.execute(f"INSERT INTO loop_v4 ({', '.join(loop_cols)}, last_issue) "
               f"SELECT {', '.join(loop_cols)}, ? FROM loop", (len(rows),))
    db.execute("DROP TABLE loop")
    db.execute("ALTER TABLE loop_v4 RENAME TO loop")

    if ids:
        for table, key, column in (("tasks", "id", "instructions"), ("cycles", "id", "report")):
            for row in db.execute(f"SELECT {key}, {column} FROM {table} WHERE {column} IS NOT NULL"
                                  ).fetchall():
                text = renumber(row[column], ids)
                if text != row[column]:
                    db.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ?", (text, row[key]))
    db.execute(f"PRAGMA user_version = {TO}")

    rename_notices(cfg, ids)
    log_mapping(cfg, path, [(row["id"], n) for n, row in enumerate(rows, 1)], now)
    return {"from": FROM, "to": TO, "issues": len(rows), "backup": backup}


def rename_notices(cfg, ids):
    """Rename the notices.json keys that name an issue uuid to name its id. The
    caller holds the notify lock."""
    if not ids:
        return
    sent = notify._load(cfg)
    if not isinstance(sent, dict):
        return
    renamed = {}
    for key, value in sent.items():
        new = UUID.sub(lambda m: str(ids[m.group(0).lower()])
                       if m.group(0).lower() in ids else m.group(0), key)
        if new != key and new in sent:
            continue  # its new name is already there: keep that one
        renamed[new] = value
    if renamed != sent:
        notify._save(cfg, renamed)


def log_mapping(cfg, path, mapping, now):
    """R89: one action log line per issue, `{"command": "issue migrate", "uuid", "id"}`,
    unless a line for its uuid is there already (a rerun)."""
    if not mapping:
        return
    log = msm.action_log_path(path)
    done = set()
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                if LOG_COMMAND not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("command") == LOG_COMMAND:
                    done.add(entry.get("uuid"))
    except OSError:
        pass
    at = f"{now:%Y-%m-%dT%H:%M:%SZ}"
    session = os.environ.get("LOOP_SESSION") or None
    lines = [json.dumps({"at": at, "session": session, "command": LOG_COMMAND, "uuid": old,
                         "id": new}) for old, new in mapping if old not in done]
    if lines:
        os.makedirs(os.path.dirname(os.path.abspath(log)), exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))
