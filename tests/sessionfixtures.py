"""A fixture loop with session worktrees, for sessions.worktrees and sessions.get's
`commits` (docs/requirements-mcp.md M84, M85). Standard library only:
tests/sdk_conformance.py may import it (through tests/mcpcalls.py) under the MCP
SDK's Python. Separate from tests/mtvfixtures.py, whose loops must stay as mtv 0.1's
golden files were made from.

make_loop(root) builds a loop root with .10km/loop.db and usage.jsonl, and central/
with two repos, made as 10km makes them (deterministic, as mtvfixtures' repos):

  central/loop   curated branch `main` (tenkm.curatedBranch, as 10km init records it)
  central/proj   curated branch `trunk` (tenkm.curatedBranch), checked out

and these sessions:

  ACTIVE   operator, active: a worktree of each repo on its own branch; in proj two
           commits, then the curated branch moved by one, and uncommitted files
           (modified, staged, untracked); loop clean, level with its curated branch
  WORKER   worker, active: one commit in loop, proj level with its curated branch
  BROKEN   operator, active: its directory has loop's worktree but not proj's; an
           interactive session whose agent has exited 0, with a small terminal.log
           (TERMINAL_LOG: text, colours, CR LF and a non-UTF-8 byte) for
           sessions.terminal_read (M97)
  REMOVED  operator, removed from loop.db: known from its usage line, with
           Loop-Session trailer commits on both curated branches
  TRAILERS operator, removed, known only from a trailer commit on proj's curated branch
  ONESHOT  operator, active, one-shot, no worktrees: its agent exited 3 (agent.json, M110)
  CANCELLED operator, cancelled and closed (H6): its row in loop.db (status cancelled,
           closed, ended 10:30), its usage line (kind one_shot), its branch kept in proj
           with one commit
"""
import json
import os
import sqlite3
import subprocess

import mtvfixtures
from mtvfixtures import _commit, _git, _init_repo

ACTIVE = 'operator-ada-a1b2'
WORKER = 'cycle1-worker1-dddd'
BROKEN = 'operator-bob-c3d4'
REMOVED = 'operator-cy-e5f6'
TRAILERS = 'operator-dee-g7h8'
ONESHOT = 'operator-fay-k1l2'
CANCELLED = 'operator-gus-m3n4'
TERMINAL_LOG = (b'fake agent ready\r\n\x1b[1;32mfake>\x1b[0m hello\r\necho: hello\r\n'
                b'fake> caf\xe9\r\n' + b'fake> exit 0\r\n')


def _write(path, text, mode='w'):
    with open(path, mode, encoding='utf-8', newline='\n') as f:
        f.write(text)


def _worktree(root, name, repo, base):
    path = os.path.join(root, name, repo)
    _git(os.path.join(root, 'central', repo), 'worktree', 'add', '-q', '-b', name, path, base)
    return path


