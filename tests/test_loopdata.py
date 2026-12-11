"""Tests for tenkm.loopdata: the read-only data layer and tool definitions behind
the MCP read tools (docs/requirements-mcp.md M17, M35, M36, M41-M57, M68-M76, M113).

The fixture loops are mtv's (tests/mtvfixtures.py) and the reference outputs are
mtv 0.1's golden files (tests/golden_mtv/), compared under the same frozen time,
time zone and normalisation as mtv's tests/golden/generate.py.

Run: python3 -m unittest tests.test_loopdata
"""
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
sys.path.insert(0, os.path.dirname(TESTS))
from mtvfixtures import MTV01_ISSUE_IDS, make_loop  # noqa: E402
import sessionfixtures  # noqa: E402
from tenkm import loopdata  # noqa: E402
from tenkm.launchers import process  # noqa: E402
from tenkm.loopdata import LoopData, LoopUnavailable, Usage, read_tools  # noqa: E402
from tenkm.mcptools import ToolError  # noqa: E402

GOLDEN = os.path.join(TESTS, 'golden_mtv')
FIXTURES = ('fresh', 'basic', 'mixed', 'full')
# As mtv's tests/golden/generate.py: FROZEN_NOW, FROZEN_TZ and normalise().
FROZEN_NOW = 1795392000.0                 # 2026-11-23T00:00:00Z
FROZEN_TZ = 'EST5EDT,M3.2.0,M11.1.0'
ROOT_MARK, BOOL_MARK, NOW_MARK = '<ROOT>', '<bool>', '<now>'
BUDGET = 16 * 1024                        # M57
ALLOWED_KEYWORDS = {'type', 'properties', 'required', 'items', 'enum'}   # M17
TYPES = {'string', 'integer', 'number', 'boolean', 'object', 'array', 'null'}


def normalise(tool, value, root):
    """mtv's tests/golden/generate.py normalise(), unchanged."""
    roots = sorted({os.path.abspath(root), os.path.realpath(root)}, key=len, reverse=True)

    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                out[k] = BOOL_MARK if k == 'alive' and isinstance(x, bool) else walk(x)
            return out
        if isinstance(v, (list, tuple)):
            return [walk(x) for x in v]
        if isinstance(v, str):
            for r in roots:
                v = v.replace(r, ROOT_MARK)
            return v
        return v

    v = walk(value)
    if tool == 'sessions.timeline' and isinstance(v, dict):
        if v.get('start') == v.get('to'):
            v['start'] = NOW_MARK
        v['to'] = NOW_MARK
        for row in v.get('rows') or []:
            if row.get('active'):
                row['e'] = NOW_MARK
    return v


def dumps(value):
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def validate(value, schema, path='$'):
    """A small JSON Schema validator for what the schemas use (M17); returns error strings."""
    errs = []
    if 'type' in schema:
        types = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
        if not any(loopdata._type_ok(value, t) for t in types):
            return [f'{path}: {value!r:.60} is not {types}']
    if 'enum' in schema and value not in schema['enum']:
        errs.append(f'{path}: {value!r} not in {schema["enum"]}')
    if isinstance(value, dict):
        for k in schema.get('required', ()):
            if k not in value:
                errs.append(f'{path}: missing {k}')
        for k, sub in schema.get('properties', {}).items():
            if k in value:
                errs += validate(value[k], sub, f'{path}.{k}')
    if isinstance(value, list) and 'items' in schema:
        for i, x in enumerate(value):
            errs += validate(x, schema['items'], f'{path}[{i}]')
    return errs


def mtv01_imported(cycle):
    """M73's rule as mtv 0.1's page has it (mtv/static/index.html, cycle view):
    /^Imported from project history/i.test(headline || '') && !planner_session."""
    return (re.match(r'(?ia)Imported from project history', cycle.get('headline') or '') is not None
            and not cycle.get('planner_session'))


def _drop_imported(tool, cycle):
    """Check M73's `imported` on one cycle against 0.1's page rule, then remove it."""
    cycle = dict(cycle)
    if 'imported' not in cycle:
        raise AssertionError(f'{tool}: cycle {cycle.get("id")} has no imported field (M73)')
    flag = cycle.pop('imported')
    if flag is not mtv01_imported(cycle):
        raise AssertionError(f'{tool}: cycle {cycle.get("id")} imported={flag!r}, 0.1 page says '
                             f'{mtv01_imported(cycle)!r} (M73)')
    return cycle


def _drop_kind(got):
    """Check M85's `kind` (present exactly on operator sessions), then remove it."""
    got = dict(got)
    s = got['session']
    role = s['role'] if s else next((u['role'] for u in got['usage'] if u['role']), None)
    if (role == 'operator' or got.get('cancelled') is True) != ('kind' in got):
        raise AssertionError(f'sessions.get {got["name"]}: role {role!r}, kind '
                             f'{"present" if "kind" in got else "missing"} (M85)')
    if got.pop('kind', None) not in (None, 'one_shot', 'interactive'):
        raise AssertionError(f'sessions.get {got["name"]}: bad kind (M85)')
    return got


def _session_to_mtv01(r):
    """H4: a session row back to 0.1's: started_at and ended_at were created_at and
    updated_at (an active session's updated_at was its created_at); closed, cost_usd
    and credits are new."""
    if r is None:
        return None
    r = dict(r)
    r['created_at'] = r.pop('started_at')
    ended = r.pop('ended_at')
    r['updated_at'] = ended if ended is not None else r['created_at']
    for k in ('kind', 'closed', 'cost_usd', 'credits'):
        r.pop(k, None)
    order = ('name', 'role', 'cycle', 'status', 'handle', 'working_directory', 'created_at', 'updated_at', 'alive')
    return {k: r[k] for k in order if k in r}


def _issue_to_mtv01(r):
    """M41, R409: an issue's integer id back to the fixture's 0.1 id."""
    if not isinstance(r.get('id'), int) or isinstance(r['id'], bool):
        raise AssertionError(f'issue id {r.get("id")!r} is not an integer (M41, R409)')
    return {**r, 'id': MTV01_ISSUE_IDS[r['id']]}


def to_mtv01(tool, out):
    """A read tool's structuredContent back to mtv 0.1's value: the one place that undoes
    10km's stated differences from 0.1 (M41), for the golden comparison and PH4's parity test.

    - M41's wrappers, for tools whose 0.1 value isn't an object;
    - M73's `imported` on cycles.list rows and cycles.get, checked against 0.1's page rule
      (AssertionError if wrong or missing) and removed;
    - M85's `kind` on operator sessions' sessions.get, checked (present exactly for
      operator sessions, one of its values) and removed;
    - M85's `commits` on sessions.get (removed operator sessions), removed;
    - M110's `exit_code` and M111's `cancelled` (with cancelled_at, user, branches) on
      operator sessions' sessions.get, present exactly with `kind`, removed;
    - H4's session fields (loop.live's sessions, sessions.get's session) back to 0.1's;
    - M41's integer issue ids (R409) back to the fixtures' 0.1 ids (MTV01_ISSUE_IDS);
    - M118's loop.live `launch_backoff`, checked a list and removed;
    - M41's loop.live `loop` without `empty_cycles`, checked absent and given back as 0,
      its value in every fixture loop.
    """
    if tool == 'loop.live':
        counts = {k: v for k, v in out['counts'].items() if k != 'sessions'}       # M43's count is new
        if out['loop'] and ('empty_cycles' in out['loop'] or 'last_audit' in out['loop']):
            raise AssertionError('loop.live: loop has empty_cycles or last_audit (M41)')
        if 'audits' in out or 'audits' in counts or 'last_audit_at' in counts or \
                not isinstance(out.get('schedules'), list):
            raise AssertionError('loop.live: audits where schedules should be (M41, M115)')
        if not isinstance(out.get('launch_backoff'), list):
            raise AssertionError('loop.live: no launch_backoff list (M118)')
        out = {k: v for k, v in out.items() if k not in ('schedules', 'launch_backoff')}
        loop = {**out['loop'], 'empty_cycles': 0} if out['loop'] else out['loop']
        return {**out, 'counts': counts, 'loop': loop, 'sessions': [_session_to_mtv01(r) for r in out['sessions']],
                'escalations': [_issue_to_mtv01(r) for r in out['escalations']],
                'backlog': [_issue_to_mtv01(r) for r in out['backlog']]}
    if tool == 'issues.list':
        return {**out, 'rows': [_issue_to_mtv01(r) for r in out['rows']]}
    if tool == 'issues.get':
        return _issue_to_mtv01(out)
    if tool == 'sessions.get':
        out = {**out, 'session': _session_to_mtv01(out['session'])}
        outcome = ('exit_code', 'cancelled')
        if any((k in out) != ('kind' in out) for k in outcome):
            raise AssertionError(f'sessions.get {out["name"]}: exit_code and cancelled go with kind (M110, M111)')
        return {k: v for k, v in _drop_kind(out).items()
                if k not in ('commits', *outcome, 'cancelled_at', 'user', 'branches')}
    if tool == 'cycles.list':
        return {**out, 'rows': [_drop_imported(tool, r) for r in out['rows']]}
    if tool == 'cycles.get':
        return _drop_imported(tool, out)
    if tool == 'loop.schema':     # H9: schema 3 is 0.1's 2 with closed sessions; 4 numbers issues (R409);
        # 5 has schedules (R414)
        return [2 if out['user_version'] in (3, 4, 5) else out['user_version'], out['supported'], out['missing']]
    if tool == 'docs.get':
        return out['text']
    if tool == 'repos.status':
        return out['repos']
    return out


# M41: the parts of 0.1's output that 10km's schedules (R414) replaced: no tool or field
# gives them, so the golden files are compared without them.
GONE_TOOLS = ('audits.list', 'audits.get')


def golden_without_audits(stem, text):
    """A golden file's text without what audits gave (GONE_TOOLS): loop.live's audits,
    its counts' audits and last_audit_at, and its loop's last_audit."""
    if not stem.startswith('loop.live'):
        return text
    v = json.loads(text)
    v.pop('audits', None)
    for k in ('audits', 'last_audit_at'):
        v['counts'].pop(k, None)
    if v.get('loop'):
        v['loop'].pop('last_audit', None)
    return dumps(v)


def golden_call(stem):
    """(tool, arguments) for a golden file's stem: the call mtv's generate.py recorded."""
    for tool in sorted(loopdata.ORDER, key=len, reverse=True):
        if stem == tool:
            return tool, {}
        if stem.startswith(tool + '-'):
            arg = stem[len(tool) + 1:]
            key = {'cycles.get': 'id', 'tasks.get': 'id', 'issues.get': 'id',
                   'sessions.get': 'name', 'sessions.log': 'name', 'metrics.buckets': 'by',
                   'docs.get': 'name'}[tool]
            if tool == 'cycles.get':
                arg = int(arg)
            if tool == 'issues.get':      # M41, R409: 0.1's id to the issue's number
                arg = {v: k for k, v in MTV01_ISSUE_IDS.items()}.get(arg, 999999)
            return tool, {key: arg}
    raise AssertionError(f'no tool for golden file {stem}')


