"""tenkm.migrate: `10km init`'s migration of a version 4 loop.db to version 5.

Version 5 has schedules (R414): the table `schedules`, with the built-in `auditor`
schedule; sessions gain `schedule` and `report` and kind `script`, and lose the
check on `role` (a prompt schedule's name is a role); issues lose the checks on
their roles; the loop's `last_audit` and the
table `audits` go. Every other command refuses a version 4 database (R359); only
`10km init` runs this, once the release is merged: until then the Dispatcher
launches nothing on a version 4 database. In one IMMEDIATE transaction, refused
while an agent session (any role but operator) is active and its agent may still
run (one its launcher says has exited, or past its role's time-out, doesn't count),
whether or not the loop is stopped, it:

- backs up the database first, next to it, as `<name>.v4-<UTC time>.bak`;
- rebuilds `loop`, `sessions` and `issues` with version 5's columns and checks
  (SQLite can't change a check), keeping every row; Auditor sessions get the
  schedule `auditor`;
- creates `schedules` and its `auditor` row from the loop's `AUDIT_TIME` and
  `AUDIT_TIMEZONE` (a daily cron time in that zone; UTC is no zone) and
  `AUDIT_CYCLES_LIMIT` (`@cycles N`), as config.json has them, else as 10km's
  defaults had them (07:00, UTC, 0). With neither trigger, the schedule keeps the
  daily 07:00 and is disabled. Its last run is the newest Auditor session, and it
  is next due at its first time after that run started (after now, without one);
  Auditor sessions get the cycle planned last before they started;
- moves each audit onto the Auditor session that was active when the audit was
  created (started at or before it, not ended before it) as its report, else onto
  the newest Auditor session started before it; several on one session are joined.
  An audit with no Auditor session before it is dropped (the backup keeps it);
- drops `audits`.

After the commit it removes `AUDIT_TIME`, `AUDIT_TIMEZONE` and `AUDIT_CYCLES_LIMIT`
from config.json and renames `AUDITOR_AGENT` and `AUDITOR_TIMEOUT` to
`SCHEDULE_AGENT` and `SCHEDULE_TIMEOUT`, under its lock; if that fails, the result says so, and
`10km config unset` removes them. On a version 5 database it changes nothing but
that removal, in case a crash came between the commit and it. Settings are read
from config.json only: the environment sets none (R14).
"""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone

from . import config, cron, launchers, msm
from .locks import lock

