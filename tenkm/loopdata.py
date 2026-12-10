"""Read-only access to one loop's state, behind the MCP read tools.

Reads loop.db (read-only, M35), usage.jsonl (incrementally, M68), dispatch.json,
session agent.logs and the central/ repos; never writes to the loop. Each method
of `LoopData` returns exactly what the same-named mtv 0.1 `mtv/data.py` method
returns for the same loop (M41); `read_tools()` turns them into tool
definitions for `10km mcp`.

Standard library only (M108).
"""
import base64
import math
import json
import os
import platform
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from datetime import datetime

from .mcptools import ToolError
from .mcpwrite import run_script
from .usage import kiro_figures

LOOP_COLS = 'id, current_cycle, phase, stopped, reason, updated_at'  # 0.1's but empty_cycles, last_audit (M41)
ISSUE_SHORT = ('id, type, title, assigner_session, assigner_role, assignee_role, severity, status, '
               'created_at, answered_at, resolved_at')
TASK_SHORT = 'id, seq, cycle, shortname, branch, session, status, created_at, started_at, done_at, curated_at'
CYCLE_SHORT = 'id, status, planner_session, planned_at, headline, curator_session, curated_at'
LIST_CAP = 20                 # loop.live's backlog list, as mtv 0.1
# M112: the caps below reduce larger values; they don't refuse them.
MAX_PAGE = 500                # largest page of cycles.list and issues.list, as mtv 0.1
MAX_SPANS = 3000              # largest sessions.timeline limit (mtv 0.1's fixed cap)
MAX_TAIL = 2_000_000          # largest sessions.log tail_bytes (mtv 0.1's fixed tail)
HOUR_DEFAULT = 7 * 86400      # M53: metrics.buckets by=hour defaults to the last 7 days
STATUS_TIMEOUT = 120          # M56: status.report's time-out, as writes'
STATUS_JSON_CAP = 4 * 1024 * 1024  # M114: status.get's stdout, far above any report (R394)
REPO_CACHE_SECS = 30
GIT_TIMEOUT = 30              # sessions.worktrees' and sessions.get's git calls, each
MAX_COMMITS = 1000            # largest sessions.worktrees max_commits
MAX_FILES = 5000              # largest sessions.worktrees max_files
MAX_TERMINAL = 1 << 20        # largest sessions.terminal_read max_bytes (1 MB: the console's replay)
TERMINAL_DEFAULT = 8192       # M97: sessions.terminal_read's default max_bytes (about 11 KB of base64, M57)
GATES_READ = 4 << 20          # M120: the end of gates.jsonl read for gates.failures
GATES_LIMIT, MAX_GATES = 20, 200   # M120: gates.failures' default and largest limit
GATE_TAIL, MAX_GATE_TAIL = 400, 65536  # M120: its default and largest tail_bytes per run (M57)
HOST_CMD_TIMEOUT = 2          # M121: seconds for each of host.stats' sysctl and vm_stat
OPERATOR_PREFIX = 'operator-'  # msm's operator session names: operator-<user>-<suffix>
# loop.db PRAGMA user_version values understood: schedules (R414; 4: numbered issues, R409; 3:
# closed sessions, H9).
SCHEMA_VERSIONS = (5,)
# A session's fields in tool output: its loop.db row without agent_log (H1).
SESSION_COLS = ('name, role, cycle, status, handle, working_directory, kind, started_at, ended_at, closed, '
                'cost_usd, credits')
MAX_SEARCH = 1000             # largest sessions.search limit (M112)
SEARCH_DEFAULT = 20           # M42, M57: a page of rows with usage stays under 16 KB
DOCS = ('GOALS', 'PLAN', 'LEARNINGS')
# M73: mtv 0.1's page rule (static/index.html), /^Imported from project history/i; JS's
# non-unicode /i never matches non-ASCII to ASCII, hence re.A.
IMPORTED_HEADLINE = re.compile(r'Imported from project history', re.I | re.A)
BUCKETS = ('cycle', 'hour', 'day', 'month')
KINDS = ('one_shot', 'interactive')   # M85: operator session kinds
MAX_RECORD = 64 * 1024        # largest agent.json or terminal.json read (M110)
TENKM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bin', '10km')


class LoopUnavailable(ToolError):
    """The loop's database can't be read; the message says why, in plain words (M20, M36)."""


def ts(s):
    """ISO-8601 (with Z or offset) to epoch seconds, or None."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def readf(p, default=''):
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return default


def imported(cycle):
    """M73: a cycle imported from project history: its headline starts 'Imported from project
    history' (any case) and it has no Planner session. 10km's addition to 0.1's shapes (M41)."""
    return bool(IMPORTED_HEADLINE.match(cycle.get('headline') or '')) and not cycle.get('planner_session')


def alive(handle, wd=None):
    """True/False for a local process handle; None when it can't be known.

    M72: no working directory on this host means the pid can't be trusted. The
    process launcher decides, by `ps` (pid and start time); nothing is signalled.
    """
    if wd and not os.path.isdir(wd):
        return None
    if not (handle or '').startswith('process:'):
        return None
    from .launchers import process
    return process.alive(None, handle)