def make_loop(root):
    dot = os.path.join(root, '.10km')
    os.makedirs(dot, exist_ok=True)
    con = sqlite3.connect(os.path.join(dot, 'loop.db'))
    con.execute('PRAGMA journal_mode=WAL')
    con.executescript(mtvfixtures.SCHEMA)
    x = con.execute
    x("insert into loop values (1, 1, 0, 0, 'execute', 0, null, '2026-11-22T12:00:00Z')")
    x("insert into cycles values (1, 'open', 'cycle1-planner-aaaa', '2026-11-22T08:00:00Z', 'PH5: sessions', "
      "null, null, null)")
    x("insert into tasks values ('t-1', 1, 1, 'worktrees', 'Do it.', 'cycle1-planner-aaaa', ?, null, 'active', "
      "'2026-11-22T08:05:00Z', '2026-11-22T08:10:00Z', null, null)", (WORKER,))
    for name, role, cycle in ((ACTIVE, 'operator', None), (WORKER, 'worker', 1), (BROKEN, 'operator', None),
                              (ONESHOT, 'operator', None)):
        x("insert into sessions values (?, ?, ?, 'active', null, ?, '2026-11-22T09:00:00Z', "
          "'2026-11-22T09:00:00Z')", (name, role, cycle, os.path.join(root, name)))
    con.commit()
    mtvfixtures.to_v3(con)
    mtvfixtures.to_v4(con)
    mtvfixtures.to_v5(con)
    x("update sessions set kind = 'interactive' where name = ?", (BROKEN,))   # R360: as created
    x("update sessions set kind = 'one_shot' where name = ?", (ONESHOT,))
    # As `10km session cancel` leaves it (H6): closed, cancelled, with its cost.
    x("insert into sessions (name, role, cycle, status, handle, working_directory, kind, started_at, ended_at, "
      "closed, cost_usd) values (?, 'operator', null, 'cancelled', 'process:1:x', ?, 'one_shot', '2026-11-22T10:00:00Z', "
      "'2026-11-22T10:30:00Z', 1, 0.25)", (CANCELLED, os.path.join(root, CANCELLED)))
    con.commit()
    con.close()
    usage = [{'cycle': None, 'role': 'operator', 'session': REMOVED, 'harness': 'claude',
              'recorded_at': '2026-11-21T10:00:00Z', 'duration_ms': 60_000, 'total_cost_usd': 0.75},
             {'cycle': None, 'role': 'operator', 'session': ACTIVE, 'harness': 'claude',
              'recorded_at': '2026-11-22T10:00:00Z', 'duration_ms': 60_000, 'total_cost_usd': 0.5},
             {'cycle': None, 'role': 'operator', 'session': CANCELLED, 'harness': 'claude',
              'recorded_at': '2026-11-22T10:30:00Z', 'duration_ms': 30_000, 'total_cost_usd': 0.25}]
    with open(os.path.join(dot, 'usage.jsonl'), 'w') as f:
        for r in usage:
            f.write(json.dumps(r) + '\n')

    central = os.path.join(root, 'central')
    loop = os.path.join(central, 'loop')
    _init_repo(loop)
    _commit(loop, {'GOALS.md': '# Goals\n'}, 'Goals for the loop', '2026-11-20T08:00:00+00:00')
    _commit(loop, {'PLAN.md': '# Plan\n'}, f'Plan, by {REMOVED}\n\nLoop-Session: {REMOVED}',
            '2026-11-21T08:00:00+00:00')
    proj = os.path.join(central, 'proj')
    _init_repo(proj)
    _git(proj, 'symbolic-ref', 'HEAD', 'refs/heads/trunk')
    _git(proj, 'config', 'tenkm.curatedBranch', 'trunk')
    _commit(proj, {'README.md': '# proj\n'}, 'Initial commit', '2026-11-20T09:00:00+00:00')
    _commit(proj, {'a.py': 'A = 1\n'}, f'Add a\n\nLoop-Session: {REMOVED}', '2026-11-21T09:00:00+00:00')
    _commit(proj, {'b.py': 'B = 1\n'}, f'Add b\n\nLoop-Session: {REMOVED}\nLoop-Session: {TRAILERS}',
            '2026-11-21T09:30:00+00:00')
    _commit(proj, {'c.py': 'C = 1\n'}, 'Add c\n\nLoop-Session: cycle0-worker1-zzzz',
            '2026-11-21T09:40:00+00:00')

    for repo in ('loop', 'proj'):
        _worktree(root, ACTIVE, repo, 'main' if repo == 'loop' else 'trunk')
    work = os.path.join(root, ACTIVE, 'proj')
    _commit(work, {'parser.py': 'def parse(s):\n    return s\n'}, 'Add the parser', '2026-11-22T10:00:00+00:00')
    _commit(work, {'parser.py': 'def parse(s):\n    return s.split()\n', 'README.md': '# proj\n\nParser.\n'},
            'Parser: split on spaces', '2026-11-22T11:00:00+00:00')
    _commit(proj, {'CHANGES.md': '- trunk moved\n'}, 'Fix on trunk', '2026-11-22T11:30:00+00:00')
    _write(os.path.join(work, 'parser.py'), '# wip\n', 'a')        # modified, uncommitted
    _write(os.path.join(work, 'staged.py'), 'S = 1\n')
    _git(work, 'add', 'staged.py')                                   # staged
    _write(os.path.join(work, 'notes.txt'), 'untracked\n')           # untracked

    for repo in ('loop', 'proj'):
        _worktree(root, WORKER, repo, 'main' if repo == 'loop' else 'trunk')
    _commit(os.path.join(root, WORKER, 'loop'), {'PLAN.md': '# Plan\n\n- more\n'}, 'Plan: more',
            '2026-11-22T12:00:00+00:00')

    _worktree(root, BROKEN, 'loop', 'main')   # no proj worktree
    broken = os.path.join(root, BROKEN)
    _write(os.path.join(broken, 'terminal.json'), json.dumps({'cols': 80, 'rows': 24, 'code': 0}))
    with open(os.path.join(broken, 'terminal.log'), 'wb') as f:
        f.write(TERMINAL_LOG)

    oneshot = os.path.join(root, ONESHOT)
    os.makedirs(oneshot)
    _write(os.path.join(oneshot, 'agent.json'), json.dumps(
        {'code': 3, 'started_at': '2026-11-22T09:00:00Z', 'exited_at': '2026-11-22T09:05:00Z'}))

    # As `10km session cancel` leaves it: the branch kept.
    _git(proj, 'branch', CANCELLED, 'trunk')
    _git(proj, 'checkout', '-q', CANCELLED)
    _commit(proj, {'d.py': 'D = 1\n'}, 'Add d', '2026-11-22T10:20:00+00:00')
    sha, at = subprocess.run(['git', '-C', proj, 'log', '-1', '--format=%H %ct'], capture_output=True,
                             text=True, check=True).stdout.split()
    _git(proj, 'checkout', '-q', 'trunk')
    return root
