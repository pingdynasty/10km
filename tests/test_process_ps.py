"""The process launcher's reading of `ps` (tenkm.launchers.process), with a fake
`ps` on PATH, so the result doesn't depend on the host's procps. The fake behaves
as procps-ng 3.3.10 does: an `-o` value listing several fields is one column,
headed by everything after its first `=`, so only one `-o` per field shows them
all. Nothing is signalled: only alive() and the readers are called."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
from tenkm.launchers import process  # noqa: E402

# A made-up process table: pid, pgid, stat, lstart (C locale, UTC).
TABLE = [
    (4242, 4242, "S", "Mon Jan  5 12:00:00 2026"),   # a group leader
    (4243, 4242, "Z", "Mon Jan  5 12:00:01 2026"),   # its zombie child
    (4244, 4242, "S", "Mon Jan  5 12:00:02 2026"),
    (6001, 6000, "S", "Mon Jan  5 12:00:05 2026"),   # leader 6000 has exited
    (7000, 7000, "Ss", "Mon Jan  5 13:00:00 2026"),
]

FAKE_PS = r'''#!{python} -I
import json, sys
table = json.load(open({table!r}))
with open({calls!r}, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
args, columns, pid = sys.argv[1:], [], None
while args:
    a = args.pop(0)
    if a == "-o":
        columns.append(args.pop(0))
    elif a == "-p":
        pid = int(args.pop(0))
rows = [r for r in table if pid is None or r["pid"] == pid]
if not rows:
    sys.exit(1)
# procps-ng 3.3.10: "pgid=,stat=,lstart=" is one column: the first field's values,
# under the header ",stat=,lstart=".
fields = [c.split("=", 1)[0] for c in columns]
headers = [c.split("=", 1)[1] for c in columns]
if any(headers):
    print(" ".join(h for h in headers))
for r in rows:
    print(" ".join(str(r[f]) for f in fields))
'''


class TestPsFields(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        table = os.path.join(self.tmp.name, "table.json")
        self.calls = os.path.join(self.tmp.name, "calls")
        with open(table, "w") as f:
            json.dump([dict(zip(("pid", "pgid", "stat", "lstart"), row)) for row in TABLE], f)
        bindir = os.path.join(self.tmp.name, "bin")
        os.mkdir(bindir)
        ps = os.path.join(bindir, "ps")
        with open(ps, "w") as f:
            f.write(FAKE_PS.format(python=sys.executable, table=table, calls=self.calls))
        os.chmod(ps, 0o755)
        patch = mock.patch.dict(process.PS_ENV, PATH=bindir)
        patch.start()
        self.addCleanup(patch.stop)

    def test_members_are_read_with_one_o_per_field(self):
        self.assertEqual(process._members(4242), [datetime(2026, 1, 5, 12, 0, 0),
                                                  datetime(2026, 1, 5, 12, 0, 2)])
        self.assertEqual(process._members(9999), [])
        with open(self.calls) as f:
            for argv in map(json.loads, f):
                columns = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
                self.assertTrue(all("," not in c for c in columns), argv)

    def test_alive_follows_the_group(self):  # R157: verifiably ours, or not alive
        self.assertTrue(process.alive(None, "process:4242:Mon Jan  5 12:00:00 2026"))
        # The leader has exited: alive while a member started no earlier than it.
        self.assertTrue(process.alive(None, "process:6000:Mon Jan  5 12:00:00 2026"))
        self.assertFalse(process.alive(None, "process:6000:Mon Jan  5 12:00:10 2026"))
        # The pid now names another process: not ours.
        self.assertFalse(process.alive(None, "process:7000:Mon Jan  5 12:00:00 2026"))
        self.assertFalse(process.alive(None, "process:9999:Mon Jan  5 12:00:00 2026"))
        self.assertIsNone(process.alive(None, "process:1:Mon Jan  5 12:00:00 2026"))


if __name__ == "__main__":
    unittest.main()