def _json_file(path, limit=MAX_RECORD):
    """A small JSON object from a file in the loop (untrusted): {} when missing, not a
    regular file, a symbolic link, larger than limit or not a JSON object."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0))
    except OSError:
        return {}
    try:
        with os.fdopen(fd, 'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return {}
            raw = f.read(limit + 1)
    except OSError:
        return {}
    if len(raw) > limit:
        return {}
    try:
        value = json.loads(raw.decode('utf-8'))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def exit_code(s):
    """M110: an operator session's agent's last exit code, from its directory: terminal.json's
    code for an interactive session, agent.json's for a one-shot one; None while the agent
    runs, before it has run, or when unknown (no directory, no file, not an integer)."""
    wd = s.get('working_directory') if s else None
    if not wd:
        return None
    status = {'interactive': 'terminal.json', 'one_shot': 'agent.json'}.get(s.get('kind'))
    return _int(_json_file(os.path.join(wd, status)).get('code')) if status else None


def _user(name):
    """The user of an operator session, from its msm name operator-<user>-<suffix>."""
    return name[len(OPERATOR_PREFIX):].rsplit('-', 1)[0] if name.startswith(OPERATOR_PREFIX) else None


class Usage:
    """usage.jsonl, read incrementally from a remembered offset, rows kept in memory (M68)."""
    KEYS = ('cycle', 'role', 'session', 'recorded_at', 'duration_ms', 'num_turns', 'input_tokens', 'output_tokens',
            'cache_read_input_tokens', 'cache_creation_input_tokens', 'total_cost_usd', 'credits', 'harness')

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.pos = 0
        self.ino = None
        self.rows = []
        self.by_session = {}

    def refresh(self):
        with self.lock:
            try:
                st = os.stat(self.path)
            except OSError:
                return
            if st.st_ino != self.ino or st.st_size < self.pos:   # M68: replaced or truncated
                self.pos, self.ino, self.rows, self.by_session = 0, st.st_ino, [], {}
            if st.st_size == self.pos:
                return
            with open(self.path, 'rb') as f:
                f.seek(self.pos)
                data = f.read()
            end = data.rfind(b'\n') + 1          # M68: whole lines only; a partial last line waits
            self.pos += end
            for line in data[:end].splitlines():
                try:
                    u = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(u, dict):
                    continue
                r = {k: u.get(k) for k in self.KEYS}
                for k in ('total_cost_usd', 'credits', 'duration_ms'):   # M69: credits kept apart from dollars
                    if not isinstance(r[k], (int, float)) or isinstance(r[k], bool):
                        r[k] = None
                h = r.get('harness') or ''
                if not re.fullmatch(r'[A-Za-z0-9._-]+', str(h)):   # M70: older loops logged e.g. 'VAR=value'
                    r['harness'] = 'unknown'
                r['session'] = str(r['session'] or '')
                r['t'] = ts(r['recorded_at'])
                self.rows.append(r)
                self.by_session.setdefault(r['session'], []).append(r)

    def total(self):
        return sum(r['total_cost_usd'] or 0 for r in self.rows)

    def credits(self):
        return sum(r['credits'] or 0 for r in self.rows)


def _git(repo, *a):
    try:
        return subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def _gitout(repo, *a):
    """git's stdout in repo, unstripped (porcelain lines start with a space), or None
    if it fails. Read-only: --no-optional-locks keeps `git status` from refreshing
    the index."""
    try:
        p = subprocess.run(['git', '--no-optional-locks', '-C', repo, *a], capture_output=True,
                           encoding='utf-8', errors='replace', timeout=GIT_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def _diffstat(numstat, max_files):
    """`git diff --numstat` as {files, insertions, deletions, rows, truncated}: rows
    [{path, insertions, deletions}] (null counts for binary files), at most max_files."""
    rows = []
    for line in numstat.splitlines():
        parts = line.split('\t', 2)
        if len(parts) == 3:
            ins, dels, path = parts
            rows.append({'path': path, 'insertions': int(ins) if ins.isdigit() else None,
                         'deletions': int(dels) if dels.isdigit() else None})
    return {'files': len(rows), 'insertions': sum(r['insertions'] or 0 for r in rows),
            'deletions': sum(r['deletions'] or 0 for r in rows), 'rows': rows[:max_files],
            'truncated': len(rows) > max_files}


class LoopData:
    """One loop's state, read-only. Thread-safe: tool calls run on their own threads (M26).

    `root` is the loop root; `tenkm` the 10km entry point status.report runs
    (default: this checkout's bin/10km).
    """

    def __init__(self, root, name=None, tenkm=None, status_timeout=STATUS_TIMEOUT):
        self.root = os.path.abspath(root)
        self.name = name or os.path.basename(self.root)
        self.id = self.name
        self.dot = os.path.join(self.root, '.10km')
        self.db = os.path.join(self.dot, 'loop.db')
        self.usage = Usage(os.path.join(self.dot, 'usage.jsonl'))
        self.tenkm = tenkm or TENKM
        self.status_timeout = status_timeout
        self._repo_cache = {'t': 0, 'v': []}
        self._repo_lock = threading.Lock()
        self.cfg = None  # tenkm Config (operator sessions' repos and curated branches); see config

    # ------------------------------------------------------------ database
    def check_db(self):
        """LoopUnavailable when the loop has no database (M76)."""
        if not os.path.exists(self.db):
            raise LoopUnavailable(f'No loop database at {self.db}: has this loop run?')

    def connect(self, any_version=False):
        """A read-only connection to loop.db (M35), or LoopUnavailable saying why (M36, M76),
        including for a database of another schema version (H9; loop.schema reads any)."""
        self.check_db()
        con = None
        try:
            con = sqlite3.connect(f'file:{self.db}?mode=ro', uri=True, timeout=5)
            con.execute('select 1 from loop')
        except sqlite3.OperationalError as e:
            if con is not None:
                con.close()
            # M36: in WAL mode a reader must create the -shm file beside the database.
            if 'unable to open' in str(e) or 'readonly' in str(e):
                shm = self.db + '-shm'
                if not os.path.exists(shm) and not os.access(self.dot, os.W_OK):
                    raise LoopUnavailable(
                        f"Can't read loop.db: it is in WAL mode, and SQLite can't create {shm} because "
                        f"{self.dot} is not writable. Run as the loop's user or group, or mount the "
                        f"volume read-write.")
            if 'no such table' in str(e):
                raise LoopUnavailable(f'{self.db} has no loop table: is this a 10km loop?')
            raise LoopUnavailable(f"Can't read loop.db: {e}")
        con.row_factory = sqlite3.Row
        if not any_version:
            v = con.execute('pragma user_version').fetchone()[0]
            if v not in SCHEMA_VERSIONS:
                con.close()
                raise LoopUnavailable(f'{self.db} is schema version {v}; this 10km reads version '
                                      f'{SCHEMA_VERSIONS[-1]}. Read the loop with the 10km and mtv it '
                                      'was created with.')
        return con

    def q(self, sql, a=()):
        con = self.connect()
        try:
            return [dict(r) for r in con.execute(sql, a)]
        except sqlite3.Error as e:
            raise LoopUnavailable(f"Can't read loop.db: {e}")
        finally:
            con.close()

    def q1(self, sql, a=()):
        r = self.q(sql, a)
        return r[0] if r else None

    def schema(self):
        """(user_version, supported, missing columns per table), as mtv 0.1 (M44)."""
        con = self.connect(any_version=True)
        try:
            v = con.execute('pragma user_version').fetchone()[0]
            want = {
                'loop': ['current_cycle', 'phase', 'stopped'], 'sessions': ['name', 'role', 'status'],
                'cycles': ['id', 'status', 'headline'], 'tasks': ['id', 'cycle', 'status'],
                'issues': ['id', 'type', 'status'], 'schedules': ['name', 'times', 'prompt'],
            }
            missing = {}
            for t, cols in want.items():
                have = {r[1] for r in con.execute(f'pragma table_info("{t}")')}
                miss = [c for c in cols if c not in have] if have else ['(table)']
                if miss:
                    missing[t] = miss
            return v, v in SCHEMA_VERSIONS, missing
        finally:
            con.close()

    # ------------------------------------------------------------ repos
    def repos(self, max_age=REPO_CACHE_SECS):
        """Each central/ repo's state, as mtv 0.1 (M55); cached for max_age seconds."""
        with self._repo_lock:
            if time.time() - self._repo_cache['t'] < max_age:
                return self._repo_cache['v']
            c = os.path.join(self.root, 'central')
            out = []
            for n in sorted(os.listdir(c)) if os.path.isdir(c) else []:
                p = os.path.join(c, n)
                if not os.path.exists(os.path.join(p, '.git')):
                    continue
                h = _git(p, 'log', '-1', '--format=%h%x09%ct%x09%s')
                h, t, s = (h.split('\t') + ['', '', ''])[:3]
                dirty = len([line for line in _git(p, 'status', '--porcelain').splitlines() if line.strip()])
                ahead = behind = 0
                ab = _git(p, 'rev-list', '--left-right', '--count', '@{upstream}...HEAD')
                if ab:
                    try:
                        behind, ahead = (int(x) for x in ab.split())
                    except ValueError:
                        pass
                out.append({'name': n, 'branch': _git(p, 'rev-parse', '--abbrev-ref', 'HEAD'), 'commit': h,
                            'when': int(t) if t.isdigit() else None, 'message': s,
                            'dirty': dirty, 'ahead': ahead, 'behind': behind})
            self._repo_cache.update(t=time.time(), v=out)
            return out

    # ------------------------------------------------------------ views
    @staticmethod
    def _row(s):
        """A session row as tools return it: closed as a boolean, alive for open ones (a done
        session's agent may still run: it marks the session done, then reports)."""
        if s is None:
            return None
        s['closed'] = bool(s.get('closed'))
        s['alive'] = None if s['closed'] else alive(s.get('handle'), s.get('working_directory'))
        return s

    def _sessions(self):
        """The open sessions (H7): closed ones are history, read with sessions.search."""
        return [self._row(s) for s in self.q(f'select {SESSION_COLS} from sessions where closed = 0 '
                                             'order by started_at')]

    def last_session_at(self, sessions):
        """When a session last ended, from loop.db and usage.jsonl (None if never)."""
        last = (self.q1('select max(ended_at) t from sessions') or {}).get('t')
        ends = [r['t'] for r in self.usage.rows if r['t']] + [ts(last)]
        ends = [e for e in ends if e]
        return max(ends) if ends else None

    def first_session_at(self, sessions):
        """When the loop's first session started, from usage.jsonl and loop.db (None if none)."""
        first = (self.q1('select min(started_at) t from sessions') or {}).get('t')
        starts = [r['t'] - (r['duration_ms'] or 0) / 1000 for r in self.usage.rows if r['t']] + [ts(first)]
        starts = [t for t in starts if t]
        return min(starts) if starts else None

    def first_at(self):
        """When the project started: the first cycle's planned_at, else the first usage record."""
        t = ts((self.q1('select min(planned_at) t from cycles') or {}).get('t'))
        if t:
            return t
        u = [r['t'] for r in self.usage.rows if r['t']]
        return min(u) if u else None

    def dispatch(self):
        """dispatch.json as an object; {} when it is missing, unreadable or not an object."""
        try:
            d = json.loads(readf(os.path.join(self.dot, 'dispatch.json'), '{}') or '{}')
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {}

    def live(self):
        """The live summary of the loop, as mtv 0.1's Loop.live() (M43)."""
        self.usage.refresh()
        loop = self.q1(f'select {LOOP_COLS} from loop') or {}
        cur = loop.get('current_cycle')
        sessions = self._sessions()
        counts = {f"{r['type']}:{r['status']}": r['n']
                  for r in self.q('select type, status, count(*) n from issues group by 1, 2')}
        tstat = {r['status']: r['n'] for r in self.q('select status, count(*) n from tasks group by 1')}
        U = self.usage.rows
        return {
            'id': self.id, 'root': self.root, 'name': self.name,
            'loop': loop,
            'dispatch': self.dispatch(),
            'cycle': (self.q1(f'select {CYCLE_SHORT} from cycles where id = ?', (cur,))
                      or self.q1(f'select {CYCLE_SHORT} from cycles order by id desc limit 1')),
            'cycle_tasks': self.q(f'select {TASK_SHORT} from tasks where cycle = '
                                  '(select coalesce(?, max(id)) from cycles) order by seq', (cur,)),
            'sessions': sessions,
            'escalations': self.q(f"select {ISSUE_SHORT}, substr(description, 1, 600) description from issues "
                                  "where type = 'escalation' and status = 'open' "
                                  "order by case severity when 'blocking' then 0 when 'high' then 1 else 2 end, "
                                  "created_at, id"),
            'backlog': self.q(f"select {ISSUE_SHORT} from issues where type = 'backlog' and status = 'open' "
                              "order by created_at desc, id desc limit ?", (LIST_CAP,)),
            'schedules': [dict(r, enabled=bool(r['enabled'])) for r in self.q(           # M115
                'select s.name, s.enabled, s.due_at, s.last_session, x.started_at last_started_at, '
                'x.ended_at last_ended_at, x.status last_status '
                'from schedules s left join sessions x on x.name = s.last_session order by s.name')],
            'counts': {
                'cycles': (self.q1('select count(*) n from cycles') or {}).get('n', 0),
                'tasks': sum(tstat.values()), 'task_status': tstat,
                'issues': sum(counts.values()), 'issue_status': counts,
                'backlog_open': counts.get('backlog:open', 0),
                'sessions': (self.q1('select count(*) n from sessions') or {}).get('n', 0),   # M43
                'usage_sessions': len(U), 'cost': round(self.usage.total(), 4),
                'credits': round(self.usage.credits(), 2),     # M69: never added to cost
                'cycle_cost': round(sum(r['total_cost_usd'] or 0 for r in U if r['cycle'] == cur), 4),
            },
            'last_session_at': self.last_session_at(sessions),
            'first_at': self.first_at(),
            'first_session_at': self.first_session_at(sessions),
            'repos': self.repos(),
            'launch_backoff': self.launch_backoff(),                                         # M118
        }

    def launch_backoff(self):
        """M118: the roles with strikes in a row, as the Dispatcher counts them (R401)."""
        from .dispatch import backoff_state  # the Dispatcher's own computation, read-only here
        con = self.connect()
        try:
            return backoff_state(self.config, con)
        except sqlite3.Error as e:
            raise LoopUnavailable(f"Can't read loop.db: {e}")
        finally:
            con.close()

    @staticmethod
    def _page(a, default=LIST_CAP):
        try:
            off = max(0, int(a.get('offset') or 0))
            lim = min(MAX_PAGE, max(1, int(a.get('limit') or default)))
        except (TypeError, ValueError):
            off, lim = 0, default
        return off, lim

    def cycles_page(self, a):
        """One page of cycles, newest first (M45); `q` a case-insensitive substring (M48)."""
        off, lim = self._page(a)
        where, args = [], []
        if a.get('q'):
            where.append('(headline like ? or report like ?)')
            args += ['%' + a['q'] + '%'] * 2
        w = (' where ' + ' and '.join(where)) if where else ''
        total = self.q1(f'select count(*) n from cycles{w}', args)['n']
        rows = self.q(f'select {CYCLE_SHORT}, (select count(*) from tasks t where t.cycle = c.id) ntasks '
                      f'from cycles c{w} order by id desc limit ? offset ?', args + [lim, off])
        self.usage.refresh()
        cost, cred = {}, {}
        for r in self.usage.rows:
            cost[r['cycle']] = cost.get(r['cycle'], 0) + (r['total_cost_usd'] or 0)
            cred[r['cycle']] = cred.get(r['cycle'], 0) + (r['credits'] or 0)
        for r in rows:
            r['cost'] = round(cost.get(r['id'], 0), 2)
            r['credits'] = round(cred.get(r['id'], 0), 2)
            r['imported'] = imported(r)
        return {'total': total, 'offset': off, 'rows': rows}

    def issues_page(self, a):
        """One page of issues, newest first, filtered (M47); `q` as cycles_page (M48)."""
        off, lim = self._page(a)
        where, args = [], []
        for k in ('type', 'status', 'severity', 'assignee_role', 'assigner_role'):
            if a.get(k) and a[k] != 'all':
                where.append(f'{k} = ?')
                args.append(a[k])
        if a.get('q'):
            where.append('(title like ? or description like ? or resolution like ?)')
            args += ['%' + a['q'] + '%'] * 3
        w = (' where ' + ' and '.join(where)) if where else ''
        total = self.q1(f'select count(*) n from issues{w}', args)['n']
        rows = self.q(f'select {ISSUE_SHORT} from issues{w} order by created_at desc, id desc limit ? offset ?',
                      args + [lim, off])
        return {'total': total, 'offset': off, 'rows': rows}

    def schedules_list(self):
        """M115: every schedule, by name, with its last run's start, end and status."""
        rows = self.q('select s.*, x.started_at last_started_at, x.ended_at last_ended_at, x.status last_status from schedules s '
                      'left join sessions x on x.name = s.last_session order by s.name')
        return [_schedule(r) for r in rows]

    def schedule(self, name):
        """M115: one schedule, with its last run's status; None if unknown."""
        r = self.q1('select s.*, x.started_at last_started_at, x.ended_at last_ended_at, x.status last_status from schedules s '
                    'left join sessions x on x.name = s.last_session where s.name = ?', (name,))
        return None if r is None else _schedule(r)

    def cycle(self, id_):
        c = self.q1('select * from cycles where id = ?', (id_,))
        if not c:
            return None
        c['tasks'] = self.q(f'select {TASK_SHORT} from tasks where cycle = ? order by seq', (id_,))
        self.usage.refresh()
        c['usage'] = [r for r in self.usage.rows if r['cycle'] == c['id']]
        c['imported'] = imported(c)
        return c

    def task(self, id_):
        return self.q1('select * from tasks where id = ?', (id_,))

    def issue(self, id_):
        return self.q1('select * from issues where id = ?', (id_,))


    def session(self, name):
        """One session, open or closed, from loop.db, with its usage records and task
        (M50); None if unknown."""
        self.usage.refresh()
        s = self._row(self.q1(f'select {SESSION_COLS} from sessions where name = ?', (name,)))
        us = self.usage.by_session.get(name, [])
        t = self.q1(f'select {TASK_SHORT} from tasks where session = ?', (name,))
        out = {'session': s, 'usage': us, 'task': t, 'name': name}
        if s is None:
            # M71: a session whose record the operator removed (H10) still appears from
            # usage.jsonl, its task and, for an operator session, its trailers (M85).
            operator = name.startswith(OPERATOR_PREFIX) or any(u.get('role') == 'operator' for u in us)
            commits = self.trailer_commits(name) if operator else []
            if not us and not t and not commits:
                return None
            if operator:
                out.update(kind=None, exit_code=None, cancelled=False, commits=commits)
            return out
        if s['role'] != 'operator':
            return out
        out['kind'] = s['kind']                                      # M85, R360: its record's
        out['exit_code'] = None if s['closed'] else exit_code(s)       # M110
        out['cancelled'] = s['status'] == 'cancelled'                  # H6
        if s['closed']:
            out['commits'] = self.trailer_commits(name)
        if out['cancelled']:
            out.update(cancelled_at=s['ended_at'], user=_user(name), branches=self.kept_branches(name))
        return out

    USAGE_SUMS = ('duration_ms', 'num_turns', 'input_tokens', 'output_tokens')

    def usage_sums(self, name):
        """M113: a session's runs and, summed over them, agent time (duration_ms), turns and
        input and output tokens from usage.jsonl; a figure no run reports is null."""
        out = {'runs': 0, **{k: None for k in self.USAGE_SUMS}}
        for u in self.usage.by_session.get(name, ()):
            out['runs'] += 1
            for k in self.USAGE_SUMS:
                v = u.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                    out[k] = (out[k] or 0) + v
        return out

    def kept_branches(self, name):
        """A cancelled session's branches, kept in the central repos (M81):
        [{repo, branch, sha, subject, time}] for each repo where the branch exists."""
        out = []
        cfg = self.config
        for repo in cfg.repos():
            path = cfg.repo_path(repo)
            line = (_gitout(path, 'log', '-1', '--format=%H%x1f%ct%x1f%s', f'refs/heads/{name}', '--')
                    or '').strip() if os.path.isdir(path) else ''
            if line:
                sha, ct, subject = (line.split('\x1f', 2) + ['', ''])[:3]
                out.append({'repo': repo, 'branch': name, 'sha': sha, 'subject': subject,
                            'time': int(ct) if ct.isdigit() else None})
        return out

    def search(self, a):
        """sessions.search (H7): open and closed sessions, newest first, filtered by
        role, cycle, status, closed, started_at in [from, to] (epoch seconds) and q
        (substring of the name); one page, with cost and credits summed over every
        matching session, kept apart (M69)."""
        where, args = [], []
        for k in ('role', 'status'):
            if a.get(k) not in (None, 'all'):
                where.append(f'{k} = ?')
                args.append(a[k])
        if a.get('cycle') is not None:
            where.append('cycle = ?')
            args.append(a['cycle'])
        if a.get('closed') is not None:
            where.append('closed = ?')
            args.append(1 if a['closed'] else 0)
        if a.get('q'):
            where.append("instr(lower(name), lower(?)) > 0")
            args.append(a['q'])
        w = (' where ' + ' and '.join(where)) if where else ''
        rows = self.q(f'select {SESSION_COLS} from sessions{w} order by started_at desc, name', args)
        fr, to = a.get('from'), a.get('to')
        if fr is not None or to is not None:
            rows = [r for r in rows if (t := ts(r['started_at'])) is not None
                    and (fr is None or t >= fr) and (to is None or t <= to)]
        off = max(0, a.get('offset') or 0)
        limit = min(MAX_SEARCH, max(1, SEARCH_DEFAULT if a.get('limit') is None else a['limit']))
        costs = [r['cost_usd'] for r in rows if r['cost_usd'] is not None]
        credits = [r['credits'] for r in rows if r['credits'] is not None]
        self.usage.refresh()
        return {'total': len(rows), 'offset': off,
                'rows': [dict(self._row(r), usage=self.usage_sums(r['name'])) for r in rows[off:off + limit]],
                'totals': {'cost_usd': round(sum(costs), 4) if costs else None,
                           'credits': round(sum(credits), 2) if credits else None}}

    # ------------------------------------------------------------ operator sessions
    @property
    def config(self):
        """The loop's tenkm Config: `cfg` when 10km mcp set it, else one for this root."""
        if self.cfg is None:
            from .config import Config
            self.cfg = Config(LOOP_ROOT=self.root)
        return self.cfg

    def trailer_commits(self, name):
        """M85: the commits on each repo's curated branch whose Loop-Session trailer names
        the session, as `10km metrics` finds them: [{repo, sha, subject, time}], each
        repo's newest first."""
        from .metrics import trailer_commits
        return [{'repo': repo, 'sha': sha, 'subject': subject, 'time': at}
                for repo, sha, at, subject, names in trailer_commits(self.config) if name in names]

    def worktrees(self, name, max_commits=50, max_files=200):
        """M84: the session's worktree of each repo, as {name, working_directory, repos}.
        Read-only git only (`--no-optional-locks`: not even the index is refreshed).
        ToolError for an unknown session, or one whose directory or a worktree is missing."""
        s = self.q1('select name, working_directory from sessions where name = ?', (name,))
        if s is None:
            raise ToolError(f'No session {name!r} in this loop.')
        wd = s['working_directory']
        if not wd or not os.path.isdir(wd):
            raise ToolError(f"Session {name!r} has no worktrees here: its directory {wd} doesn't exist.")
        cfg = self.config
        repos = [r for r in cfg.repos() if os.path.isdir(cfg.repo_path(r))]
        out = []
        for repo in repos:
            path = os.path.join(wd, repo)
            if not os.path.exists(os.path.join(path, '.git')):
                raise ToolError(f"Session {name!r} has no worktree of {repo}: {path} doesn't exist.")
            out.append(self._worktree(cfg, repo, path, max_commits, max_files))
        return {'name': name, 'working_directory': wd, 'repos': out}

    @staticmethod
    def _worktree(cfg, repo, path, max_commits, max_files):
        from .gitutil import configured_branch
        curated = configured_branch(cfg.repo_path(repo)) or ''  # '': not set (doctor fails)
        branch = (_gitout(path, 'rev-parse', '--abbrev-ref', 'HEAD') or '').strip() or None
        head = (_gitout(path, 'rev-parse', '--verify', '-q', 'HEAD') or '').strip() or None
        curated_commit = (curated and _gitout(path, 'rev-parse', '--verify', '-q',
                                              f'refs/heads/{curated}^{{commit}}') or '').strip() or None
        commits, ahead, behind, diffstat = [], None, None, None
        if head and curated_commit:
            counts = (_gitout(path, 'rev-list', '--left-right', '--count', f'{curated_commit}...{head}')
                      or '').split()
            if len(counts) == 2 and all(c.isdigit() for c in counts):
                behind, ahead = int(counts[0]), int(counts[1])
            log = _gitout(path, 'log', f'--max-count={max_commits}', '--format=%H%x1f%ct%x1f%s',
                          f'{curated_commit}..{head}') or ''
            for line in log.splitlines():
                sha, ct, subject = (line.split('\x1f', 2) + ['', ''])[:3]
                commits.append({'sha': sha, 'subject': subject, 'time': int(ct) if ct.isdigit() else None})
            base = (_gitout(path, 'merge-base', curated_commit, head) or '').strip()
            if base:
                diffstat = _diffstat(_gitout(path, 'diff', '--no-ext-diff', '--no-color', '--numstat',
                                             base, head) or '', max_files)
        status = _gitout(path, 'status', '--porcelain') or ''
        files = [line for line in status.split('\n') if line.strip()]
        return {'repo': repo, 'path': path, 'branch': branch, 'head': head, 'curated_branch': curated,
                'curated_commit': curated_commit, 'commits': commits, 'ahead': ahead,
                'commits_truncated': ahead is not None and ahead > len(commits), 'behind': behind,
                'files': files[:max_files], 'files_total': len(files),
                'files_truncated': len(files) > max_files, 'diffstat': diffstat}

    def metrics(self, a):
        """Tasks and cost per cycle, hour, day or month (M53).

        M74: days and months are local calendar days and months (daylight saving
        included), hours UTC-aligned; keys are the epoch seconds of each bucket's
        start. `from`/`to` (epoch seconds) keep the tasks and usage records whose
        time is in range (records without a time stay, as in 0.1, but have no
        time bucket); without them: everything, except the last 7 days for `hour`.
        """
        by = a.get('by', 'cycle')
        if by not in BUCKETS:
            by = 'cycle'
        self.usage.refresh()
        fr, to = a.get('from'), a.get('to')
        if fr is None and by == 'hour':
            fr = time.time() - HOUR_DEFAULT

        def in_range(t):
            return t is None or ((fr is None or t >= fr) and (to is None or t <= to))

        tasks = [r for r in self.q('select cycle, status, coalesce(curated_at, done_at, started_at) t from tasks')
                 if in_range(ts(r['t']))]
        urows = [r for r in self.usage.rows if in_range(r['t'])]

        def fl(t):
            if t is None:
                return None
            if by == 'hour':
                return int(t // 3600 * 3600)
            d = time.localtime(t)
            return int(time.mktime((d.tm_year, d.tm_mon, 1 if by == 'month' else d.tm_mday, 0, 0, 0, 0, 0, -1)))

        key_t = (lambda r: r['cycle']) if by == 'cycle' else (lambda r: fl(ts(r['t'])))
        key_u = (lambda r: r['cycle']) if by == 'cycle' else (lambda r: fl(r['t']))

        def empty():
            return {'accepted': 0, 'failed': 0, 'progress': 0, 'cost': 0.0, 'credits': 0.0}
        b = {}
        for r in tasks:
            k = key_t(r)
            if k is None:
                continue
            e = b.setdefault(k, empty())
            e['accepted' if r['status'] == 'accepted'
              else 'failed' if r['status'] in ('expired', 'rejected') else 'progress'] += 1
        roles, rcred = {}, {}
        for r in urows:
            c, cr = r['total_cost_usd'] or 0, r['credits'] or 0
            if r['role']:
                roles[r['role']] = roles.get(r['role'], 0) + c
                rcred[r['role']] = rcred.get(r['role'], 0) + cr
            k = key_u(r)
            if k is None:
                continue
            e = b.setdefault(k, empty())
            e['cost'] += c
            e['credits'] += cr
        keys = sorted(b)
        if by != 'cycle' and keys:            # continuous axis: fill empty hours/days/months
            full, k = [], keys[0]
            while k <= keys[-1] and len(full) < 20000:
                full.append(k)
                b.setdefault(k, empty())
                if by == 'hour':
                    k += 3600
                else:
                    d = time.localtime(k)
                    y, m, dd = d.tm_year, d.tm_mon, d.tm_mday
                    if by == 'month':
                        y, m, dd = (y + 1, 1, 1) if m == 12 else (y, m + 1, 1)
                    else:
                        dd += 1                 # mktime normalises day 32 etc.
                    k = int(time.mktime((y, m, dd, 0, 0, 0, 0, 0, -1)))
            keys = full
        return {'by': by, 'keys': keys, 'buckets': [b[k] for k in keys],
                'roles': sorted(([r, round(c, 2), round(rcred.get(r, 0), 2)] for r, c in roles.items()),
                                key=lambda x: (-(x[1] or 0), -(x[2] or 0))),
                'total': round(sum(r['total_cost_usd'] or 0 for r in urows), 2),
                'credits': round(sum(r['credits'] or 0 for r in urows), 2),
                'sessions': len(urows)}

    def timeline(self, a):
        """Session spans overlapping [from, to] (epoch seconds), from loop.db and usage.jsonl (M52).

        At most `limit` spans (default 500), the latest-starting ones; `total`
        counts them all.
        """
        self.usage.refresh()
        now = time.time()
        try:
            to = float(a.get('to') or now)
            fr = float(a.get('from') or 0)
            limit = min(MAX_SPANS, max(1, int(a.get('limit') or 500)))
        except (TypeError, ValueError):
            to, fr, limit = now, 0, 500
        spans = {}

        def span(n, role, cycle, harness):
            return spans.setdefault(n, {'n': n, 'role': role, 'cycle': cycle, 's': None, 'e': None,
                                        'active': False, 'harness': harness})
        for r in self.usage.rows:
            if not r['t']:
                continue
            e = span(r['session'], r['role'], r['cycle'], r['harness'])
            st = r['t'] - (r['duration_ms'] or 0) / 1000
            e['s'] = st if e['s'] is None else min(e['s'], st)
            e['e'] = r['t'] if e['e'] is None else max(e['e'], r['t'])
        for x in self.q('select name, role, cycle, status, started_at, ended_at from sessions'):
            e = span(x['name'], x['role'], x['cycle'], None)
            c, u = ts(x['started_at']), ts(x['ended_at'])
            if c:
                e['s'] = c if e['s'] is None else min(e['s'], c)
            if x['status'] == 'active':
                e['active'], e['e'] = True, now
            elif u:
                e['e'] = u if e['e'] is None else max(e['e'], u)
        rows = [e for e in spans.values() if e['s'] is not None and e['e'] is not None and e['e'] >= fr and e['s'] <= to]
        rows.sort(key=lambda e: e['s'])
        start = (self.q1('select min(planned_at) t from cycles') or {}).get('t')
        cands = ([ts(start)] if start else []) + [e['s'] for e in spans.values() if e['s']]
        first = min([c for c in cands if c] or [now])
        return {'from': fr, 'to': to, 'start': first, 'total': len(rows), 'rows': rows[-limit:]}

    def docs(self):
        return {n: self.doc(n) for n in DOCS}

    def doc(self, name):
        """One plan document from the central loop worktree, '' if missing (M54)."""
        return readf(os.path.join(self.root, 'central', 'loop', name + '.md'))

    def terminal_read(self, name, offset=0, max_bytes=TERMINAL_DEFAULT):
        """M97: at most max_bytes of an interactive session's terminal.log from offset,
        base64: {data, offset (where to read next), alive, code}. alive is false once
        the terminal host recorded the agent's exit code, else whether its process runs, for
        an open session of any status (an agent marks its session done, then reports);
        code is that exit code, null while the agent runs. ToolError for a session
        neither loop.db nor a terminal.log knows."""
        if not re.fullmatch(r'[A-Za-z0-9._-]+', name or ''):
            raise ToolError(f'No session {name!r} in this loop.')
        s = self.q1('select status, handle, working_directory, closed from sessions where name = ?', (name,))
        wd = (s and s.get('working_directory')) or os.path.join(self.root, name)
        path = os.path.join(wd, 'terminal.log')
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0))
        except FileNotFoundError:
            if s is None:
                raise ToolError(f'No session {name!r} in this loop.')
            fd = None
        except OSError as e:
            raise ToolError(f"Can't read the terminal of {name}: {e}")
        data = b''
        if fd is not None:
            with os.fdopen(fd, 'rb') as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    raise ToolError(f"Can't read the terminal of {name}: not a regular file")
                f.seek(offset)
                data = f.read(max_bytes)
        try:
            with open(os.path.join(wd, 'terminal.json')) as f:
                status = json.load(f)
        except (OSError, ValueError):
            status = {}
        code = status.get('code') if isinstance(status, dict) else None
        if not isinstance(code, int) or isinstance(code, bool):
            code = None
        if code is not None:
            live = False
        elif s is not None and not s.get('closed') and s.get('handle'):
            live = alive(s['handle'], wd)
        else:
            live = False
        return {'data': base64.b64encode(data).decode('ascii'), 'offset': offset + len(data),
                'alive': live, 'code': code}

    def agent_log(self, name, tail=65536):
        """The end of a session's agent.log, parsed (M51, M75): at most `tail` bytes read.
        Once the session is closed, the log its record kept (H5), if any."""
        if not re.fullmatch(r'[A-Za-z0-9._-]+', name or ''):
            return {'exists': False, 'events': []}
        p = os.path.join(self.root, name, 'agent.log')
        if os.path.exists(p):
            size = os.path.getsize(p)
            with open(p, 'rb') as f:
                if size > tail:
                    f.seek(size - tail)
                    f.readline()
                raw = f.read().decode('utf-8', 'replace')
        else:
            kept = (self.q1('select agent_log from sessions where name = ? and closed = 1', (name,))
                    or {}).get('agent_log')
            if kept is None:
                return {'exists': False, 'events': []}
            data = kept.encode('utf-8')
            size = len(data)
            raw = data[-tail:].decode('utf-8', 'replace')
            if size > tail:
                raw = raw.split('\n', 1)[1] if '\n' in raw else ''
        out = []
        for line in raw.splitlines()[-2000:]:
            try:
                j = json.loads(line)
            except ValueError:
                if line.strip():
                    out.append({'k': 'text', 't': line[:2000]})
                continue
            if not isinstance(j, dict):
                continue
            typ = j.get('type')
            if typ == 'assistant':
                for c in (j.get('message') or {}).get('content') or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get('type') == 'text' and str(c.get('text') or '').strip():
                        out.append({'k': 'say', 't': str(c['text'])[:4000]})
                    elif c.get('type') == 'tool_use':
                        inp = c.get('input') or {}
                        if not isinstance(inp, dict):
                            inp = {}
                        arg = inp.get('command') or inp.get('file_path') or inp.get('path') or inp.get('pattern') or ''
                        out.append({'k': 'tool', 't': f"{c.get('name')} {str(arg)[:300]}"})
            elif typ == 'result' or 'result' in j and 'session_id' in j:
                out.append({'k': 'result', 't': str(j.get('result') or '')[:8000],
                            'cost': j.get('total_cost_usd'), 'ms': j.get('duration_ms'), 'turns': j.get('num_turns')})
            elif typ == 'runFinished' and isinstance(j.get('data'), dict):
                out.append(self._kiro_result(j['data'], raw, size > tail))
        return {'exists': True, 'events': out, 'truncated': size > tail}

    @staticmethod
    def _kiro_result(data, raw, truncated):
        """M75: a kiro-cli run's closing summary as a result event: its finalText, and
        the run's credits, time and turns as its usage line gives them (R368), from
        the part of the log read; when that is only the log's end, only kiro's own
        session credit total, null if it isn't there."""
        figures, session_total = kiro_figures(raw)
        if truncated:
            figures = {'credits': figures['credits']} if session_total else {}
        return {'k': 'result', 't': str(data.get('finalText') or '')[:8000], 'cost': None,
                'ms': figures.get('duration_ms'), 'turns': figures.get('num_turns'),
                'credits': figures.get('credits')}

    def run_10km(self, args, stdout_cap=None):
        """`10km <args>` for this loop through the write tools' runner (its own process
        group, killed after the time-out; output in temporary files): {code, stdout,
        stderr, secs}, or ToolError when it couldn't run or timed out (M56)."""
        what = ' '.join(['10km', *args])
        extra = {} if stdout_cap is None else {'stdout_cap': stdout_cap}
        result, timed_out = run_script(self.tenkm, args, dict(os.environ, LOOP_ROOT=self.root),
                                       self.status_timeout, label=what, **extra)
        if timed_out:
            raise ToolError(f'{what} timed out after {self.status_timeout} s')
        if result['code'] is None:
            raise ToolError(result['stderr'].strip())
        return result

    def status_report(self):
        """`10km status` for this loop: {code, stdout, stderr, secs}, killed after the time-out (M56)."""
        return self.run_10km(['status'])

    def status_get(self):
        """`10km status --json` for this loop, its object (R394, M114), with status.report's
        time-out; ToolError when it fails or prints no JSON object."""
        self.check_db()
        result = self.run_10km(['status', '--json'], stdout_cap=STATUS_JSON_CAP + 1)
        if result['code'] == 0 and len(result['stdout'].encode()) > STATUS_JSON_CAP:
            raise ToolError(f'10km status --json: output truncated (over {STATUS_JSON_CAP} bytes)')
        if result['code'] != 0:
            raise ToolError(f"10km status --json exited {result['code']}: "
                            f"{result['stderr'].strip() or 'no message'}")
        try:
            data = json.loads(result['stdout'])
        except ValueError:
            data = None
        if not isinstance(data, dict):
            out = ' '.join(result['stdout'].split())
            raise ToolError('10km status --json printed no JSON object'
                            + (f': {out[:200]}' if out else ''))
        return data

    # ------------------------------------------------------------ gates and host
    def gate_failures(self, cycle=None, limit=GATES_LIMIT, tail_bytes=GATE_TAIL, session=None,
                      offset=0):
        """M120: the latest failed gate runs in gates.jsonl (R362), newest first, after the
        newest `offset` of them, each with its session's cycle and the end of its log (from
        the evidence directory only)."""
        evidence = os.path.join(self.config.state_dir, 'evidence')  # gate.py's (R362)
        raw, cut = _read_end(os.path.join(evidence, 'gates.jsonl'), GATES_READ)
        if raw is None:
            return {'rows': []}
        lines = raw.decode('utf-8', errors='replace').splitlines()
        if cut:
            lines = lines[1:]  # the first may be cut
        runs = []
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and _int(r.get('rc')) is not None and r['rc'] != 0:
                runs.append(r)
        cycles = {}
        if runs and os.path.exists(self.db):
            names = sorted({r.get('session') for r in runs if isinstance(r.get('session'), str)})
            for i in range(0, len(names), 500):
                part = names[i:i + 500]
                cycles.update((s['name'], s['cycle']) for s in self.q(
                    f"select name, cycle from sessions where name in ({','.join('?' * len(part))})", part))
        rows, skip = [], offset
        for r in reversed(runs):  # appended as they finish: newest last
            name = r.get('session') if isinstance(r.get('session'), str) else None
            if (cycle is not None and cycles.get(name) != cycle) or \
                    (session is not None and name != session):
                continue
            if skip:
                skip -= 1
                continue
            tail, truncated = _log_tail(evidence, r.get('log'), tail_bytes)
            rows.append({'session': name, 'cycle': cycles.get(name),
                         'repo': _str(r.get('repo')), 'command': _str(r.get('command')),
                         'rc': r['rc'], 'killed': bool(r.get('killed')),
                         'started_at': _str(r.get('started_at')), 'ended_at': _str(r.get('ended_at')),
                         'secs': r['secs'] if isinstance(r.get('secs'), (int, float))
                         and not isinstance(r.get('secs'), bool) else None,
                         'log_tail': tail, 'log_truncated': truncated})
            if len(rows) >= limit:
                break
        return {'rows': rows}

    def host_stats(self):
        """M121: this host's load, CPUs, memory and the loop root's disk; null for what
        can't be read here."""
        try:
            load = [round(x, 2) for x in os.getloadavg()]
        except (OSError, AttributeError):
            load = None
        try:
            disk = shutil.disk_usage(self.root)
            disk_total, disk_free = disk.total, disk.free
        except OSError:
            disk_total = disk_free = None
        mem_total, mem_available = _memory()
        return {'load': load, 'cpus': os.cpu_count(), 'cpu': _cpu_times(), 'mem_total': mem_total,
                'mem_available': mem_available, 'disk_total': disk_total, 'disk_free': disk_free,
                'at': round(time.time(), 3)}