def sample_calls(data):
    """(tool, arguments) for every record of a loop, plus non-default parameters."""
    yield 'loop.live', {}
    yield 'loop.schema', {}
    yield 'cycles.list', {}
    yield 'cycles.list', {'q': 'work', 'limit': 2}
    for r in data.q('select id from cycles'):
        yield 'cycles.get', {'id': r['id']}
    for r in data.q('select id from tasks'):
        yield 'tasks.get', {'id': r['id']}
    yield 'issues.list', {}
    yield 'issues.list', {'type': 'escalation', 'status': 'open', 'q': 'licen'}
    for r in data.q('select id from issues'):
        yield 'issues.get', {'id': r['id']}
    yield 'schedules.list', {}
    for r in data.q('select name from schedules'):
        yield 'schedules.get', {'name': r['name']}
    data.usage.refresh()
    names = {r['name'] for r in data.q('select name from sessions')} | set(data.usage.by_session)
    for n in sorted(names):
        yield 'sessions.get', {'name': n}
        yield 'sessions.log', {'name': n}
    yield 'sessions.log', {'name': 'missing'}
    yield 'sessions.timeline', {}
    yield 'sessions.timeline', {'from': 0, 'to': FROZEN_NOW, 'limit': 1}
    for by in loopdata.BUCKETS:
        yield 'metrics.buckets', {'by': by}
        yield 'metrics.buckets', {'by': by, 'from': 0, 'to': FROZEN_NOW}
    for n in loopdata.DOCS:
        yield 'docs.get', {'name': n}
    yield 'repos.status', {}


def git(cwd, *a):
    subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, **testenv.GIT_ID, **testenv.HOST_GIT_OFF))


def setUpModule():
    global _OLD_TZ
    _OLD_TZ = os.environ.get('TZ')
    os.environ['TZ'] = FROZEN_TZ
    time.tzset()


def tearDownModule():
    if _OLD_TZ is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = _OLD_TZ
    time.tzset()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='loopdata-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch('time.time', return_value=FROZEN_NOW)
        p.start()
        self.addCleanup(p.stop)

    def loop(self, kind):
        root = os.path.join(self.tmp, kind)
        make_loop(root, kind)
        return root, LoopData(root)

    @staticmethod
    def tools(data):
        return {t['name']: t for t in read_tools(data)}

    def call(self, data, tool, **args):
        return self.tools(data)[tool]['handler'](args)


class TestGolden(Base):
    """M41: every read tool on every fixture loop equals mtv 0.1's golden file."""

    def test_every_golden_file(self):
        for kind in FIXTURES:
            root, data = self.loop(kind)
            tools = self.tools(data)
            d = os.path.join(GOLDEN, kind)
            stems = sorted(f[:-5] for f in os.listdir(d) if f.endswith('.json')
                           and not f.startswith(GONE_TOOLS))
            self.assertGreater(len(stems), 15)
            for stem in stems:
                with self.subTest(fixture=kind, file=stem):
                    tool, args = golden_call(stem)
                    with open(os.path.join(d, stem + '.json'), encoding='utf-8') as f:
                        want = golden_without_audits(stem, f.read())
                    if want == 'null\n':        # M46: unknown id is a tool error
                        with self.assertRaises(ToolError):
                            tools[tool]['handler'](args)
                        continue
                    got = to_mtv01(tool, tools[tool]['handler'](args))
                    self.assertEqual(dumps(normalise(tool, got, root)), want)

    def test_golden_tools_cover_spec_reads(self):
        for kind in ('basic', 'full'):
            stems = {golden_call(f[:-5])[0] for f in os.listdir(os.path.join(GOLDEN, kind))
                     if not f.startswith(GONE_TOOLS)}
            # status.report, status.get, sessions.search, sessions.worktrees,
            # sessions.terminal_read, schedules.*, gates.failures and host.stats have no mtv
            # 0.1 source; tested below,
            # in tests/test_status_json.py and in tests/test_terminal.py.
            self.assertEqual(stems | {'status.report', 'status.get', 'sessions.search', 'sessions.worktrees',
                                      'sessions.terminal_read', 'schedules.list', 'schedules.get',
                                      'gates.failures', 'host.stats'},
                             set(loopdata.ORDER), kind)

    def test_full_fixture_has_repos_and_docs(self):
        """M54, M55: the 'full' goldens hold real repos.status and docs.get content, so the
        byte comparison above proves them (the other fixtures have no central/)."""
        d = os.path.join(GOLDEN, 'full')
        with open(os.path.join(d, 'repos.status.json'), encoding='utf-8') as f:
            repos = json.load(f)
        self.assertEqual([(r['name'], r['branch'], r['ahead'], r['behind'], r['dirty']) for r in repos],
                         [('loop', 'main', 0, 0, 0), ('proj', 'feature/parser', 2, 1, 2)])
        for n in loopdata.DOCS:
            with open(os.path.join(d, f'docs.get-{n}.json'), encoding='utf-8') as f:
                self.assertTrue(json.load(f).startswith('# '), n)

    def test_to_mtv01_checks_imported(self):
        """M73: the golden transform fails when `imported` is missing or disagrees with 0.1's rule."""
        row = {'id': 1, 'headline': 'Imported from project history: x', 'planner_session': None}
        self.assertEqual(to_mtv01('cycles.get', {**row, 'imported': True}), row)
        for bad in (dict(row), {**row, 'imported': False}, {**row, 'planner_session': 'p', 'imported': True}):
            with self.subTest(cycle=bad), self.assertRaises(AssertionError):
                to_mtv01('cycles.list', {'total': 1, 'offset': 0, 'rows': [bad]})


class TestToolDefinitions(Base):
    def test_order_and_fields(self):
        _, data = self.loop('fresh')
        tools = read_tools(data)
        self.assertEqual([t['name'] for t in tools], [
            'loop.live', 'loop.schema', 'cycles.list', 'cycles.get', 'tasks.get', 'issues.list', 'issues.get',
            'schedules.list', 'schedules.get', 'sessions.get', 'sessions.search', 'sessions.worktrees', 'sessions.log',
            'sessions.terminal_read', 'sessions.timeline', 'metrics.buckets', 'docs.get', 'repos.status',
            'status.report', 'status.get', 'gates.failures', 'host.stats'])
        for t in tools:
            self.assertEqual(set(t), {'name', 'description', 'inputSchema', 'outputSchema', 'handler', 'write'})
            self.assertIs(t['write'], False)
            self.assertTrue(t['description'])
            self.assertEqual(t['inputSchema']['type'], 'object')
            self.assertEqual(t['outputSchema']['type'], 'object')   # structuredContent is an object

    def test_schemas_use_allowed_keywords_only(self):
        """M17: type, properties, required, items, enum and nullable types, nothing else."""
        def walk(s, path):
            self.assertIsInstance(s, dict, path)
            self.assertLessEqual(set(s), ALLOWED_KEYWORDS, path)
            if 'type' in s:
                types = s['type'] if isinstance(s['type'], list) else [s['type']]
                self.assertLessEqual(set(types), TYPES, path)
                if len(types) > 1:
                    self.assertEqual(len(types), 2, path)
                    self.assertIn('null', types, path)
            for k, sub in s.get('properties', {}).items():
                walk(sub, f'{path}.{k}')
            if 'items' in s:
                walk(s['items'], path + '[]')
            for k in s.get('required', ()):
                self.assertIn(k, s['properties'], path)
            if 'enum' in s:
                self.assertIsInstance(s['enum'], list)
        _, data = self.loop('fresh')
        for t in read_tools(data):
            walk(t['inputSchema'], t['name'] + ':in')
            walk(t['outputSchema'], t['name'] + ':out')

    def test_defaults(self):
        """M42: the spec's defaults (cycles/issues limit 20, tail_bytes 65536, timeline limit 500)."""
        root, data = self.loop('mixed')
        self.assertEqual(len(self.call(data, 'cycles.list')['rows']), 12)
        self.assertEqual(len(self.call(data, 'cycles.list', limit=5)['rows']), 5)
        page = self.call(data, 'cycles.list', offset=10, limit=5)
        self.assertEqual((page['total'], page['offset'], [r['id'] for r in page['rows']]), (12, 10, [2, 1]))
        with mock.patch.object(data, 'agent_log', wraps=data.agent_log) as al:
            self.call(data, 'sessions.log', name='x')
            self.call(data, 'sessions.log', name='x', tail_bytes=10)
        self.assertEqual([c.kwargs['tail'] for c in al.call_args_list], [65536, 10])
        self.assertEqual([r['name'] for r in self.call(data, 'schedules.list')['rows']], ['auditor'])

    def test_caps(self):
        """M112: a size above its cap is reduced to the cap, not refused."""
        root, data = self.loop('mixed')
        big = 10 ** 9
        self.assertEqual(loopdata.LoopData._page({'limit': big}), (0, loopdata.MAX_PAGE))
        self.assertEqual((loopdata.MAX_PAGE, loopdata.MAX_SPANS, loopdata.MAX_TAIL, loopdata.MAX_COMMITS,
                          loopdata.MAX_FILES, loopdata.MAX_TERMINAL), (500, 3000, 2_000_000, 1000, 5000, 1 << 20))
        _, basic = self.loop('basic')   # 'mixed' has no issues
        calls = ((data, 'cycles.list', {}), (basic, 'issues.list', {'type': 'all', 'status': 'all'}),
                 (data, 'sessions.timeline', {}))
        for d, tool, args in calls:
            with self.subTest(tool=tool):
                self.assertGreater(len(self.call(d, tool, limit=big, **args)['rows']), 2)
        # With the caps lowered, the same calls get as many rows as the cap.
        with mock.patch.object(loopdata, 'MAX_PAGE', 2), mock.patch.object(loopdata, 'MAX_SPANS', 2):
            for d, tool, args in calls:
                with self.subTest(tool=tool, capped=True):
                    self.assertEqual(len(self.call(d, tool, limit=big, **args)['rows']), 2)
        with mock.patch.object(data, 'agent_log', wraps=data.agent_log) as al:
            self.call(data, 'sessions.log', name='x', tail_bytes=big)
        self.assertEqual(al.call_args.kwargs['tail'], loopdata.MAX_TAIL)
        with mock.patch.object(data, 'terminal_read', return_value={}) as tr:
            self.call(data, 'sessions.terminal_read', name='x', max_bytes=big)
        self.assertEqual(tr.call_args.args[2], loopdata.MAX_TERMINAL)
        # sessions.worktrees' caps: TestSessionWorktrees.test_limits (M84).

    def test_bad_arguments_are_tool_errors(self):
        """M19: arguments failing the inputSchema give a ToolError naming the argument."""
        _, data = self.loop('basic')
        for tool, args, word in (('cycles.get', {}, 'id'), ('cycles.get', {'id': '1'}, 'id'),
                                 ('tasks.get', {'id': 3}, 'id'), ('cycles.list', {'limit': 'x'}, 'limit'),
                                 ('cycles.list', {'offset': -1}, 'offset'),
                                 ('metrics.buckets', {'by': 'week'}, 'by'), ('docs.get', {'name': 'README'}, 'name'),
                                 ('issues.list', {'status': 'closed'}, 'status'),
                                 ('sessions.log', {'name': 'x', 'tail_bytes': True}, 'tail_bytes')):
            with self.subTest(tool=tool, args=args):
                with self.assertRaises(ToolError) as cm:
                    self.call(data, tool, **args)
                self.assertIn(word, str(cm.exception))
        with self.assertRaises(ToolError):
            self.tools(data)['loop.live']['handler'](['not', 'an', 'object'])

    def test_unknown_ids(self):
        """M46: an unknown id is a tool error naming it."""
        _, data = self.loop('basic')
        for tool, key, v in (('cycles.get', 'id', 999), ('tasks.get', 'id', 'nope'), ('issues.get', 'id', 999),
                             ('schedules.get', 'name', 'nope'), ('sessions.get', 'name', 'nope')):
            with self.assertRaises(ToolError) as cm:
                self.call(data, tool, **{key: v})
            self.assertIn(str(v), str(cm.exception))