FROM, TO = 4, 5
OLD_SETTINGS = ("AUDIT_TIME", "AUDIT_TIMEZONE", "AUDIT_CYCLES_LIMIT")
RENAMED = {"AUDITOR_AGENT": "SCHEDULE_AGENT", "AUDITOR_TIMEOUT": "SCHEDULE_TIMEOUT"}
OLD_DEFAULTS = {"AUDIT_TIME": "07:00", "AUDIT_TIMEZONE": "UTC", "AUDIT_CYCLES_LIMIT": "0"}
HHMM = re.compile(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$")


def table_sql(name):
    """msm.SCHEMA's CREATE TABLE statement for table `name`."""
    for statement in msm.SCHEMA.split(";"):
        if re.match(rf"\s*CREATE TABLE {name} \(", statement):
            return statement.strip()
    raise KeyError(name)


def holds_migration(cfg, session, now):
    """Whether an active agent session holds the migration: unless its launcher says
    its agent has exited, or it has run past its role's time-out. The Curator that
    merges this release ends on it, its last `msm` calls refused on version 4, its
    session left active; on version 4 nothing expires a session. The first pass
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


def old_settings(cfg):
    """The AUDIT_* settings as the loop had them: config.json's, else the old
    defaults."""
    stored, _ = config.read_store_file(cfg.root)
    return {k: stored.get(k, OLD_DEFAULTS[k]) for k in OLD_SETTINGS}


def auditor_times(settings):
    """(times, timezone, enabled, notes) for the auditor schedule from the AUDIT_*
    settings."""
    notes, times, enabled = [], [], True
    at = (settings["AUDIT_TIME"] or "").strip()
    zone = (settings["AUDIT_TIMEZONE"] or "").strip() or None
    if at:
        m = HHMM.match(at)
        if m:
            times.append(f"{int(m.group(2))} {int(m.group(1))} * * *")
        else:
            notes.append(f"AUDIT_TIME {at!r} is not HH:MM: the daily 07:00 is used")
            times.append("0 7 * * *")
    limit = (settings["AUDIT_CYCLES_LIMIT"] or "").strip()
    if limit.isdigit() and int(limit) > 0:
        times.append(f"@cycles {int(limit)}")
    elif limit not in ("", "0"):
        notes.append(f"AUDIT_CYCLES_LIMIT {limit!r} is not a number: no @cycles")
    if zone in ("UTC", "Etc/UTC"):
        zone = None
    try:
        cron.check_timezone(zone)
    except ValueError:
        notes.append(f"AUDIT_TIMEZONE {zone!r} is unknown: UTC is used")
        zone = None
    if not times:
        times, enabled = ["0 7 * * *"], False
        notes.append("no audit trigger was set: the auditor schedule is disabled")
    return times, zone, enabled, notes


def run(cfg, now=None):
    """Migrate cfg's database from version 4 to 5 if it is version 4. Returns None
    when there is nothing to migrate, else {"from", "to", "reports", "dropped",
    "schedule", "backup", "notes"}. MSMError (EPERM) while an agent session is
    active, or for another old version."""
    path = cfg.db
    if not os.path.exists(path):
        return None
    now = now or datetime.now(timezone.utc)
    settings = old_settings(cfg)
    if _version(path) >= TO:  # done; a crash may have left the settings
        try:
            remove_settings(cfg)
        except (OSError, ValueError):
            pass
        return None
    db = msm.connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            result = _migrate(cfg, db, path, now, settings)
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")
    finally:
        db.close()
    if result is not None:
        try:
            remove_settings(cfg)
        except (OSError, ValueError) as e:
            result["notes"].append(f"{', '.join(OLD_SETTINGS)} not removed from config.json, "
                                   f"and {', '.join(RENAMED)} not renamed to "
                                   f"{', '.join(RENAMED.values())} ({e}): remove them with "
                                   "`10km config unset`, and set the new names with "
                                   "`10km config set`")
    return result


def _version(path):
    db = sqlite3.connect(path, timeout=30)
    try:
        if not db.execute("SELECT name FROM sqlite_master WHERE name = 'loop'").fetchone():
            return 0
        return db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


def _copy(db, name, extra=None):
    """Rebuild table `name` as msm.SCHEMA has it, keeping the columns both have and
    filling `extra` {column: SQL expression}."""
    extra = extra or {}
    db.execute(table_sql(name).replace(f"CREATE TABLE {name}", f"CREATE TABLE {name}_v{TO}", 1))
    new = {r[1] for r in db.execute(f"PRAGMA table_info({name}_v{TO})")}
    kept = [r[1] for r in db.execute(f"PRAGMA table_info({name})") if r[1] in new
            and r[1] not in extra]
    cols = kept + list(extra)
    db.execute(f"INSERT INTO {name}_v{TO} ({', '.join(cols)}) "
               f"SELECT {', '.join(kept + list(extra.values()))} FROM {name}")
    db.execute(f"DROP TABLE {name}")
    db.execute(f"ALTER TABLE {name}_v{TO} RENAME TO {name}")


def _migrate(cfg, db, path, now, settings):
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

    _copy(db, "loop")
    _copy(db, "sessions", {"schedule": "CASE WHEN role = 'auditor' THEN 'auditor' END"})
    _copy(db, "issues")

    auditors = db.execute("SELECT name, started_at, ended_at FROM sessions WHERE role = 'auditor' "
                          "ORDER BY started_at, rowid").fetchall()
    reports, dropped = {}, 0
    for a in db.execute("SELECT * FROM audits ORDER BY created_at, id").fetchall():
        at = a["created_at"]
        before = [s for s in auditors if s["started_at"] <= at]
        during = [s for s in before if s["ended_at"] is None or s["ended_at"] >= at]
        target = (during or before or [None])[-1]
        if target is None:
            dropped += 1
            continue
        try:
            period = json.loads(a["period"])
            span = f" ({period['from']} to {period['to']})"
        except (ValueError, TypeError, KeyError):
            span = ""
        reports.setdefault(target["name"], []).append(f"Audit {a['id']}{span}\n\n{a['summary']}")
    for name, texts in reports.items():
        db.execute("UPDATE sessions SET report = ? WHERE name = ?", ("\n\n".join(texts), name))
    db.execute("DROP TABLE audits")

    db.execute(table_sql("schedules"))
    times, zone, enabled, notes = auditor_times(settings)
    t = cron.iso(now)
    last = auditors[-1] if auditors else None
    # R417: a run's session has the loop's cycle when it ran; for the Auditor sessions
    # of version 4, the newest cycle planned at or before their start.
    db.execute("UPDATE sessions SET cycle = (SELECT COALESCE(MAX(c.id), 0) FROM cycles c "
               "WHERE c.planned_at <= sessions.started_at) WHERE role = 'auditor' AND cycle IS NULL")
    after = cron.parse_iso(last["started_at"]) if last is not None else now
    due = cron.next_time(times, zone, after)
    db.execute("INSERT INTO schedules (name, times, timezone, run, timeout, enabled, due_at, "
               "last_session, created_at) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)",
               (msm.AUDITOR, json.dumps(times), zone, msm.AUDITOR_DEFAULT["run"], int(enabled),
                cron.iso(due), last["name"] if last is not None else None, t))
    db.execute(f"PRAGMA user_version = {TO}")
    return {"from": FROM, "to": TO, "reports": sum(len(v) for v in reports.values()),
            "dropped": dropped, "backup": backup, "notes": notes,
            "schedule": {"times": times, "timezone": zone, "enabled": enabled,
                         "due_at": cron.iso(due)}}


def remove_settings(cfg):
    """Remove the AUDIT_* settings from config.json and rename AUDITOR_AGENT and
    AUDITOR_TIMEOUT to SCHEDULE_AGENT and SCHEDULE_TIMEOUT (unless those are set),
    under its lock, atomically."""
    from . import configcmd
    with lock(cfg, "config"):
        stored, error = config.read_store_file(cfg.root)
        if error or not any(k in stored for k in OLD_SETTINGS + tuple(RENAMED)):
            return
        out = {}
        for k, v in stored.items():
            if k in OLD_SETTINGS:
                continue
            if k in RENAMED:
                if RENAMED[k] not in stored:
                    out[RENAMED[k]] = v
                continue
            out[k] = v
        configcmd._write(cfg, out)