def _str(v):
    return v if isinstance(v, str) else None


def _read_end(path, n, base=None):
    """(the last n bytes of a regular file, whether there was more), or (None, False) when
    it is missing, not a regular file or a symbolic link, or, with base, not inside base
    once open (M120)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0))
    except (OSError, ValueError, TypeError):
        return None, False
    try:
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None, False
            if base is not None:  # the file opened is the one inside base, not a swapped path
                real = os.path.realpath(path)
                there = os.stat(real)
                if not _inside(base, real) or (there.st_dev, there.st_ino) != (st.st_dev, st.st_ino):
                    return None, False
            f.seek(max(0, st.st_size - n))
            return f.read(n), st.st_size > n
    except (OSError, ValueError, TypeError):
        return None, False


def _inside(base, path):
    try:
        return os.path.commonpath([base, path]) == base
    except (ValueError, TypeError):
        return False


ANSI = re.compile(rb'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[ -/]+[0-~]|[@-Z\\-_])')
CONTROL = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f]')  # all but tab and newline
LOOKBACK = 64      # bytes read before a log's window, to drop an escape sequence it cuts
WINDOW = 4         # a log's window: this many times tail_bytes, room for escapes to drop


def _escaped(text):
    return len(json.dumps(text)) - 2  # as the server sends it (ASCII JSON)


def _log_text(data, tail_bytes, lookback=0):
    """M120, M57: a log's end as text, from data, its last bytes, whose first `lookback`
    bytes come before the window shown: ANSI escape sequences removed (one the window's
    start cuts too), CRLF and lone CR as newline, other control and non-printable
    characters (but newline and tab) as '?', invalid UTF-8 as U+FFFD (none leading a cut
    window), and cut at the front so that its JSON-escaped length is at most tail_bytes.
    Returns (text, whether anything was cut)."""
    parts, pos = [], lookback
    for m in ANSI.finditer(data):
        if m.end() <= pos:
            continue
        if m.start() > pos:
            parts.append(data[pos:m.start()])
        pos = max(pos, m.end())
    window = b''.join(parts) + data[pos:]
    if lookback:
        window = window.lstrip(bytes(range(0x80, 0xc0)))  # a character the window's start cut
    text = window.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')
    if lookback:
        text = text.lstrip('\ufffd')
    cut = len(text) > tail_bytes
    text = CONTROL.sub('?', text[-tail_bytes:] if tail_bytes else '')  # each escapes to 1 or more
    if not text.replace('\n', '').replace('\t', '').isprintable():
        text = ''.join(c if c in '\n\t' or c.isprintable() else '?' for c in text)
    if _escaped(text) > tail_bytes:  # the shortest cut that fits: escape a few suffixes
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if _escaped(text[mid:]) <= tail_bytes:
                hi = mid
            else:
                lo = mid + 1
        text, cut = text[lo:], True
    return text, cut


def _log_tail(evidence, path, tail_bytes):
    """M120: (the end of a gate log as _log_text makes it, whether it was cut), or (None,
    False) unless it is a regular file inside the evidence directory."""
    if not isinstance(path, str):
        return None, False
    try:
        base = os.path.realpath(evidence)
        real = os.path.realpath(path if os.path.isabs(path) else os.path.join(evidence, path))
    except (ValueError, TypeError, OSError):
        return None, False
    if not _inside(base, real):
        return None, False
    data, more = _read_end(real, WINDOW * tail_bytes + LOOKBACK, base)
    if data is None:
        return None, False
    text, cut = _log_text(data, tail_bytes, LOOKBACK if more else 0)
    return text, more or cut


PROC_STAT = '/proc/stat'


def _cpu_times(path=None):
    """M121: {busy, total}, cumulative CPU time over all CPUs (clock ticks) since boot,
    from /proc/stat's first line on Linux, or None (other systems, or it can't be read
    or parsed). total is user, nice, system, idle, iowait, irq, softirq and steal (guest
    time is already in user and nice); busy is total less idle and iowait."""
    if path is None:
        if platform.system() != 'Linux':
            return None
        path = PROC_STAT
    try:
        with open(path, encoding='ascii') as f:
            first = f.readline(4096)
    except (OSError, ValueError):
        return None
    return _parse_cpu(first)


def _parse_cpu(line):
    fields = line.split()
    if len(fields) < 5 or fields[0] != 'cpu' or not all(v.isdigit() for v in fields[1:9]):
        return None
    ticks = [int(v) for v in fields[1:9]]  # older kernels have fewer than 8: the rest are 0
    total = sum(ticks)
    idle = ticks[3] + (ticks[4] if len(ticks) > 4 else 0)
    return {'busy': total - idle, 'total': total}


def _memory():
    """M121: (total, available) bytes of memory, each None when unknown: /proc/meminfo on
    Linux (MemTotal, MemAvailable), sysctl hw.memsize and vm_stat on macOS (free,
    inactive and speculative pages)."""
    system = platform.system()
    if system == 'Linux':
        info = {}
        for line in readf('/proc/meminfo').splitlines():
            key, _, rest = line.partition(':')
            parts = rest.split()
            if parts and parts[0].isdigit():
                info[key] = int(parts[0]) * 1024  # kB
        return info.get('MemTotal'), info.get('MemAvailable')
    if system == 'Darwin':
        total = _command_int(['/usr/sbin/sysctl', '-n', 'hw.memsize'])
        out = _command(['/usr/bin/vm_stat'])
        available = None
        m = re.search(r'page size of (\d+) bytes', out or '')
        if m:
            pages = dict((k.strip(), int(v.strip().rstrip('.'))) for k, v in
                         re.findall(r'^([^:\n]+):\s+(\d+)\.?$', out, re.M))
            if 'Pages free' in pages:
                available = int(m.group(1)) * sum(pages.get(k, 0) for k in
                                                   ('Pages free', 'Pages inactive', 'Pages speculative'))
        return total, available
    return None, None


def _command(argv):
    """A short command's stdout (no shell, bounded time), or None."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=HOST_CMD_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def _command_int(argv):
    out = (_command(argv) or '').strip()
    return int(out) if out.isdigit() else None