class TestIssueIds(Base):
    """M41, M46, M47, R409: issue ids are integers; the type filter is exact."""

    def test_fixture_issues_are_numbered_by_creation(self):  # R409, as the migration numbers them
        _, data = self.loop('basic')
        rows = data.q('select id, created_at from issues order by id')
        self.assertEqual([r['id'] for r in rows], sorted(MTV01_ISSUE_IDS))
        self.assertEqual([r['created_at'] for r in rows], sorted(r['created_at'] for r in rows))

    def test_ids_are_integers_in_and_out(self):  # M41 M46
        _, data = self.loop('basic')
        rows = self.call(data, 'issues.list', status='all')['rows']
        self.assertTrue(rows and all(type(r['id']) is int for r in rows))
        self.assertEqual(self.call(data, 'issues.get', id=rows[0]['id'])['id'], rows[0]['id'])
        live = self.call(data, 'loop.live')
        self.assertTrue(all(type(r['id']) is int for r in live['escalations'] + live['backlog']))
        self.assertNotIn('last_issue', live['loop'])  # M41: 0.1's loop row
        with self.assertRaises(ToolError):
            self.call(data, 'issues.get', id='2')

    def test_type_is_any_label_matched_exactly(self):  # M47 R174
        root, data = self.loop('basic')
        con = sqlite3.connect(os.path.join(root, '.10km', 'loop.db'))
        con.execute("insert into issues (id, type, title, assigner_role, severity, status, created_at) "
                    "values (5, 'question', 'A free label', 'operator', 'low', 'open', '2026-11-20T00:00:00Z')")
        con.commit()
        con.close()
        ids = lambda **a: [r['id'] for r in self.call(data, 'issues.list', status='all', **a)['rows']]
        self.assertEqual(ids(type='question'), [5])
        self.assertEqual(ids(type='quest'), [])
        self.assertEqual(sorted(ids(type='all')), [1, 2, 3, 4, 5])
        self.assertEqual(sorted(ids()), [1, 2, 3, 4, 5])


class TestOutputSchemas(Base):
    """M16: every read tool's result conforms to its outputSchema, on every fixture."""

    def test_results_conform(self):
        for kind in FIXTURES:
            _, data = self.loop(kind)
            tools = self.tools(data)
            for tool, args in sample_calls(data):
                with self.subTest(fixture=kind, tool=tool, args=args):
                    out = tools[tool]['handler'](args)
                    self.assertEqual(validate(out, tools[tool]['outputSchema']), [])
                    json.dumps(out)


class TestPayloadBudget(Base):
    def test_defaults_under_16k(self):
        """M57: each read tool at default parameters returns under 16 KB of JSON on every fixture."""
        for kind in FIXTURES:
            _, data = self.loop(kind)
            tools = self.tools(data)
            data.usage.refresh()
            args = {'cycles.get': {'id': 12 if kind == 'mixed' else 1}, 'tasks.get': {'id': 'r-12'},
                    'issues.get': {'id': 'e1-0000'}, 'schedules.get': {'name': 'auditor'},
                    'sessions.get': {'name': 'cycle3-worker1-cccc'}, 'sessions.log': {'name': 'cycle3-worker1-cccc'},
                    'docs.get': {'name': 'GOALS'}}
            for name, t in tools.items():
                if name == 'status.report':
                    continue        # 10km status's text; its size is the status report's
                with self.subTest(fixture=kind, tool=name):
                    try:
                        out = t['handler'](args.get(name, {}))
                    except ToolError:
                        continue
                    # M57, M114: status.get is exempt from the budget; reasonable, though
                    limit = 4 * BUDGET if name == 'status.get' else BUDGET
                    self.assertLess(len(json.dumps(out).encode()), limit)