# ---------------------------------------------------------------- tool definitions
# M17: schemas use only type, properties, required, items, enum and nullable types.

def _t(*types):
    return {'type': types[0] if len(types) == 1 else list(types)}


S, I, N, B = _t('string'), _t('integer'), _t('number'), _t('boolean')
S0, I0, N0, B0 = _t('string', 'null'), _t('integer', 'null'), _t('number', 'null'), _t('boolean', 'null')
ANY = {}                      # a value passed through from usage.jsonl or agent.log as it is


def _obj(props, required=(), null=False):
    o = {'type': ['object', 'null'] if null else 'object', 'properties': props}
    if required:
        o['required'] = list(required)
    return o


def _arr(items):
    return {'type': 'array', 'items': items}


LOOP_ROW = _obj({'id': I, 'current_cycle': I, 'phase': S,
                 'stopped': I, 'reason': S0, 'updated_at': S})
SESSION_ROW = {'name': S, 'role': S, 'cycle': I0, 'status': S, 'handle': S0, 'working_directory': S0,
               'kind': {'type': ['string', 'null'], 'enum': [*KINDS, None]},
               'started_at': S, 'ended_at': S0, 'closed': B, 'cost_usd': N0, 'credits': N0, 'alive': B0}
SCHEDULE_ROW = _obj({'name': S, 'times': _arr(S), 'timezone': S0, 'prompt': S, 'timeout': I0, 'enabled': B,
                     'due_at': S0, 'last_session': S0, 'created_at': S,
                     'last_started_at': S0, 'last_ended_at': S0, 'last_status': S0},
                    ('name', 'times', 'timezone', 'prompt', 'timeout', 'enabled', 'due_at', 'last_session',
                     'created_at', 'last_started_at', 'last_ended_at', 'last_status'))
CYCLE_SHORT_P = {'id': I, 'status': S, 'planner_session': S0, 'planned_at': S, 'headline': S0,
                 'curator_session': S0, 'curated_at': S0}
TASK_SHORT_P = {'id': S, 'seq': I, 'cycle': I, 'shortname': S, 'branch': S, 'session': S0, 'status': S,
                'created_at': S, 'started_at': S0, 'done_at': S0, 'curated_at': S0}
ISSUE_SHORT_P = {'id': I, 'type': S, 'title': S, 'assigner_session': S0, 'assigner_role': S,
                 'assignee_role': S0, 'severity': S, 'status': S, 'created_at': S, 'answered_at': S0,
                 'resolved_at': S0}
USAGE_ROW = _obj({**{k: ANY for k in Usage.KEYS}, 'session': S, 'harness': ANY, 'total_cost_usd': N0,
                  'credits': N0, 'duration_ms': N0, 't': N0}, ('session', 't'))
REPO_ROW = _obj({'name': S, 'branch': S, 'commit': S, 'when': I0, 'message': S, 'dirty': I, 'ahead': I,
                 'behind': I}, ('name', 'branch', 'commit', 'when', 'message', 'dirty', 'ahead', 'behind'))
TASK_SHORT_O = _obj(TASK_SHORT_P, ('id', 'cycle', 'status'))
ISSUE_SHORT_O = _obj(ISSUE_SHORT_P, ('id', 'type', 'status'))
CODE_RESULT = _obj({'code': I, 'stdout': S, 'stderr': S, 'secs': N}, ('code', 'stdout', 'stderr', 'secs'))