class SessionsBase(Base):
    """tests/sessionfixtures.py's loop: session worktrees and trailer commits."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, 'sessions')
        sessionfixtures.make_loop(self.root)
        self.data = LoopData(self.root)

    def rev(self, repo, ref):
        return subprocess.run(['git', '-C', os.path.join(self.root, 'central', repo), 'rev-parse', ref],
                              capture_output=True, text=True, check=True).stdout.strip()


@testenv.slow
class TestSessionSearch(SessionsBase):
    """M113: sessions.search over open and closed sessions (sessionfixtures' loop: four
    open sessions and CANCELLED, closed, $0.25)."""

    def search(self, **a):
        out = self.call(self.data, 'sessions.search', **a)
        self.assertEqual(validate(out, self.tools(self.data)['sessions.search']['outputSchema']), [])
        return out

    def test_open_and_closed_newest_first_with_totals(self):  # M113 M69
        out = self.search()
        names = [r['name'] for r in out['rows']]
        self.assertEqual(out['total'], 5)
        self.assertEqual(names[0], sessionfixtures.CANCELLED)           # started latest
        self.assertEqual(out['totals'], {'cost_usd': 0.25, 'credits': None})
        self.assertNotIn('agent_log', out['rows'][0])
        self.assertIs(out['rows'][0]['closed'], True)

    def test_filters(self):  # M113
        self.assertEqual([r['name'] for r in self.search(closed=True)['rows']], [sessionfixtures.CANCELLED])
        self.assertEqual(self.search(closed=False)['total'], 4)
        self.assertEqual([r['name'] for r in self.search(role='worker')['rows']], [sessionfixtures.WORKER])
        self.assertEqual(self.search(status='cancelled')['total'], 1)
        self.assertEqual(self.search(status='all', role='all')['total'], 5)
        self.assertEqual(self.search(cycle=1)['total'], 1)
        self.assertEqual([r['name'] for r in self.search(q='GUS')['rows']], [sessionfixtures.CANCELLED])
        self.assertEqual(self.search(q="x' or '1'='1")['total'], 0)
        start = loopdata.ts('2026-11-22T10:00:00Z')
        self.assertEqual([r['name'] for r in self.search(**{'from': start})['rows']], [sessionfixtures.CANCELLED])
        self.assertEqual(self.search(to=start - 1)['total'], 4)
        self.assertEqual(self.search(closed=False)['totals'], {'cost_usd': None, 'credits': None})

    def test_paging(self):  # M113 M112
        page = self.search(offset=1, limit=2)
        self.assertEqual((page['total'], page['offset'], len(page['rows'])), (5, 1, 2))
        self.assertEqual(page['totals']['cost_usd'], 0.25)              # over every match, not the page
        self.assertEqual(len(self.search(limit=10 ** 6)['rows']), 5)    # capped at 1000, not refused
        self.assertEqual(len(self.search(limit=0)['rows']), 1)
        with self.assertRaises(loopdata.ToolError):                     # negative: refused (M19)
            self.search(offset=-1)

    def test_a_closed_sessions_kept_log(self):  # M51 R354
        con = sqlite3.connect(os.path.join(self.root, '.10km', 'loop.db'))
        log = '...\n' + '\n'.join(json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': f'line {i}'}]}}) for i in range(5)) + '\nplain end\n'
        con.execute('update sessions set agent_log = ? where name = ?', (log, sessionfixtures.CANCELLED))
        con.commit()
        con.close()
        out = self.call(self.data, 'sessions.log', name=sessionfixtures.CANCELLED)
        self.assertEqual(out['exists'], True)
        self.assertEqual([e['t'] for e in out['events']], ['...'] + [f'line {i}' for i in range(5)] + ['plain end'])
        tail = self.call(self.data, 'sessions.log', name=sessionfixtures.CANCELLED, tail_bytes=20)
        self.assertIs(tail['truncated'], True)
        self.assertEqual([e['t'] for e in tail['events']], ['plain end'])   # cut at a line start
        self.assertEqual(self.call(self.data, 'sessions.log', name=sessionfixtures.REMOVED)['exists'], False)

    def test_a_closed_kiro_sessions_kept_summary(self):  # M51 R367
        with open(os.path.join(TESTS, 'fixtures', 'kiro-acp-run.jsonl')) as f:
            log = f.read().splitlines()[-1] + '\n'
        con = sqlite3.connect(os.path.join(self.root, '.10km', 'loop.db'))
        con.execute('update sessions set agent_log = ? where name = ?', (log, sessionfixtures.CANCELLED))
        con.commit()
        con.close()
        out = self.call(self.data, 'sessions.log', name=sessionfixtures.CANCELLED)
        self.assertEqual(out['events'], [{'k': 'result', 't': 'I merged cycle 5.\n\n**Test server:** up.',
                                          'cost': None, 'ms': None, 'turns': None, 'credits': None}])

    def test_an_older_database_is_refused(self):  # R359 M44
        con = sqlite3.connect(os.path.join(self.root, '.10km', 'loop.db'))
        con.execute('pragma user_version = 2')
        con.commit()
        con.close()
        with self.assertRaises(loopdata.LoopUnavailable) as e:
            self.call(self.data, 'loop.live')
        self.assertIn('schema version 2', str(e.exception))
        self.assertEqual(self.call(self.data, 'loop.schema')['supported'], False)

    def test_usage_sums_per_row(self):  # M113: runs and summed figures, no commit counts
        rows = {r['name']: r for r in self.search(limit=100)['rows']}
        self.assertEqual(rows[sessionfixtures.ACTIVE]['usage'],
                         {'runs': 1, 'duration_ms': 60000, 'num_turns': None, 'input_tokens': None,
                          'output_tokens': None})
        self.assertEqual(rows[sessionfixtures.WORKER]['usage']['runs'], 0)
        self.assertNotIn('commits', rows[sessionfixtures.CANCELLED])
        with open(os.path.join(self.root, '.10km', 'usage.jsonl'), 'a') as f:
            f.write(json.dumps({'session': sessionfixtures.ACTIVE, 'role': 'operator', 'duration_ms': 1000,
                                'num_turns': 3, 'input_tokens': 10, 'output_tokens': 7,
                                'recorded_at': '2026-11-22T11:00:00Z'}) + '\n')
        u = {r['name']: r for r in self.search(limit=100)['rows']}[sessionfixtures.ACTIVE]['usage']
        self.assertEqual(u, {'runs': 2, 'duration_ms': 61000, 'num_turns': 3, 'input_tokens': 10, 'output_tokens': 7})

    def test_a_default_page_of_many_sessions_is_under_16k(self):  # M57 M113
        con = sqlite3.connect(os.path.join(self.root, '.10km', 'loop.db'))
        names = [f'cycle{200 + i}-worker{1 + i % 3}-{i:08d}' for i in range(60)]
        con.executemany("insert into sessions (name, role, cycle, status, handle, working_directory, started_at, "
                        "ended_at, closed, cost_usd) values (?, 'worker', ?, 'done', 'process:123456:Thu Nov 26 '"
                        "'10:00:00 2026', ?, '2026-11-26T10:00:00Z', '2026-11-26T10:45:00Z', 1, 1.2345)",
                        [(n, 200 + i, os.path.join(self.root, n)) for i, n in enumerate(names)])
        con.commit()
        con.close()
        with open(os.path.join(self.root, '.10km', 'usage.jsonl'), 'a') as f:
            for n in names:
                f.write(json.dumps({'session': n, 'role': 'worker', 'duration_ms': 2_700_000, 'num_turns': 123,
                                    'input_tokens': 1_234_567, 'output_tokens': 98_765,
                                    'recorded_at': '2026-11-26T10:45:00Z'}) + '\n')
        out = self.search()
        self.assertEqual((len(out['rows']), out['total']), (20, 65))
        self.assertLess(len(json.dumps(out).encode()), BUDGET)
        self.assertEqual(out['rows'][0]['usage']['num_turns'], 123)

    def test_non_finite_usage_is_skipped(self):  # M113
        with open(os.path.join(self.root, '.10km', 'usage.jsonl'), 'a') as f:
            f.write('{"session": "%s", "duration_ms": NaN, "num_turns": Infinity, "input_tokens": 5}\n'
                    % sessionfixtures.ACTIVE)
        u = {r['name']: r for r in self.search(limit=100)['rows']}[sessionfixtures.ACTIVE]['usage']
        self.assertEqual((u['runs'], u['duration_ms'], u['num_turns'], u['input_tokens']), (2, 60000, None, 5))
        json.dumps(u, allow_nan=False)

    def test_open_sessions_only_in_loop_live(self):  # M43
        live = self.call(self.data, 'loop.live')
        names = {s['name'] for s in live['sessions']}
        self.assertEqual(live['counts']['sessions'], self.search()['total'])      # open and closed: 5
        self.assertEqual(live['counts']['sessions'], 5)
        self.assertEqual(len(names), 4)
        self.assertNotIn(sessionfixtures.CANCELLED, names)


@testenv.slow
class TestSessionWorktrees(SessionsBase):
    """M84: sessions.worktrees, per repo, on a session with commits, uncommitted files
    and a moved curated branch."""

    def test_commits_files_and_moved_main(self):
        out = self.call(self.data, 'sessions.worktrees', name=sessionfixtures.ACTIVE)
        self.assertEqual(validate(out, self.tools(self.data)['sessions.worktrees']['outputSchema']), [])
        wd = os.path.join(self.root, sessionfixtures.ACTIVE)
        self.assertEqual((out['name'], out['working_directory']), (sessionfixtures.ACTIVE, wd))
        loop, proj = out['repos']
        self.assertEqual([loop['repo'], proj['repo']], ['loop', 'proj'])   # cfg.repos() order
        self.assertEqual(proj['path'], os.path.join(wd, 'proj'))
        self.assertEqual(proj['branch'], sessionfixtures.ACTIVE)
        self.assertEqual(proj['curated_branch'], 'trunk')                    # tenkm.curatedBranch
        self.assertEqual(proj['curated_commit'], self.rev('proj', 'trunk'))  # moved after branching
        self.assertEqual(proj['head'], self.rev('proj', sessionfixtures.ACTIVE))
        self.assertEqual([c['subject'] for c in proj['commits']], ['Parser: split on spaces', 'Add the parser'])
        self.assertEqual(proj['commits'][0]['sha'], proj['head'])
        self.assertEqual(proj['commits'][1]['time'], 1795341600)          # 2026-11-22T10:00:00Z
        self.assertEqual((proj['ahead'], proj['behind'], proj['commits_truncated']), (2, 1, False))
        self.assertEqual(proj['files'], [' M parser.py', 'A  staged.py', '?? notes.txt'])  # porcelain, as is
        self.assertEqual((proj['files_total'], proj['files_truncated']), (3, False))
        self.assertEqual(proj['diffstat'], {
            'files': 2, 'insertions': 4, 'deletions': 0, 'truncated': False,
            'rows': [{'path': 'README.md', 'insertions': 2, 'deletions': 0},
                     {'path': 'parser.py', 'insertions': 2, 'deletions': 0}]})   # committed, since merge base
        self.assertEqual(loop['curated_branch'], 'main')                     # tenkm.curatedBranch
        self.assertEqual((loop['ahead'], loop['behind'], loop['commits'], loop['files']), (0, 0, [], []))
        self.assertEqual(loop['diffstat']['files'], 0)

    def test_any_session_with_worktrees(self):
        out = self.call(self.data, 'sessions.worktrees', name=sessionfixtures.WORKER)
        loop, proj = out['repos']
        self.assertEqual(([c['subject'] for c in loop['commits']], loop['ahead'], loop['behind']),
                         (['Plan: more'], 1, 0))
        self.assertEqual((proj['ahead'], proj['behind']), (0, 0))

    def test_limits(self):
        name = sessionfixtures.ACTIVE
        proj = self.call(self.data, 'sessions.worktrees', name=name, max_commits=1, max_files=1)['repos'][1]
        self.assertEqual(([c['subject'] for c in proj['commits']], proj['ahead'], proj['commits_truncated']),
                         (['Parser: split on spaces'], 2, True))
        self.assertEqual((proj['files'], proj['files_total'], proj['files_truncated']), ([' M parser.py'], 3, True))
        self.assertEqual((len(proj['diffstat']['rows']), proj['diffstat']['files'], proj['diffstat']['truncated']),
                         (1, 2, True))
        proj = self.call(self.data, 'sessions.worktrees', name=name, max_commits=0, max_files=0)['repos'][1]
        self.assertEqual((proj['commits'], proj['files'], proj['ahead'], proj['files_total']), ([], [], 2, 3))
        with mock.patch.object(self.data, 'worktrees', wraps=self.data.worktrees) as w:
            self.call(self.data, 'sessions.worktrees', name=name)
            self.call(self.data, 'sessions.worktrees', name=name, max_commits=10 ** 9, max_files=10 ** 9)
        self.assertEqual([c.args[1:] for c in w.call_args_list],
                         [(50, 200), (loopdata.MAX_COMMITS, loopdata.MAX_FILES)])   # M42 defaults, caps
        for args, word in (({'max_commits': -1}, 'max_commits'), ({'max_files': 'x'}, 'max_files'), ({}, 'name')):
            with self.subTest(args=args), self.assertRaises(ToolError) as cm:
                self.call(self.data, 'sessions.worktrees', **({'name': name} if args else {}), **args)
            self.assertIn(word, str(cm.exception))

    def test_unknown_session_or_missing_worktree_is_an_error(self):
        """M46: unknown (or removed) sessions, and a missing worktree or directory, are tool errors."""
        for name, words in (('nope', ['nope']), (sessionfixtures.REMOVED, [sessionfixtures.REMOVED]),
                            (sessionfixtures.BROKEN, ['proj', "doesn't exist"])):
            with self.subTest(name=name), self.assertRaises(ToolError) as cm:
                self.call(self.data, 'sessions.worktrees', name=name)
            for word in words:
                self.assertIn(word, str(cm.exception))
        shutil.rmtree(os.path.join(self.root, sessionfixtures.WORKER))
        with self.assertRaises(ToolError) as cm:
            self.call(self.data, 'sessions.worktrees', name=sessionfixtures.WORKER)
        self.assertIn('directory', str(cm.exception))
        with self.assertRaises(LoopUnavailable):
            self.call(LoopData(os.path.join(self.tmp, 'never-run')), 'sessions.worktrees', name='x')

    def test_defaults_under_16k(self):
        """M57: sessions.worktrees and sessions.get (with commits) at their defaults."""
        for tool, name in (('sessions.worktrees', sessionfixtures.ACTIVE), ('sessions.get', sessionfixtures.REMOVED)):
            with self.subTest(tool=tool):
                self.assertLess(len(json.dumps(self.call(self.data, tool, name=name)).encode()), BUDGET)

    def test_reads_only(self):
        """M84: read-only git: no ref, index or worktree file changes, even after files are touched."""
        def snapshot():
            out = {}
            for top in (os.path.join(self.root, 'central'), os.path.join(self.root, sessionfixtures.ACTIVE)):
                for d, _, files in os.walk(top):
                    for f in files:
                        st = os.stat(os.path.join(d, f))
                        out[os.path.join(d, f)] = (st.st_size, st.st_mtime_ns)
            return out
        # A stale index: git status would rewrite it, unless told not to take optional locks.
        readme = os.path.join(self.root, sessionfixtures.ACTIVE, 'proj', 'README.md')
        os.utime(readme, (time.time() + 5, time.time() + 5))
        before = snapshot()
        self.call(self.data, 'sessions.worktrees', name=sessionfixtures.ACTIVE)
        self.assertEqual(snapshot(), before)


@testenv.slow
class TestOperatorCommits(SessionsBase):
    """M85: sessions.get's `commits` for an operator session whose record was removed (M71)."""

    def test_removed_operator_session_has_its_trailer_commits(self):
        out = self.call(self.data, 'sessions.get', name=sessionfixtures.REMOVED)
        self.assertEqual(validate(out, self.tools(self.data)['sessions.get']['outputSchema']), [])
        self.assertIsNone(out['session'])
        self.assertEqual(len(out['usage']), 1)
        self.assertEqual([(c['repo'], c['subject']) for c in out['commits']],
                         [('loop', f'Plan, by {sessionfixtures.REMOVED}'), ('proj', 'Add b'), ('proj', 'Add a')])
        self.assertEqual(out['commits'][0], {'repo': 'loop', 'sha': self.rev('loop', 'main'),
                                             'subject': f'Plan, by {sessionfixtures.REMOVED}',
                                             'time': 1795248000})   # 2026-11-21T08:00:00Z
        # As `10km metrics` counts them.
        from tenkm import metrics
        counts, _ = metrics.commits_by_session(self.data.config)
        self.assertEqual(counts[sessionfixtures.REMOVED], {'loop': 1, 'proj': 2})

    def test_known_only_from_trailers(self):
        out = self.call(self.data, 'sessions.get', name=sessionfixtures.TRAILERS)
        self.assertEqual((out['session'], out['usage'], out['task']), (None, [], None))
        self.assertEqual([c['subject'] for c in out['commits']], ['Add b'])

    def test_no_commits_while_in_loop_db_or_for_other_roles(self):
        out = self.call(self.data, 'sessions.get', name=sessionfixtures.ACTIVE)
        self.assertEqual(out['session']['role'], 'operator')
        self.assertNotIn('commits', out)
        self.assertNotIn('commits', self.call(self.data, 'sessions.get', name=sessionfixtures.WORKER))
        _, basic = self.loop('basic')
        self.assertNotIn('commits', self.call(basic, 'sessions.get', name='cycle1-planner-aaaa'))  # removed worker
        for name in ('operator-nobody-0000', 'cycle0-worker1-zzzz'):    # no record, usage or task
            with self.subTest(name=name), self.assertRaises(ToolError):
                self.call(self.data, 'sessions.get', name=name)

    def test_to_mtv01_drops_commits(self):
        out = self.call(self.data, 'sessions.get', name=sessionfixtures.REMOVED)
        self.assertEqual(set(to_mtv01('sessions.get', out)), {'session', 'usage', 'task', 'name'})


@testenv.slow
class TestSessionOutcome(SessionsBase):
    """M110's exit_code and M111's cancelled on sessions.get (sessionfixtures' loop)."""

    def get(self, name):
        out = self.call(self.data, 'sessions.get', name=name)
        self.assertEqual(validate(out, self.tools(self.data)['sessions.get']['outputSchema']), [])
        return out

    def test_exit_code_of_operator_sessions(self):  # M110
        self.assertEqual(self.get(sessionfixtures.ONESHOT)['exit_code'], 3)      # agent.json
        self.assertEqual(self.get(sessionfixtures.BROKEN)['exit_code'], 0)       # terminal.json
        self.assertIsNone(self.get(sessionfixtures.ACTIVE)['exit_code'])         # no kind: unknown
        self.assertIsNone(self.get(sessionfixtures.REMOVED)['exit_code'])        # no directory
        self.assertNotIn('exit_code', self.get(sessionfixtures.WORKER))          # other roles: none
        status = os.path.join(self.root, sessionfixtures.ONESHOT, 'agent.json')
        for bad in ('{"code": null}', '{"code": true}', '{"code": "3"}', '[3]', 'not json', ''):
            with self.subTest(agent_json=bad):
                with open(status, 'w') as f:
                    f.write(bad)
                self.assertIsNone(self.get(sessionfixtures.ONESHOT)['exit_code'])
        os.remove(status)
        os.symlink(os.path.join(self.root, sessionfixtures.BROKEN, 'terminal.json'), status)
        self.assertIsNone(self.get(sessionfixtures.ONESHOT)['exit_code'])        # not followed

    def test_cancelled_session(self):  # H6, M81: a closed, cancelled operator session
        out = self.get(sessionfixtures.CANCELLED)
        self.assertEqual((out['session']['status'], out['session']['closed'], out['session']['cost_usd']),
                         ('cancelled', True, 0.25))
        self.assertEqual((out['cancelled'], out['cancelled_at'], out['user'], out['kind'], out['exit_code']),
                         (True, '2026-11-22T10:30:00Z', 'gus', 'one_shot', None))
        sha = self.rev('proj', sessionfixtures.CANCELLED)
        self.assertEqual(out['branches'], [{'repo': 'proj', 'branch': sessionfixtures.CANCELLED, 'sha': sha,
                                            'subject': 'Add d', 'time': out['branches'][0]['time']}])
        self.assertIsInstance(out['branches'][0]['time'], int)
        self.assertEqual(out['commits'], [])        # merged nothing: told apart by cancelled
        for name in (sessionfixtures.REMOVED, sessionfixtures.ACTIVE, sessionfixtures.ONESHOT):
            with self.subTest(name=name):
                out = self.get(name)
                self.assertIs(out['cancelled'], False)
                self.assertNotIn('branches', out)
        self.assertNotIn('cancelled', self.get(sessionfixtures.WORKER))

    def test_cancelled_without_a_usage_line(self):  # R355 R360: its record keeps its kind
        os.remove(os.path.join(self.root, '.10km', 'usage.jsonl'))
        out = self.get(sessionfixtures.CANCELLED)
        self.assertEqual((out['cancelled'], out['kind'], out['usage']), (True, 'one_shot', []))
        self.assertEqual(set(to_mtv01('sessions.get', out)), {'session', 'usage', 'task', 'name'})

    def test_to_mtv01_drops_them(self):  # mtv 0.1 parity (M41)
        for name in (sessionfixtures.CANCELLED, sessionfixtures.ONESHOT):
            with self.subTest(name=name):
                self.assertEqual(set(to_mtv01('sessions.get', self.get(name))), {'session', 'usage', 'task', 'name'})

    def test_terminal_read_defaults_under_16k(self):  # M97, M57
        wd = os.path.join(self.root, sessionfixtures.BROKEN)
        with open(os.path.join(wd, 'terminal.log'), 'wb') as f:
            f.write(os.urandom(40 * 1024))
        out = self.call(self.data, 'sessions.terminal_read', name=sessionfixtures.BROKEN)
        self.assertEqual((out['offset'], loopdata.TERMINAL_DEFAULT), (8192, 8192))
        self.assertLess(len(json.dumps(out).encode()), BUDGET)
        out = self.call(self.data, 'sessions.terminal_read', name=sessionfixtures.BROKEN, max_bytes=1 << 30)
        self.assertEqual(out['offset'], 40 * 1024)       # the cap (1 MB) is above the file


@testenv.slow
class TestReposAndDocs(Base):
    def test_repos_status(self):
        """M55: each central repo's branch, last commit, dirty files, ahead and behind; a folder
        that isn't a repo is skipped. The 'full' fixture; its golden file has the exact values."""
        root, data = self.loop('full')
        repos = self.call(data, 'repos.status')['repos']
        self.assertTrue(os.path.isdir(os.path.join(root, 'central', 'notes')))
        self.assertEqual([r['name'] for r in repos], ['loop', 'proj'])
        lp, pp = repos
        self.assertEqual((lp['branch'], lp['message'], lp['dirty'], lp['ahead'], lp['behind']),
                         ('main', 'Plan and learnings', 0, 0, 0))
        self.assertIsInstance(lp['when'], int)
        self.assertEqual(len(lp['commit']), 7)
        self.assertEqual((pp['branch'], pp['message'], pp['dirty'], pp['ahead'], pp['behind']),
                         ('feature/parser', 'Parser: split on spaces', 2, 2, 1))
        self.assertEqual(self.call(data, 'loop.live')['repos'], repos)

    def test_repos_cached(self):
        root, data = self.loop('full')
        first = data.repos()
        git(os.path.join(root, 'central', 'proj'), 'commit', '-q', '--allow-empty', '-m', 'Later')
        self.assertEqual(data.repos(), first)
        self.assertEqual(data.repos(max_age=0)[1]['message'], 'Later')

    def test_docs_get(self):
        """M54: the document from central/loop; '' when it is missing."""
        root, data = self.loop('full')
        self.assertEqual(self.call(data, 'docs.get', name='LEARNINGS'),
                         {'name': 'LEARNINGS', 'text': '# Learnings\n\n1. Run the gate before reporting.\n'})
        self.assertIn('—', self.call(data, 'docs.get', name='GOALS')['text'])     # UTF-8 read as such
        os.remove(os.path.join(root, 'central', 'loop', 'PLAN.md'))
        self.assertEqual(self.call(data, 'docs.get', name='PLAN')['text'], '')


class TestStatusReport(Base):
    def stub(self, body):
        p = os.path.join(self.tmp, 'stub-10km')
        with open(p, 'w') as f:
            f.write(body)
        return p

    def test_runs_10km_status(self):
        """M56: {code, stdout, stderr, secs} of `10km status`, with LOOP_ROOT the loop's root."""
        root, _ = self.loop('basic')
        stub = self.stub('import os, sys\nprint(sys.argv[1:], os.environ["LOOP_ROOT"])\n'
                         'print("warn", file=sys.stderr)\nsys.exit(3)\n')
        out = self.call(LoopData(root, tenkm=stub), 'status.report')
        self.assertEqual((out['code'], out['stdout'], out['stderr']), (3, f"['status'] {root}\n", 'warn\n'))
        self.assertIsInstance(out['secs'], float)
        self.assertEqual(validate(out, loopdata.OUT['status.report']), [])

    def test_status_get_runs_10km_status_json(self):
        """M114: the object `10km status --json` prints, for the loop's root."""
        root, _ = self.loop('basic')
        stub = self.stub('import json, os, sys\n'
                         'print(json.dumps({"argv": sys.argv[1:], "root": os.environ["LOOP_ROOT"]}))\n')
        self.assertEqual(self.call(LoopData(root, tenkm=stub), 'status.get'),
                         {'argv': ['status', '--json'], 'root': root})

    def test_status_get_output_truncated(self):
        """M114: output over status.get's cap is a tool error that says so."""
        root, _ = self.loop('basic')
        stub = self.stub('import sys\nsys.stdout.write("{" + " " * 300 + "}")\n')
        with mock.patch.object(loopdata, 'STATUS_JSON_CAP', 100), self.assertRaises(ToolError) as cm:
            self.call(LoopData(root, tenkm=stub), 'status.get')
        self.assertIn('output truncated', str(cm.exception))
        with mock.patch.object(loopdata, 'STATUS_JSON_CAP', 1000):   # under it: whole
            self.assertEqual(self.call(LoopData(root, tenkm=stub), 'status.get'), {})

    def test_status_get_errors(self):
        """M114: a non-zero exit, output that isn't a JSON object, or a time-out is a tool error."""
        root, _ = self.loop('basic')
        for body, words in (('import sys\nprint("{}")\nprint("bad", file=sys.stderr)\nsys.exit(3)\n',
                             'exited 3: bad'),
                            ('print("Loop: running")\n', 'no JSON object'),
                            ('print("[1, 2]")\n', 'no JSON object')):
            with self.subTest(body=body), self.assertRaises(ToolError) as cm:
                self.call(LoopData(root, tenkm=self.stub(body)), 'status.get')
            self.assertIn(words, str(cm.exception))
        with self.assertRaises(ToolError) as cm:
            LoopData(root, tenkm=self.stub('import time\ntime.sleep(60)\n'), status_timeout=0.5).status_get()
        self.assertIn('timed out', str(cm.exception))

    def test_real_10km_status_json(self):
        """M114, R394: this checkout's `10km status --json` on each fixture conforms to the outputSchema."""
        for kind in FIXTURES:
            with self.subTest(fixture=kind):
                root, data = self.loop(kind)
                out = self.call(data, 'status.get')
                self.assertEqual(validate(out, loopdata.OUT['status.get']), [])
                self.assertEqual(out['format'], 3)

    def test_timeout(self):
        """M56: killed after the time-out (120 s by default)."""
        self.assertEqual(loopdata.STATUS_TIMEOUT, 120)
        root, _ = self.loop('basic')
        stub = self.stub('import time\ntime.sleep(60)\n')
        t0 = time.monotonic()
        with self.assertRaises(ToolError) as cm:
            LoopData(root, tenkm=stub, status_timeout=0.5).status_report()
        self.assertIn('timed out', str(cm.exception))
        self.assertLess(time.monotonic() - t0, 30)

    def test_timeout_kills_the_process_group(self):
        """M56: at the time-out the command and what it started are killed, as writes (M33)."""
        root, _ = self.loop('basic')
        pidfile = os.path.join(self.tmp, 'child.pid')
        stub = self.stub('import os, subprocess, sys, time\n'
                         'c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
                         f'with open({pidfile + ".tmp"!r}, "w") as f:\n'
                         '    f.write(str(c.pid))\n'
                         f'os.rename({pidfile + ".tmp"!r}, {pidfile!r})\n'
                         'time.sleep(60)\n')
        data = LoopData(root, tenkm=stub, status_timeout=2)
        for call in (data.status_report,):
            with self.subTest(call=call.__name__):
                if os.path.exists(pidfile):
                    os.remove(pidfile)
                with self.assertRaises(ToolError) as cm:
                    call()
                self.assertIn('timed out after 2 s', str(cm.exception))
                with open(pidfile) as f:
                    pid = int(f.read())
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if not testenv.running(pid):
                        break
                    time.sleep(0.05)
                else:
                    self.fail('the command\'s child outlived the time-out')

    def test_real_10km_status(self):
        """The default command is this checkout's bin/10km; it gives a result, whatever its code."""
        root, data = self.loop('basic')
        self.assertEqual(data.tenkm, os.path.join(testenv.CODE, 'bin', '10km'))
        out = self.call(data, 'status.report')
        self.assertEqual(validate(out, loopdata.OUT['status.report']), [])