# status.get (M114): `10km status --json` (R394), as docs/usage.md describes it.
_STATUS_ACTIVE = _obj({'name': S, 'role': S, 'cycle': I0, 'started_at': S0, 'running_secs': I0,
                       'timeout_secs': I0, 'handle': S0, 'pid': I0},
                      ('name', 'role', 'cycle', 'started_at', 'running_secs', 'timeout_secs', 'handle', 'pid'))
_STATUS_INACTIVE = _obj({'name': S, 'role': S, 'cycle': I0, 'status': S, 'started_at': S0, 'ended_at': S0,
                         'ran_secs': I0},
                        ('name', 'role', 'cycle', 'status', 'started_at', 'ended_at', 'ran_secs'))
_STATUS_MORE = _obj({'blocking': I, 'high': I, 'low': I}, ('blocking', 'high', 'low'))  # R394
STATUS = _obj({
    'format': I, 'project': S, 'generated_at': S,
    'version': _obj({'tenkm': S, 'commit': S0}, ('tenkm', 'commit')),
    'loop': _obj({'stopped': B, 'reason': S0, 'phase': S, 'cycle': I},
                 ('stopped', 'reason', 'phase', 'cycle')),
    'dispatcher': _obj({
        'last_pass': _obj({'finished_at': S0, 'result': S0}, ('finished_at', 'result'), null=True),
        'run_loop': _obj({'running': B, 'pid': I0}, ('running', 'pid')),
        'overdue': B, 'interval_secs': N}, ('last_pass', 'run_loop', 'overdue', 'interval_secs')),
    'budget': _obj({'valid': B, 'error': S0, 'source': S0, 'total': N0, 'spent': N0,
                    'unit': {'type': ['string', 'null'], 'enum': ['credits', 'dollars', None]},
                    'percent': I0, 'dollars_not_counted': B},
                   ('valid', 'error', 'source', 'total', 'spent', 'unit', 'percent', 'dollars_not_counted'),
                   null=True),
    'cycle': _obj({'id': I, 'status': S, 'planned_at': S0, 'headline': S0, 'report': S0,
                   'tasks': _arr(_obj({'id': S, 'shortname': S, 'status': S, 'session': S0},
                                      ('id', 'shortname', 'status', 'session')))},
                  ('id', 'status', 'planned_at', 'headline', 'report', 'tasks'), null=True),
    'sessions': _obj({'active': _arr(_STATUS_ACTIVE), 'inactive': _arr(_STATUS_INACTIVE)},
                     ('active', 'inactive')),
    'escalations': _arr(_obj({'id': I, 'type': S, 'severity': S, 'title': S, 'created_at': S0, 'open_secs': I0},
                             ('id', 'type', 'severity', 'title', 'created_at', 'open_secs'))),
    'escalations_more': _STATUS_MORE,
    'other_issues': _arr(_obj({'assignee_role': S0, 'type': S, 'count': I}, ('assignee_role', 'type', 'count'))),
    'answered': _arr(_obj({'id': I, 'type': S, 'severity': S, 'title': S, 'answered_at': S0},
                          ('id', 'type', 'severity', 'title', 'answered_at'))),
    'answered_more': _STATUS_MORE,
    'schedules': _arr(_obj({'name': S, 'enabled': B, 'due_at': S0, 'last_at': S0, 'last_status': S0,
                            'open_issues': I},
                           ('name', 'enabled', 'due_at', 'last_at', 'last_status', 'open_issues'))),
    'repos': _arr(_obj({'name': S, 'branch': S, 'commit': S0, 'committed_at': S0, 'subject': S0},
                       ('name', 'branch', 'commit', 'committed_at', 'subject'))),
}, ('format', 'project', 'generated_at', 'version', 'loop', 'dispatcher', 'budget', 'cycle', 'sessions',
    'escalations', 'escalations_more', 'other_issues', 'answered', 'answered_more',
    'schedules', 'repos'))