class TestGatesAndHost(Base):
    """M120 gates.failures from the evidence gates.jsonl; M121 host.stats."""

    def gates(self, root, runs):
        """Write gates.jsonl lines (R362's fields) and their logs: runs of (session, repo,
        command, rc, log text or None for a missing log), oldest first."""
        evidence = os.path.join(root, '.10km', 'evidence')
        os.makedirs(evidence, exist_ok=True)
        with open(os.path.join(evidence, 'gates.jsonl'), 'w') as f:
            for i, (session, repo, command, rc, text) in enumerate(runs):
                log = os.path.join(evidence, f'{session}-{repo}-{i}.log')
                if text is not None:
                    with open(log, 'w') as g:
                        g.write(text)
                killed = rc >= 128
                f.write(json.dumps({'session': session, 'repo': repo, 'command': command, 'rc': rc,
                                    'killed': killed, 'started_at': f'2026-11-2{i % 3}T10:00:00Z',
                                    'ended_at': None if killed else f'2026-11-2{i % 3}T10:01:00Z',
                                    'secs': None if killed else 60.0, 'log': log}) + '\n')
            f.write('not json\n')
        return evidence

    def test_failed_runs_newest_first_with_their_log_tails(self):  # M120 R362
        root, data = self.loop('basic')
        self.assertEqual(self.call(data, 'gates.failures'), {'rows': []})  # no gates.jsonl yet
        evidence = self.gates(root, [
            ('cycle1-worker1-cccc', 'proj', 'make test', 2, 'x' * 1000 + 'END'),
            ('cycle1-worker1-cccc', 'proj', 'make lint', 0, 'ok'),
            ('cycle3-worker1-cccc', 'proj', 'make test', 1, 'FAILED: test_a\n'),
            ('gone-session', 'loop', 'make docs', 137, None)])
        out = self.call(data, 'gates.failures')
        self.assertEqual(validate(out, loopdata.OUT['gates.failures']), [])
        rows = out['rows']
        self.assertEqual([(r['session'], r['cycle'], r['command'], r['rc'], r['killed']) for r in rows],
                         [('gone-session', None, 'make docs', 137, True),
                          ('cycle3-worker1-cccc', 3, 'make test', 1, False),
                          ('cycle1-worker1-cccc', None, 'make test', 2, False)])  # usage only
        self.assertEqual((rows[0]['log_tail'], rows[0]['ended_at'], rows[0]['secs']), (None, None, None))
        self.assertEqual((rows[1]['log_tail'], rows[1]['log_truncated']), ('FAILED: test_a\n', False))
        self.assertEqual(len(rows[2]['log_tail']), 400)
        self.assertTrue(rows[2]['log_tail'].endswith('END') and rows[2]['log_truncated'])
        self.assertEqual(rows[2]['started_at'], '2026-11-20T10:00:00Z')
        self.assertEqual([r['session'] for r in self.call(data, 'gates.failures', cycle=3)['rows']],
                         ['cycle3-worker1-cccc'])
        self.assertEqual(self.call(data, 'gates.failures', cycle=1), {'rows': []})
        page = self.call(data, 'gates.failures', offset=1)['rows']  # the next page
        self.assertEqual([r['session'] for r in page], ['cycle3-worker1-cccc', 'cycle1-worker1-cccc'])
        self.assertEqual(self.call(data, 'gates.failures', offset=1, limit=1)['rows'][0]['rc'], 1)
        self.assertEqual(self.call(data, 'gates.failures', offset=99), {'rows': []})
        mine = self.call(data, 'gates.failures', session='cycle1-worker1-cccc')['rows']
        self.assertEqual([(r['session'], r['command']) for r in mine],
                         [('cycle1-worker1-cccc', 'make test')])  # its passed run isn't listed
        self.assertEqual(self.call(data, 'gates.failures', session='cycle3-worker1-cccc',
                                   cycle=1), {'rows': []})
        self.assertEqual(self.call(data, 'gates.failures', session='nobody'), {'rows': []})
        with self.assertRaises(ToolError):
            self.call(data, 'gates.failures', offset=-1)  # M19
        one = self.call(data, 'gates.failures', limit=1, tail_bytes=3)['rows']
        self.assertEqual([r['session'] for r in one], ['gone-session'])
        self.assertEqual(self.call(data, 'gates.failures', tail_bytes=3)['rows'][2]['log_tail'], 'END')
        with self.assertRaises(ToolError):
            self.call(data, 'gates.failures', limit=-1)
        # a log path outside the evidence directory is never read
        outside = os.path.join(self.tmp, 'secret.log')
        with open(outside, 'w') as f:
            f.write('secret')
        with open(os.path.join(evidence, 'gates.jsonl'), 'a') as f:
            f.write(json.dumps({'session': 's', 'repo': 'r', 'command': 'c', 'rc': 1,
                                'log': outside}) + '\n')
        newest = self.call(data, 'gates.failures')['rows'][0]
        self.assertEqual((newest['session'], newest['log_tail']), ('s', None))

    def test_log_tails_are_plain_text_within_tail_bytes(self):  # M120 M57
        root, data = self.loop('basic')
        evidence = self.gates(root, [('cycle3-worker1-cccc', 'proj', 'make test', 1, '')] * 3)
        logs = sorted(os.path.join(evidence, f) for f in os.listdir(evidence) if f.endswith('.log'))
        raw = {0: b'\x1b[31mFAILED\x1b[0m \x1b]0;title\x07ok\x1b(B\n',
               1: '\u2713 passed \u2713\n'.encode() * 100,
               2: b'bad \xff\xfe bytes \x00\x01\x7f end'}
        for i, content in raw.items():
            with open(logs[i], 'wb') as f:
                f.write(content)
        rows = self.call(data, 'gates.failures')['rows'][::-1]  # oldest first, as written
        self.assertEqual((rows[0]['log_tail'], rows[0]['log_truncated']), ('FAILED ok\n', False))
        self.assertTrue(rows[1]['log_truncated'])
        self.assertTrue(rows[1]['log_tail'].endswith('\u2713 passed \u2713\n'))
        self.assertLessEqual(len(json.dumps(rows[1]['log_tail'])) - 2, 400)
        self.assertEqual(rows[2]['log_tail'], 'bad \ufffd\ufffd bytes ??? end')
        for n in (0, 1, 5, 17):
            for r in self.call(data, 'gates.failures', tail_bytes=n)['rows']:
                self.assertLessEqual(len(json.dumps(r['log_tail'])) - 2, n, (n, r['log_tail']))
        # binary noise in every log: the default call stays within the payload budget
        for log in logs:
            with open(log, 'wb') as f:
                f.write(bytes(range(256)) * 20)
        self.gates(root, [(f'cycle3-worker{i}-cccc', 'proj', 'make test', 1, None) for i in range(30)])
        with open(os.path.join(evidence, 'gates.jsonl')) as f:
            runs = [json.loads(line) for line in f if line.startswith('{')]
        for r in runs:
            with open(r['log'], 'wb') as f:
                f.write(('\u2713\x1b[1m' + '\x00').encode() * 300 + bytes(range(256)))
        out = self.call(data, 'gates.failures')
        self.assertEqual(len(out['rows']), 20)
        self.assertLess(len(json.dumps(out).encode()), 16 * 1024)

    def test_line_ends_and_a_cut_window(self):  # M120
        text = loopdata._log_text
        self.assertEqual(text(b'one\r\ntwo\rthree\n', 400), ('one\ntwo\nthree\n', False))
        # the window starts at byte 4 (a lookback before it): inside an escape sequence,
        # or inside a character: neither shows
        self.assertEqual(text(b'ab\x1b[1;31mEND', 400, lookback=4), ('END', False))
        self.assertEqual(text(b'\xe2\x9c\x93END', 400, lookback=1), ('END', False))
        self.assertEqual(text(b'\xffEND', 400), ('\ufffdEND', False))  # the log's own start
        self.assertEqual(text(b'abcdef', 3), ('def', True))
        self.assertEqual(text('\u2713\u2713'.encode(), 7), ('\u2713', True))  # 6 once escaped
        root, data = self.loop('basic')
        evidence = self.gates(root, [('cycle3-worker1-cccc', 'proj', 'make test', 1,
                                      'x' * 5000 + '\x1b[31mFAIL\x1b[0m\r\n')])
        row = self.call(data, 'gates.failures', tail_bytes=8)['rows'][0]
        self.assertEqual((row['log_tail'], row['log_truncated']), ('xxFAIL\n', True))  # \n escapes to 2

    def test_the_largest_call_works(self):  # M120 M112: 200 runs, 64 KB of each log
        root, data = self.loop('basic')
        evidence = self.gates(root, [(f'cycle3-worker{i}-cccc', 'proj', 'make test', 1, None)
                                     for i in range(200)])
        noise = (('\u2713 "q" \\ \x1b[1;32mok\x1b[0m \U0001F600\r\n').encode() + bytes(range(256))) * 1200
        with open(os.path.join(evidence, 'gates.jsonl')) as f:
            for line in f:
                if line.startswith('{'):
                    with open(json.loads(line)['log'], 'wb') as g:
                        g.write(noise)
        rows = self.call(data, 'gates.failures', limit=200, tail_bytes=65536)['rows']
        self.assertEqual(len(rows), 200)
        for r in rows:
            self.assertTrue(r['log_truncated'])
            self.assertLessEqual(len(json.dumps(r['log_tail'])) - 2, 65536)
            self.assertGreater(len(json.dumps(r['log_tail'])) - 2, 65536 - 12)

    def test_a_bad_log_path_is_no_tool_error(self):  # M120
        root, data = self.loop('basic')
        evidence = self.gates(root, [])
        with open(os.path.join(evidence, 'gates.jsonl'), 'w') as f:
            f.write(json.dumps({'session': 's', 'repo': 'r', 'command': 'c', 'rc': 1,
                                'log': os.path.join(evidence, 'a\x00b.log')}) + '\n')
        self.assertEqual(self.call(data, 'gates.failures')['rows'][0]['log_tail'], None)
        os.remove(os.path.join(evidence, 'gates.jsonl'))
        os.mkfifo(os.path.join(evidence, 'gates.jsonl'))  # not a regular file: not read, no wait
        self.assertEqual(self.call(data, 'gates.failures'), {'rows': []})

    def test_within_the_payload_budget(self):  # M120 M57
        root, data = self.loop('full')
        line = 'FAILED tests/test_x.py::test_case - AssertionError: "a" != "b"\n'
        self.gates(root, [(f'cycle1-worker{i}-cccc', 'proj', 'make test', 1, line * 50)
                          for i in range(300)])
        out = self.call(data, 'gates.failures')
        self.assertEqual(len(out['rows']), 20)
        self.assertLess(len(json.dumps(out).encode()), 16 * 1024)
        self.assertEqual(len(self.call(data, 'gates.failures', limit=1000)['rows']), 200)  # the cap

    def test_host_stats(self):  # M121
        root, data = self.loop('fresh')
        out = self.call(data, 'host.stats')
        self.assertEqual(validate(out, loopdata.OUT['host.stats']), [])
        self.assertEqual(out['at'], round(FROZEN_NOW, 3))
        self.assertEqual(out['cpus'], os.cpu_count())
        self.assertGreater(out['disk_total'], 0)
        self.assertLessEqual(out['disk_free'], out['disk_total'])
        if out['load'] is not None:
            self.assertEqual(len(out['load']), 3)
        if out['mem_total'] is not None and out['mem_available'] is not None:
            self.assertLessEqual(out['mem_available'], out['mem_total'])
        with mock.patch('os.getloadavg', side_effect=OSError), \
                mock.patch('shutil.disk_usage', side_effect=OSError), \
                mock.patch('platform.system', return_value='Plan9'):
            out = self.call(data, 'host.stats')
        self.assertEqual([out[k] for k in ('load', 'cpu', 'mem_total', 'mem_available', 'disk_total',
                                           'disk_free')], [None] * 6)
        self.assertIn('cpu', out)

    def test_host_cpu_times(self):  # M121
        parse = loopdata._parse_cpu
        line = 'cpu  4705 356 584 3699176 23060 0 277 11 99 7\n'  # guest, guest_nice left out
        self.assertEqual(parse(line), {'busy': 4705 + 356 + 584 + 277 + 11,
                                       'total': 4705 + 356 + 584 + 3699176 + 23060 + 277 + 11})
        self.assertEqual(parse('cpu 10 0 5 85\n'), {'busy': 15, 'total': 100})  # an old kernel
        for bad in ('', 'cpu0 1 2 3 4 5', 'cpu 1 2 x 4 5', 'cpu 1 2 3', 'intr 1 2 3 4 5'):
            self.assertIsNone(parse(bad), bad)
        stat_file = os.path.join(self.tmp, 'stat')
        with open(stat_file, 'w') as f:
            f.write('cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 100 0 50 800 50 0 0 0 0 0\nintr 5\n')
        self.assertEqual(loopdata._cpu_times(stat_file), {'busy': 150, 'total': 1000})
        with open(stat_file, 'wb') as f:
            f.write(b'\xff\xfe garbage\n')
        self.assertIsNone(loopdata._cpu_times(stat_file))
        self.assertIsNone(loopdata._cpu_times(os.path.join(self.tmp, 'missing')))
        with mock.patch('platform.system', return_value='Darwin'):
            self.assertIsNone(loopdata._cpu_times())  # no cheap source on macOS
        with mock.patch('platform.system', return_value='Linux'), \
                mock.patch.object(loopdata, 'PROC_STAT', stat_file):
            self.assertIsNone(loopdata._cpu_times())
        root, data = self.loop('fresh')
        with mock.patch.object(loopdata, '_cpu_times', return_value={'busy': 1, 'total': 2}):
            out = self.call(data, 'host.stats')
        self.assertEqual(out['cpu'], {'busy': 1, 'total': 2})
        self.assertEqual(validate(out, loopdata.OUT['host.stats']), [])

    def test_host_memory(self):  # M121
        meminfo = 'MemTotal:       16000 kB\nMemFree:  100 kB\nMemAvailable:    8000 kB\n'
        with mock.patch('platform.system', return_value='Linux'), \
                mock.patch.object(loopdata, 'readf', return_value=meminfo):
            self.assertEqual(loopdata._memory(), (16000 * 1024, 8000 * 1024))
        vm_stat = ('Mach Virtual Memory Statistics: (page size of 4096 bytes)\n'
                   'Pages free:                               10.\n'
                   'Pages active:                             99.\n'
                   'Pages inactive:                           20.\n'
                   'Pages speculative:                         5.\n')
        with mock.patch('platform.system', return_value='Darwin'), \
                mock.patch.object(loopdata, '_command',
                                  side_effect=lambda argv: '8589934592\n' if 'sysctl' in argv[0]
                                  else vm_stat):
            self.assertEqual(loopdata._memory(), (8589934592, 35 * 4096))