OUT = {
    'loop.live': _obj({
        'id': S, 'root': S, 'name': S, 'loop': LOOP_ROW, 'dispatch': _t('object'),
        'cycle': _obj(CYCLE_SHORT_P, null=True), 'cycle_tasks': _arr(TASK_SHORT_O),
        'sessions': _arr(_obj(SESSION_ROW, ('name', 'status'))),
        'escalations': _arr(_obj({**ISSUE_SHORT_P, 'description': S0}, ('id', 'type', 'status'))),
        'backlog': _arr(ISSUE_SHORT_O),
        'schedules': _arr(_obj({'name': S, 'enabled': B, 'due_at': S0, 'last_session': S0,
                                'last_started_at': S0, 'last_ended_at': S0, 'last_status': S0},
                               ('name', 'enabled', 'due_at', 'last_session', 'last_started_at',
                                'last_ended_at', 'last_status'))),
        'counts': _obj({'cycles': I, 'tasks': I, 'task_status': _t('object'), 'issues': I,
                        'issue_status': _t('object'), 'backlog_open': I, 'sessions': I,
                        'usage_sessions': I, 'cost': N, 'credits': N, 'cycle_cost': N},
                       ('cycles', 'tasks', 'issues', 'cost', 'credits')),
        'last_session_at': N0, 'first_at': N0, 'first_session_at': N0, 'repos': _arr(REPO_ROW),
        'launch_backoff': _arr(_obj({'role': S, 'strikes': I, 'held_until': S0, 'limit': I0},
                                    ('role', 'strikes', 'held_until', 'limit'))),          # M118
    }, ('id', 'root', 'name', 'loop', 'dispatch', 'cycle', 'cycle_tasks', 'sessions', 'escalations', 'backlog',
        'schedules', 'counts', 'last_session_at', 'first_at', 'first_session_at', 'repos', 'launch_backoff')),
    'loop.schema': _obj({'user_version': I, 'supported': B, 'missing': _t('object')},
                        ('user_version', 'supported', 'missing')),
    'cycles.list': _obj({'total': I, 'offset': I, 'rows': _arr(_obj(
        {**CYCLE_SHORT_P, 'ntasks': I, 'cost': N, 'credits': N, 'imported': B},
        ('id', 'status', 'ntasks', 'cost', 'credits', 'imported')))},
        ('total', 'offset', 'rows')),
    'cycles.get': _obj({**CYCLE_SHORT_P, 'report': S0, 'tasks': _arr(TASK_SHORT_O), 'usage': _arr(USAGE_ROW),
                        'imported': B}, ('id', 'status', 'tasks', 'usage', 'imported')),
    'tasks.get': _obj({**TASK_SHORT_P, 'instructions': S, 'report': S0}, ('id', 'cycle', 'status')),
    'issues.list': _obj({'total': I, 'offset': I, 'rows': _arr(ISSUE_SHORT_O)}, ('total', 'offset', 'rows')),
    'issues.get': _obj({**ISSUE_SHORT_P, 'description': S0, 'urgent_if': S0, 'branch': S0, 'resolution': S0},
                       ('id', 'type', 'status')),
    'schedules.list': _obj({'rows': _arr(SCHEDULE_ROW)}, ('rows',)),
    'schedules.get': SCHEDULE_ROW,
    'sessions.get': _obj({'name': S, 'session': _obj(SESSION_ROW, ('name', 'status'), null=True),
                          'usage': _arr(USAGE_ROW), 'task': _obj(TASK_SHORT_P, null=True),
                          'kind': {'type': ['string', 'null'], 'enum': [*KINDS, None]},
                          'commits': _arr(_obj({'repo': S, 'sha': S, 'subject': S, 'time': I0},
                                               ('repo', 'sha', 'subject', 'time'))),
                          'exit_code': I0, 'cancelled': B, 'cancelled_at': S0, 'user': S0,
                          'branches': _arr(_obj({'repo': S, 'branch': S, 'sha': S0, 'subject': S0,
                                                 'time': I0}, ('repo', 'branch', 'sha', 'subject', 'time')))},
                         ('name', 'session', 'usage', 'task')),
    'sessions.search': _obj({'total': I, 'offset': I, 'rows': _arr(_obj(
        {**SESSION_ROW, 'usage': _obj({'runs': I, 'duration_ms': N0, 'num_turns': N0, 'input_tokens': N0,
                                       'output_tokens': N0}, ('runs', 'duration_ms', 'num_turns', 'input_tokens',
                                                              'output_tokens'))},
        ('name', 'status', 'closed', 'usage'))),
                             'totals': _obj({'cost_usd': N0, 'credits': N0}, ('cost_usd', 'credits'))},
                            ('total', 'offset', 'rows', 'totals')),
    'sessions.worktrees': _obj({'name': S, 'working_directory': S, 'repos': _arr(_obj({
        'repo': S, 'path': S, 'branch': S0, 'head': S0, 'curated_branch': S, 'curated_commit': S0,
        'commits': _arr(_obj({'sha': S, 'subject': S, 'time': I0}, ('sha', 'subject', 'time'))),
        'ahead': I0, 'commits_truncated': B, 'behind': I0,
        'files': _arr(S), 'files_total': I, 'files_truncated': B,
        'diffstat': _obj({'files': I, 'insertions': I, 'deletions': I, 'truncated': B,
                          'rows': _arr(_obj({'path': S, 'insertions': I0, 'deletions': I0},
                                            ('path', 'insertions', 'deletions')))},
                         ('files', 'insertions', 'deletions', 'rows', 'truncated'), null=True),
    }, ('repo', 'path', 'branch', 'head', 'curated_branch', 'curated_commit', 'commits', 'ahead',
        'commits_truncated', 'behind', 'files', 'files_total', 'files_truncated', 'diffstat')))},
        ('name', 'working_directory', 'repos')),
    'sessions.log': _obj({'exists': B, 'truncated': B, 'events': _arr(_obj(
        {'k': _t('string'), 't': S, 'cost': ANY, 'ms': ANY, 'turns': ANY, 'credits': ANY},
        ('k', 't')))}, ('exists', 'events')),
    'sessions.terminal_read': _obj({'data': S, 'offset': I, 'alive': B0, 'code': I0},
                                   ('data', 'offset', 'alive', 'code')),
    'sessions.timeline': _obj({'from': N, 'to': N, 'start': N, 'total': I, 'rows': _arr(_obj(
        {'n': S, 'role': ANY, 'cycle': ANY, 's': N, 'e': N, 'active': B, 'harness': ANY},
        ('n', 's', 'e', 'active')))}, ('from', 'to', 'start', 'total', 'rows')),
    'metrics.buckets': _obj({
        'by': {'type': 'string', 'enum': list(BUCKETS)}, 'keys': _arr(ANY),
        'buckets': _arr(_obj({'accepted': I, 'failed': I, 'progress': I, 'cost': N, 'credits': N},
                             ('accepted', 'failed', 'progress', 'cost', 'credits'))),
        'roles': _arr(_arr(ANY)), 'total': N, 'credits': N, 'sessions': I,
    }, ('by', 'keys', 'buckets', 'roles', 'total', 'credits', 'sessions')),
    'docs.get': _obj({'name': {'type': 'string', 'enum': list(DOCS)}, 'text': S}, ('name', 'text')),
    'repos.status': _obj({'repos': _arr(REPO_ROW)}, ('repos',)),
    'status.report': CODE_RESULT,
    'status.get': STATUS,
    'gates.failures': _obj({'rows': _arr(_obj(                                              # M120
        {'session': S0, 'cycle': I0, 'repo': S0, 'command': S0, 'rc': I, 'killed': B,
         'started_at': S0, 'ended_at': S0, 'secs': N0, 'log_tail': S0, 'log_truncated': B},
        ('session', 'cycle', 'repo', 'command', 'rc', 'killed', 'started_at', 'ended_at', 'secs',
         'log_tail', 'log_truncated')))}, ('rows',)),
    'host.stats': _obj({'load': _t('array', 'null'), 'cpus': I0,                          # M121
                        'cpu': _obj({'busy': I, 'total': I}, ('busy', 'total'), null=True),
                        'mem_total': I0, 'mem_available': I0, 'disk_total': I0, 'disk_free': I0, 'at': N},
                       ('load', 'cpus', 'cpu', 'mem_total', 'mem_available', 'disk_total', 'disk_free',
                        'at')),
}
OUT['sessions.log']['properties']['events']['items']['properties']['k'] = {
    'type': 'string', 'enum': ['text', 'say', 'tool', 'result']}


def _in(props=None, required=()):
    o = {'type': 'object', 'properties': props or {}}
    if required:
        o['required'] = list(required)
    return o


ID_I = {'type': 'integer'}
ID_S = {'type': 'string'}
PAGE_P = {'offset': {'type': 'integer'}, 'limit': {'type': 'integer'}}

IN = {
    'loop.live': _in(),
    'loop.schema': _in(),
    'cycles.list': _in({'q': S, **PAGE_P}),
    'cycles.get': _in({'id': ID_I}, ('id',)),
    'tasks.get': _in({'id': ID_S}, ('id',)),
    'issues.list': _in({'type': S,
                        'status': {'type': 'string', 'enum': ['open', 'answered', 'resolved', 'all']},
                        'severity': {'type': 'string', 'enum': ['low', 'high', 'blocking', 'all']},
                        'assignee_role': S, 'assigner_role': S, 'q': S, **PAGE_P}),
    'issues.get': _in({'id': ID_I}, ('id',)),
    'schedules.list': _in(),
    'schedules.get': _in({'name': ID_S}, ('name',)),
    'sessions.get': _in({'name': ID_S}, ('name',)),
    'sessions.search': _in({'role': S,                    # any role (a schedule's too), or all
                            'cycle': {'type': 'integer'},
                            'status': {'type': 'string', 'enum': ['active', 'done', 'expired', 'cancelled',
                                                                   'all']},
                            'closed': {'type': 'boolean'}, 'from': {'type': 'number'},
                            'to': {'type': 'number'}, 'q': S, **PAGE_P}),
    'sessions.worktrees': _in({'name': ID_S, 'max_commits': {'type': 'integer'},
                               'max_files': {'type': 'integer'}}, ('name',)),
    'sessions.log': _in({'name': ID_S, 'tail_bytes': {'type': 'integer'}}, ('name',)),
    'sessions.terminal_read': _in({'name': ID_S, 'offset': {'type': 'integer'},
                                   'max_bytes': {'type': 'integer'}}, ('name',)),
    'sessions.timeline': _in({'from': {'type': 'number'}, 'to': {'type': 'number'},
                              'limit': {'type': 'integer'}}),
    'metrics.buckets': _in({'by': {'type': 'string', 'enum': list(BUCKETS)},
                            'from': {'type': 'number'}, 'to': {'type': 'number'}}),
    'docs.get': _in({'name': {'type': 'string', 'enum': list(DOCS)}}, ('name',)),
    'repos.status': _in(),
    'status.report': _in(),
    'status.get': _in(),
    'gates.failures': _in({'cycle': {'type': 'integer'}, 'session': S, 'offset': {'type': 'integer'},
                           'limit': {'type': 'integer'}, 'tail_bytes': {'type': 'integer'}}),
    'host.stats': _in(),
}