class TestReadOnly(Base):
    def test_never_opens_writable(self):
        """M35: every connection is a read-only URI; the database and its files are unchanged."""
        root, data = self.loop('basic')
        dot = os.path.join(root, '.10km')

        def snapshot():
            out = {}
            for n in os.listdir(dot):
                if n.endswith('-shm'):
                    continue        # SQLite's shared-memory index, created by any WAL reader
                with open(os.path.join(dot, n), 'rb') as f:
                    out[n] = f.read()
            if out.get('loop.db-wal') == b'':
                del out['loop.db-wal']      # an empty WAL, which a WAL reader may create
            return out
        before = snapshot()
        real = sqlite3.connect
        opened = []

        def connect(*a, **k):
            opened.append((a, k))
            return real(*a, **k)
        with mock.patch('sqlite3.connect', connect):
            tools = self.tools(data)
            for tool, args in sample_calls(data):
                tools[tool]['handler'](args)
        self.assertGreater(len(opened), 20)
        for a, k in opened:
            self.assertTrue(k.get('uri'))
            self.assertRegex(a[0], r'^file:.*\?mode=ro$')
        self.assertEqual(snapshot(), before)

    def test_writes_refused(self):
        """M35: a read-only connection can't write, even if the code tried."""
        _, data = self.loop('basic')
        con = data.connect()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("update loop set stopped = 1")
        finally:
            con.close()

    @unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root can always create files')
    def test_shm_error_names_the_file(self):
        """M36: WAL database, no -shm file and a read-only directory: the error names the -shm file."""
        root, data = self.loop('basic')
        dot = os.path.join(root, '.10km')
        for n in ('loop.db-shm', 'loop.db-wal'):
            self.assertFalse(os.path.exists(os.path.join(dot, n)))
        os.chmod(dot, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, dot, stat.S_IRWXU)
        with self.assertRaises(LoopUnavailable) as cm:
            self.call(data, 'loop.live')
        msg = str(cm.exception)
        self.assertIn(os.path.join(dot, 'loop.db-shm'), msg)
        self.assertIn('WAL', msg)
        self.assertIn('not writable', msg)
        self.assertIsInstance(cm.exception, ToolError)    # M20: an isError result