DESCRIPTIONS = {
    'gates.failures': 'The latest failed gate runs (exit status not 0) from the evidence gates.jsonl, newest '
                      'first: session, its cycle, repo, command, rc, killed (stopped, rc 128 or more: no '
                      'end or secs), started_at, ended_at, secs, and the end of its log as plain text '
                      '(ANSI escapes removed, CR line ends as newlines, control characters as ?), at most tail_bytes once '
                      'JSON-escaped (log_tail; log_truncated when cut; null when the log is gone). cycle: only runs of '
                      "that cycle's sessions; session: only that session's; offset: skip the newest offset "
                      'of them (for the next page). Only the runs in the last 4 MB of gates.jsonl are '
                      'listed: older ones are not. Defaults: offset=0, limit=20 (max 200), tail_bytes=400 '
                      '(max 65536).',
    'host.stats': "This host's load averages (1, 5, 15 minutes), CPU count, cpu: cumulative CPU time "
                  '{busy, total} in clock ticks since boot (CPU use between two readings: busy change '
                  'over total change; Linux only), memory total and available, '
                  "and the loop root's file system total and free, in bytes, with when they were read "
                  '(at, epoch seconds); null for what this host doesn\'t report.',
    'loop.live': 'Live summary of the loop: state, current cycle and its tasks, sessions, open issues of type '
                 'escalation and of type backlog, schedules, counts and cost, repos, and launch_backoff: '
                 'each role with failed launches or sessions in a row (strikes), held_until while its '
                 'launches are held, and limit, the strikes that stop the loop (null: no limit).',
    'loop.schema': "The loop database's schema version, whether it is supported, and any missing columns.",
    'cycles.list': 'One page of cycles, newest first, with task counts and cost. q: case-insensitive '
                   'substring of headline or report. Defaults: offset=0, limit=20 (max 500).',
    'cycles.get': 'One cycle with its report, tasks and usage records.',
    'tasks.get': 'One task with its instructions and report.',
    'issues.list': 'One page of issues, newest first, filtered by type (exact), status, severity, assignee_role, '
                   'assigner_role ("all" or omitted: any) and q (case-insensitive substring of title, '
                   'description or resolution). Issue ids are integers. Defaults: offset=0, limit=20 (max 500).',
    'issues.get': 'One issue, by its integer id, with its description and resolution.',
    'schedules.list': "Every schedule (times, timezone, prompt, timeout, enabled, when it is next due, its last "
                      "run), by name, with its last run's session status (last_status).",
    'schedules.get': 'One schedule, by name, as schedules.list has it.',
    'sessions.get': 'One session, open or closed: its loop.db record (with alive, for an open one: true, false or null when '
                    'unknown; closed: true once it is history, with its cost_usd and credits), its usage '
                    'records and its task. An operator session also has kind: one_shot, interactive, or '
                    'null (no agent run through the launcher); exit_code: its agent\'s last exit code (null '
                    'while it runs, before it has run, once closed, or when unknown); cancelled: true if '
                    'it was ended with `10km session cancel` (status cancelled), then with cancelled_at, '
                    'user and branches (each repo\'s kept branch and its last commit: the unmerged work); '
                    'once closed, also commits: the commits on each repo\'s curated branch whose '
                    'Loop-Session trailer names it.',
    'sessions.search': 'Sessions, open and closed (the loop\'s history), newest first, filtered by role, '
                       'cycle, status, closed, from/to (epoch seconds of started_at) and q (case-insensitive '
                       'substring of the name); one page (defaults: offset=0, limit=20, max 1000), each row with '
                       'its usage (runs, and summed agent time duration_ms, turns, input and output tokens), with '
                       'totals: cost_usd and credits summed over every matching session, kept apart.',
    'sessions.worktrees': "A session's worktree of each repo: path, branch, the repo's curated branch "
                          '(curated_branch) and its commit (curated_commit), the commits on the branch not on the curated '
                          'branch (newest first, at most max_commits, default 50; ahead counts them all), '
                          'how many commits on the curated branch the branch lacks '
                          '(behind), uncommitted files as `git status --porcelain` lists them (at most '
                          'max_files, default 200) and a diffstat of the committed changes since the merge '
                          'base. Read-only.',
    'sessions.log': "The end of a session's agent.log, parsed into events (text, say, tool, result); once "
                    'closed, the log its record kept (HISTORY_LOGS=on), if any. A kiro-cli run shows only its '
                    'closing summary, a result with its credits. Default tail_bytes=65536 (max 2000000).',
    'sessions.terminal_read': "An interactive operator session's terminal output (terminal.log, raw bytes as "
                              'the agent wrote them): at most max_bytes (default 8192, max 1048576) from '
                              'offset (default 0), base64 in data, exactly the bytes after offset; offset: '
                              'where to read from next; alive: whether the agent runs; code: its exit code '
                              'once it has exited, else null. Read-only.',
    'sessions.timeline': 'Session spans overlapping from..to (epoch seconds; default: everything up to now), '
                         'from loop.db and usage.jsonl; the latest-starting limit spans (default 500).',
    'metrics.buckets': 'Task outcomes and cost (dollars) and credits per cycle, hour (UTC), day or month '
                       '(local time), with per-role totals. from/to: epoch seconds; default everything, '
                       'or the last 7 days for by=hour.',
    'docs.get': "One of the loop's plan documents (GOALS, PLAN or LEARNINGS) from the central loop worktree.",
    'repos.status': "Each central repo's branch, last commit, uncommitted files and commits ahead/behind "
                    'its upstream.',
    'status.report': 'The output of `10km status` for this loop: {code, stdout, stderr, secs}; '
                     'times out after 120 s.',
    'status.get': 'The status report of `10km status` as data (`10km status --json`): format, project, '
                  'generated_at, version (10km\'s version and main commit), loop, dispatcher, '
                  'budget, cycle and its tasks, sessions (active and waiting), the open issues assigned to the '
                  'operator (escalations; other_issues: the other open issues counted by assignee_role and '
                  'type), the answered issues the operator raised, schedules and repos. Times are ISO 8601 UTC, durations seconds. '
                  'Times out after 120 s.',
}

_JSON_TYPES = {'string': str, 'integer': int, 'number': (int, float), 'boolean': bool,
               'object': dict, 'array': list}


def _type_ok(v, t):
    if v is None:
        return t == 'null'
    if isinstance(v, bool) and t in ('integer', 'number'):
        return False
    return t != 'null' and isinstance(v, _JSON_TYPES[t])


def check_args(tool, schema, args):
    """M19: arguments against a tool's inputSchema (one level); ToolError naming the argument."""
    for k in schema.get('required', ()):
        if args.get(k) is None:
            raise ToolError(f'{tool}: missing required argument {k!r}')
    for k, p in schema['properties'].items():
        if k not in args or args[k] is None:
            continue
        v = args[k]
        if not _type_ok(v, p['type']):
            raise ToolError(f'{tool}: argument {k!r} must be of type {p["type"]}')
        if 'enum' in p and v not in p['enum']:
            raise ToolError(f'{tool}: argument {k!r} must be one of {", ".join(map(str, p["enum"]))}')
        if p['type'] == 'integer' and v < 0:
            raise ToolError(f'{tool}: argument {k!r} must not be negative')


def _schedule(r):
    """A schedules row as tools return it: times a list, enabled a boolean."""
    try:
        r['times'] = json.loads(r['times'])
    except (TypeError, ValueError):
        r['times'] = []
    r['enabled'] = bool(r['enabled'])
    return r


def _found(v, what, key):
    """M46: an unknown id is a tool error."""
    if v is None:
        raise ToolError(f'No {what} {key!r} in this loop.')
    return v


def _handlers(d):
    return {
        'loop.live': lambda a: d.live(),
        'loop.schema': lambda a: dict(zip(('user_version', 'supported', 'missing'), d.schema())),
        'cycles.list': lambda a: d.cycles_page(a),
        'cycles.get': lambda a: _found(d.cycle(a['id']), 'cycle', a['id']),
        'tasks.get': lambda a: _found(d.task(a['id']), 'task', a['id']),
        'issues.list': lambda a: d.issues_page(a),
        'issues.get': lambda a: _found(d.issue(a['id']), 'issue', a['id']),
        'schedules.list': lambda a: {'rows': d.schedules_list()},
        'schedules.get': lambda a: _found(d.schedule(a['name']), 'schedule', a['name']),
        'sessions.get': lambda a: _found(d.session(a['name']), 'session', a['name']),
        'sessions.search': lambda a: d.search(a),
        'sessions.worktrees': lambda a: d.worktrees(a['name'], min(MAX_COMMITS, a.get('max_commits', 50)),
                                                    min(MAX_FILES, a.get('max_files', 200))),
        'sessions.log': lambda a: d.agent_log(a['name'], tail=min(MAX_TAIL, max(1, a.get('tail_bytes') or 65536))),
        'sessions.terminal_read': lambda a: d.terminal_read(a['name'], a.get('offset') or 0,
                                                            min(MAX_TERMINAL, a.get('max_bytes', TERMINAL_DEFAULT))),
        'sessions.timeline': lambda a: d.timeline(a),
        'metrics.buckets': lambda a: d.metrics(a),
        'docs.get': lambda a: {'name': a['name'], 'text': d.doc(a['name'])},
        'repos.status': lambda a: {'repos': d.repos()},
        'status.report': lambda a: d.status_report(),
        'status.get': lambda a: d.status_get(),
        'gates.failures': lambda a: d.gate_failures(a.get('cycle'),
                                                    min(MAX_GATES, max(1, a.get('limit') or GATES_LIMIT)),
                                                    min(MAX_GATE_TAIL, a.get('tail_bytes', GATE_TAIL)),
                                                    a.get('session'), a.get('offset') or 0),
        'host.stats': lambda a: d.host_stats(),
    }


# tools/list order: the spec's table (§2 Tools), sessions.terminal_read (§4) after sessions.log.
ORDER = ('loop.live', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get', 'issues.list', 'issues.get',
         'schedules.list', 'schedules.get', 'sessions.get', 'sessions.search', 'sessions.worktrees', 'sessions.log',
         'sessions.terminal_read', 'sessions.timeline', 'metrics.buckets',
         'docs.get', 'repos.status', 'status.report', 'status.get', 'gates.failures', 'host.stats')


def read_tools(data):
    """The read tools over `data` (a LoopData), in tools/list order (M15, M41-M56).

    Each is {name, description, inputSchema, outputSchema, handler, write: False};
    handler(arguments) returns the structuredContent, or raises ToolError for an
    isError result (M19, M20, M46).
    """
    hs = _handlers(data)
    out = []
    for name in ORDER:
        def handler(arguments, name=name, h=hs[name]):
            if not isinstance(arguments, dict):
                raise ToolError(f'{name}: arguments must be an object')
            check_args(name, IN[name], arguments)
            return h(arguments)
        out.append({'name': name, 'description': DESCRIPTIONS[name], 'inputSchema': IN[name],
                    'outputSchema': OUT[name], 'handler': handler, 'write': False})
    return out