class TestDataRules(Base):
    def write(self, path, text, mode='a'):
        with open(path, mode) as f:
            f.write(text)

    def test_usage_incremental(self):
        """M68: read from a remembered offset; a partial last line waits; shrink or replace restarts."""
        p = os.path.join(self.tmp, 'usage.jsonl')
        self.write(p, '{"session": "a"}\n{"session": "b"}\n{"session": "c"', 'w')
        u = Usage(p)
        u.refresh()
        self.assertEqual([r['session'] for r in u.rows], ['a', 'b'])
        pos = u.pos
        self.assertEqual(pos, len('{"session": "a"}\n{"session": "b"}\n'))
        u.refresh()
        self.assertEqual(len(u.rows), 2)
        self.write(p, '}\nnot json\n[1]\n')
        with mock.patch('builtins.open', wraps=open) as op:
            u.refresh()
        self.assertEqual([r['session'] for r in u.rows], ['a', 'b', 'c'])
        self.assertEqual(op.call_count, 1)
        self.assertEqual(u.by_session['c'][0]['session'], 'c')
        self.write(p, '{"session": "z"}\n', 'w')            # truncated: read again from the start
        u.refresh()
        self.assertEqual([r['session'] for r in u.rows], ['z'])
        q = p + '.new'                                       # replaced (new inode), even if longer
        self.write(q, '{"session": "n1"}\n{"session": "n2"}\n', 'w')
        os.replace(q, p)
        u.refresh()
        self.assertEqual([r['session'] for r in u.rows], ['n1', 'n2'])
        fresh = Usage(p)                                     # a new server reads from the start
        fresh.refresh()
        self.assertEqual(len(fresh.rows), 2)

    def test_usage_offset_in_loop(self):
        """M68: the LoopData keeps the offset across tool calls; fixtures end in a partial line."""
        root, data = self.loop('basic')
        self.assertEqual(self.call(data, 'loop.live')['counts']['usage_sessions'], 9)
        self.write(os.path.join(root, '.10km', 'usage.jsonl'),
                   ': 1}\n{"cycle": 3, "role": "worker", "session": "late", "total_cost_usd": 1.0, '
                   '"recorded_at": "2026-11-21T00:00:00Z"}\n')
        live = self.call(data, 'loop.live')
        self.assertEqual(live['counts']['usage_sessions'], 11)
        self.assertEqual(self.call(data, 'sessions.get', name='late')['usage'][0]['total_cost_usd'], 1.0)

    def test_credits_apart_from_dollars(self):
        """M69: Kiro credits and Claude dollars never added together."""
        _, data = self.loop('mixed')
        c = self.call(data, 'loop.live')['counts']
        self.assertEqual((c['cost'], c['credits']), (1.88, 35.5))
        m = self.call(data, 'metrics.buckets', by='cycle')
        self.assertEqual((m['total'], m['credits']), (1.88, 35.5))
        self.assertIn(['worker', 0, 35.5], m['roles'])
        rows = {r['id']: r for r in self.call(data, 'cycles.list')['rows']}
        self.assertEqual((rows[11]['cost'], rows[11]['credits']), (1.58, 35.5))
        u = self.call(data, 'sessions.get', name='cycle11-worker1-k')['usage'][0]
        self.assertEqual((u['total_cost_usd'], u['credits']), (None, 35.5))

    def test_harness_unknown(self):
        """M70: a harness that isn't a plain name is 'unknown'."""
        _, data = self.loop('mixed')
        self.assertEqual(self.call(data, 'sessions.get', name='cycle11-curator-k')['usage'][0]['harness'], 'unknown')
        self.assertEqual(self.call(data, 'sessions.get', name='cycle11-worker1-k')['usage'][0]['harness'], 'kiro-cli')
        spans = {r['n']: r for r in self.call(data, 'sessions.timeline')['rows']}
        self.assertEqual(spans['cycle11-curator-k']['harness'], 'unknown')

    def test_sessions_from_usage(self):
        """M71: sessions removed from loop.db still appear, from usage.jsonl."""
        _, data = self.loop('mixed')
        s = self.call(data, 'sessions.get', name='auditor1-x')
        self.assertIsNone(s['session'])
        self.assertEqual(len(s['usage']), 1)
        self.assertIn('auditor1-x', {r['n'] for r in self.call(data, 'sessions.timeline')['rows']})

    def test_alive_unknown_without_folder(self):
        """M72: alive is null when the working directory doesn't exist here; true/false otherwise."""
        _, data = self.loop('mixed')
        self.assertIsNone(self.call(data, 'sessions.get', name='cycle12-worker1-k')['session']['alive'])
        self.assertIsNone(self.call(data, 'loop.live')['sessions'][0]['alive'])
        root, data = self.loop('basic')
        s = self.call(data, 'sessions.get', name='cycle3-worker1-cccc')['session']
        self.assertIsInstance(s['alive'], bool)
        # a group this test starts (and ends: its own child) gives a real handle; the
        # child runs until the test closes its stdin, not for a time a slow host can outlast
        child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                 stdin=subprocess.PIPE, start_new_session=True)
        self.addCleanup(lambda: (child.stdin.close(), child.kill(), child.wait()))
        handle = f"process:{child.pid}:{process._ps(child.pid, 'lstart')}"
        self.assertIs(loopdata.alive(handle, root), True)
        self.assertIs(loopdata.alive(f'process:{child.pid}:x', root), False)   # not that process
        self.assertIsNone(loopdata.alive(handle, os.path.join(root, 'gone')))
        self.assertIsNone(loopdata.alive('container:abc', root))

    def test_imported_cycles(self):
        """M73: `imported` on every cycles.list row and cycles.get: true exactly when the headline
        starts 'Imported from project history' (any case) and there is no Planner session."""
        _, data = self.loop('mixed')
        c = self.call(data, 'cycles.get', id=3)
        self.assertIs(c['imported'], True)
        self.assertEqual((c['planner_session'], c['usage']), (None, []))
        self.assertIs(self.call(data, 'cycles.get', id=11)['imported'], False)
        rows = self.call(data, 'cycles.list')['rows']
        self.assertEqual({r['id'] for r in rows if r['imported']}, set(range(1, 11)))
        self.assertEqual({r['id'] for r in rows if not r['imported']}, {11, 12})
        _, data = self.loop('basic')                       # never imported: all have a planner
        self.assertEqual([r['imported'] for r in self.call(data, 'cycles.list')['rows']], [False] * 3)
        self.assertIs(self.call(data, 'cycles.get', id=1)['imported'], False)
        for headline, planner, want in (('imported FROM project HISTORY: x', None, True),
                                        ('Imported from project history', '', True),
                                        ('Imported from project history: x', 'cycle1-planner-p', False),
                                        (' Imported from project history', None, False),
                                        ('Cycle: Imported from project history', None, False),
                                        (None, None, False), ('İmported from project history', None, False)):
            with self.subTest(headline=headline, planner=planner):
                self.assertIs(loopdata.imported({'headline': headline, 'planner_session': planner}), want)

    def test_local_days_utc_hours(self):
        """M74: days and months are local calendar dates (DST included); hours are UTC-aligned."""
        root, data = self.loop('fresh')
        self.write(os.path.join(root, '.10km', 'usage.jsonl'),
                   '\n{"cycle": 1, "role": "worker", "session": "s", "total_cost_usd": 1, '
                   '"recorded_at": "2026-11-01T04:30:00Z"}\n'      # 00:30 EDT, Nov 1 (DST ends 06:00Z)
                   '{"cycle": 1, "role": "worker", "session": "s", "total_cost_usd": 2, '
                   '"recorded_at": "2026-11-02T04:30:00Z"}\n')     # 23:30 EST, Nov 1
        day = self.call(data, 'metrics.buckets', by='day')
        self.assertEqual(day['keys'], [int(time.mktime((2026, 11, 1, 0, 0, 0, 0, 0, -1)))])
        self.assertEqual(day['keys'][0], 1793505600)           # 2026-11-01T04:00:00Z, local midnight
        self.assertEqual(day['buckets'][0]['cost'], 3)
        month = self.call(data, 'metrics.buckets', by='month')
        self.assertEqual(month['keys'], [1793505600])
        hour = self.call(data, 'metrics.buckets', by='hour', **{'from': 0})
        self.assertEqual(hour['keys'][0], 1793505600)          # 04:30Z floored to the UTC hour
        self.assertEqual(len(hour['keys']), 25)
        self.assertTrue(all(k % 3600 == 0 for k in hour['keys']))

    def test_metrics_hour_default_last_7_days(self):
        """M53: by=hour defaults to the last 7 days; from/to select a range; others default to all."""
        root, data = self.loop('fresh')
        self.write(os.path.join(root, '.10km', 'usage.jsonl'),
                   '\n{"cycle": 1, "role": "worker", "session": "old", "total_cost_usd": 1, '
                   '"recorded_at": "2026-11-01T00:00:00Z"}\n'
                   '{"cycle": 2, "role": "worker", "session": "new", "total_cost_usd": 2, '
                   '"recorded_at": "2026-11-22T10:00:00Z"}\n')
        hour = self.call(data, 'metrics.buckets', by='hour')
        self.assertEqual((hour['keys'], hour['total'], hour['sessions']), ([1795341600], 2, 1))
        self.assertEqual(len(self.call(data, 'metrics.buckets', by='hour', **{'from': 0})['keys']), 515)
        self.assertEqual(self.call(data, 'metrics.buckets', by='cycle')['keys'], [1, 2])
        self.assertEqual(self.call(data, 'metrics.buckets', by='day')['total'], 3)
        r = self.call(data, 'metrics.buckets', by='cycle', to=1794000000)
        self.assertEqual((r['keys'], r['total']), ([1], 1))

    def test_timeline_range_and_limit(self):
        """M52: spans overlapping from..to, at most limit (the latest-starting), total counts all."""
        _, data = self.loop('basic')
        full = self.call(data, 'sessions.timeline')
        self.assertEqual(full['total'], 9)
        one = self.call(data, 'sessions.timeline', limit=2)
        self.assertEqual((one['total'], [r['n'] for r in one['rows']]), (9, [r['n'] for r in full['rows'][-2:]]))
        late = self.call(data, 'sessions.timeline', **{'from': 1795132800})     # 2026-11-20T00:00Z
        self.assertEqual({r['n'] for r in late['rows']},
                         {'cycle3-planner-aaaa', 'cycle3-worker1-cccc', 'cycle3-worker2-cccc'})

    def test_agent_log_formats(self):
        """M75: Claude stream-json, single-result JSON, Kiro output and plain text lines."""
        root, data = self.loop('fresh')
        d = os.path.join(root, 's1')
        os.makedirs(d)
        lines = [
            json.dumps({'type': 'assistant', 'message': {'content': [
                {'type': 'text', 'text': 'Hello.'}, {'type': 'tool_use', 'name': 'Read',
                                                     'input': {'file_path': '/x'}}]}}),
            json.dumps({'type': 'result', 'result': 'Done.', 'total_cost_usd': 0.5, 'duration_ms': 9,
                        'num_turns': 2}),
            json.dumps({'result': 'Single.', 'session_id': 'abc', 'total_cost_usd': 0.1}),
            '\x1b[38;5;8m> Kiro says hi\x1b[0m', '', '   ', json.dumps([1, 2]), json.dumps({'type': 'user'}),
            json.dumps({'type': 'assistant', 'message': {'content': ['odd', {'type': 'tool_use', 'input': 'x'}]}}),
        ]
        self.write(os.path.join(d, 'agent.log'), '\n'.join(lines) + '\n', 'w')
        out = self.call(data, 'sessions.log', name='s1')
        self.assertEqual(out['events'], [
            {'k': 'say', 't': 'Hello.'}, {'k': 'tool', 't': 'Read /x'},
            {'k': 'result', 't': 'Done.', 'cost': 0.5, 'ms': 9, 'turns': 2},
            {'k': 'result', 't': 'Single.', 'cost': 0.1, 'ms': None, 'turns': None},
            {'k': 'text', 't': '\x1b[38;5;8m> Kiro says hi\x1b[0m'}, {'k': 'tool', 't': 'None '}])
        self.assertFalse(out['truncated'])
        tail = self.call(data, 'sessions.log', name='s1', tail_bytes=40)
        self.assertTrue(tail['truncated'])
        self.assertLess(len(tail['events']), len(out['events']))
        self.assertEqual(self.call(data, 'sessions.log', name='../etc'), {'exists': False, 'events': []})

    def test_kiro_acp_log_shows_only_its_summary(self):
        """M75 M51: a kiro-cli ACP log: its non-JSON lines, then one result, its closing
        summary with the run's credits, time and turns (R368); every other event skipped.
        A tail without the whole run gives only kiro's session credit total."""
        root, data = self.loop('fresh')
        d = os.path.join(root, 'k1')
        os.makedirs(d)
        shutil.copy(os.path.join(TESTS, 'fixtures', 'kiro-acp-run.jsonl'), os.path.join(d, 'agent.log'))
        out = self.call(data, 'sessions.log', name='k1')
        self.assertEqual(validate(out, loopdata.OUT['sessions.log']), [])
        self.assertEqual(out['events'], [
            {'k': 'text', 't': 'Cannot open directory /usr/local/ssl/certs to load OpenSSL certificates.'},
            {'k': 'result', 't': 'I merged cycle 5.\n\n**Test server:** up.', 'cost': None,
             'ms': 3000, 'turns': 2, 'credits': 3.75}])
        with open(os.path.join(d, 'agent.log'), 'rb') as f:
            lines = f.read().splitlines(keepends=True)
        tail = self.call(data, 'sessions.log', name='k1', tail_bytes=len(b''.join(lines[-3:])) + 1)
        self.assertTrue(tail['truncated'])
        self.assertEqual(tail['events'], [{'k': 'result', 't': 'I merged cycle 5.\n\n**Test server:** up.',
                                           'cost': None, 'ms': None, 'turns': None, 'credits': 3.75}])
        tail = self.call(data, 'sessions.log', name='k1', tail_bytes=len(lines[-1]) + 1)
        self.assertEqual(tail['events'][0]['credits'], None)    # no session total in the part read

    def test_kiro_fixture_logs(self):
        """M75: the Kiro stream fixtures in tests/fixtures/ parse without error."""
        root, data = self.loop('fresh')
        for n in ('kiro-v2-stream.jsonl', 'kiro-v3-stream.jsonl'):
            d = os.path.join(root, n.split('.')[0])
            os.makedirs(d)
            shutil.copy(os.path.join(TESTS, 'fixtures', n), os.path.join(d, 'agent.log'))
            out = self.call(data, 'sessions.log', name=n.split('.')[0])
            self.assertTrue(out['exists'])
            self.assertEqual(validate(out, loopdata.OUT['sessions.log']), [])

    def test_never_run_loop(self):
        """M76: no database: tools give a plain error or empty data, never a crash."""
        root = os.path.join(self.tmp, 'empty')
        os.makedirs(root)
        data = LoopData(root)
        for t in read_tools(data):
            if t['name'] == 'status.report':
                continue
            if t['name'] == 'status.get':   # M114: says so without running 10km status
                with self.assertRaises(ToolError) as cm:
                    t['handler']({})
                self.assertIn('No loop database', str(cm.exception))
                continue
            args = {'cycles.get': {'id': 1}, 'schedules.get': {'name': 'x'}, 'tasks.get': {'id': 'x'},
                    'issues.get': {'id': 1}, 'sessions.get': {'name': 'x'}, 'sessions.log': {'name': 'x'},
                    'sessions.worktrees': {'name': 'x'}, 'sessions.terminal_read': {'name': 'x'}, 'docs.get': {'name': 'PLAN'}}.get(t['name'], {})
            with self.subTest(tool=t['name']):
                try:
                    out = t['handler'](args)
                except ToolError as e:
                    self.assertIn('No loop database', str(e))
                    continue
                self.assertEqual(validate(out, t['outputSchema']), [])
        self.assertEqual(self.call(data, 'repos.status'), {'repos': []})

    def test_bad_database(self):
        """M20: a file that isn't a loop database is a plain tool error."""
        root = os.path.join(self.tmp, 'bad')
        os.makedirs(os.path.join(root, '.10km'))
        sqlite3.connect(os.path.join(root, '.10km', 'loop.db')).close()
        with self.assertRaises(ToolError) as cm:
            self.call(LoopData(root), 'loop.live')
        self.assertIn('no loop table', str(cm.exception))

    def test_dispatch_json_robust(self):
        """loop.live's dispatch: {} when dispatch.json is malformed or not an object."""
        root, data = self.loop('fresh')
        p = os.path.join(root, '.10km', 'dispatch.json')
        for text in ('{oops', '[1, 2]'):
            self.write(p, text, 'w')
            self.assertEqual(self.call(data, 'loop.live')['dispatch'], {})


if __name__ == '__main__':
    unittest.main()
