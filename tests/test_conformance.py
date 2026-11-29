"""Runs the conformance check (tests/conformance.py), and tests the checker on
small inputs."""
import os
import re
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
import conformance  # noqa: E402

TEST = "tests/test_conformance.py:TestChecker.test_reports_each_kind_of_problem"
TEXT = """# Title
## One
**R1** a
```
cmd  # R2
```
## Two
**R3** b
"""


class TestConformance(unittest.TestCase):
    def test_every_requirement_is_mapped_or_pending(self):
        result = conformance.check()
        self.assertEqual(result["errors"], [], "\n".join(result["errors"]))
        if result["pending"]:
            sys.stderr.write(f"\nconformance: {len(result['pending'])} of {result['total']} "
                             "requirement IDs pending (python3 tests/conformance.py)\n")


    def test_every_mcp_requirement_is_mapped_or_pending(self):
        result = conformance.check(reqs=conformance.MN)
        self.assertEqual(result["errors"], [], "\n".join(result["errors"]))
        self.assertIn("M101", result["mapped"])
        if result["pending"]:
            sys.stderr.write(f"\nconformance: {len(result['pending'])} of {result['total']} "
                             "MCP requirement IDs pending (python3 tests/conformance.py)\n")

    def test_run_alone_prints_both_files(self):
        p = subprocess.run([sys.executable, os.path.join(conformance.TESTS, "conformance.py")],
                           env=testenv.clean_env(), capture_output=True, text=True,
                           timeout=testenv.DEADLINE)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"docs/requirements\.md: \d+ of \d+ requirement IDs mapped")
        self.assertRegex(p.stdout, r"docs/requirements-mcp\.md: \d+ of \d+ requirement IDs "
                                   r"mapped, \d+ pending, 0 unmapped")


class TestChecker(unittest.TestCase):
    def check(self, *maps):
        return conformance.check(TEXT, [(f"/x/{i}.py", *m) for i, m in enumerate(maps)])

    def test_parses_bold_and_code_block_ids_by_section(self):
        ids, dups = conformance.parse_requirements(TEXT + "**R3** again\n")
        self.assertEqual(ids, {"R1": "One", "R2": "One", "R3": "Two"})
        self.assertEqual(dups, ["R3"])

    def test_complete_map_passes(self):
        r = self.check(("One", {"R1": TEST, "R2": ("prompts/worker.md", "carry out")}, set()),
                       ("Two", {}, {"R3"}))
        self.assertEqual((r["errors"], r["pending"], r["mapped"]), ([], ["R3"], ["R1", "R2"]))

    def test_reports_each_kind_of_problem(self):
        r = self.check(("One", {"R1": "tests/test_conformance.py:TestChecker.nope",
                                "R9": TEST}, {"R1"}),
                       ("Two", {"R2": TEST, "R3": ("prompts/worker.md", "no such phrase")},
                        set()),
                       ("Two", {}, set()))
        errors = "\n".join(r["errors"])
        for expected in ("R1 is also in", "no method nope", "R9 is not in docs/requirements.md",
                         "R2 belongs to section 'One'", "phrase not found",
                         "section 'Two' is also in"):
            self.assertIn(expected, errors)
        r = self.check(("One", {"R1": TEST}, set()))
        self.assertEqual(r["unmapped"], ["R2", "R3"])

    def test_new_ids_cannot_be_pending(self):
        text = TEXT + f"**R{conformance.LAST_PENDABLE + 1}** new\n"
        r = conformance.check(text, [("/x/a.py", "One", {"R1": TEST, "R2": TEST}, set()),
                                     ("/x/b.py", "Two", {"R3": TEST},
                                      {f"R{conformance.LAST_PENDABLE + 1}"})])
        self.assertTrue(any("can't be pending" in e for e in r["errors"]), r["errors"])


MCP_TEXT = """# Title
## One
**M1** a
### Sub
**M2** b
## Two
**M3** c
**R4** not an M ID
"""


class TestMcpChecker(unittest.TestCase):
    """The same checker on docs/requirements-mcp.md's Mn IDs (tests/conformance_mcp/)."""

    def check(self, *maps):
        return conformance.check(MCP_TEXT, [(f"/x/{i}.py", *m) for i, m in enumerate(maps)],
                                 reqs=conformance.MN)

    def test_parses_m_ids_by_section_ignoring_subsections(self):
        ids, dups = conformance.parse_requirements(MCP_TEXT, conformance.MN)
        self.assertEqual(ids, {"M1": "One", "M2": "One", "M3": "Two"})
        self.assertEqual(dups, [])

    def test_complete_map_passes(self):
        r = self.check(("One", {"M1": TEST}, {"M2"}), ("Two", {"M3": TEST}, set()))
        self.assertEqual((r["errors"], r["pending"], r["mapped"]), ([], ["M2"], ["M1", "M3"]))

    def test_unmapped_non_pending_id_fails(self):
        r = self.check(("One", {"M1": TEST}, set()), ("Two", {"M3": TEST}, set()))
        self.assertEqual(r["unmapped"], ["M2"])
        self.assertEqual(r["errors"], ["M2 (One) is not mapped: add it to the map file for its "
                                       "section in tests/conformance_mcp/"])

    def test_reports_each_kind_of_problem(self):
        r = self.check(("One", {"M1": "tests/test_conformance.py:TestChecker.nope",
                                "M9": TEST, "R4": TEST}, {"M1", "M2"}),
                       ("Two", {"M2": TEST, "M3": TEST}, set()),
                       ("Two", {}, set()))
        errors = "\n".join(r["errors"])
        for expected in ("M1 is also in", "no method nope",
                         "M9 is not in docs/requirements-mcp.md",
                         "R4 is not in docs/requirements-mcp.md", "M2 is also in",
                         "section 'Two' is also in"):
            self.assertIn(expected, errors)

    def test_wrong_section_fails(self):
        r = self.check(("One", {"M1": TEST, "M2": TEST, "M3": TEST}, set()))
        self.assertIn("/x/0.py: M3 belongs to section 'Two'", "\n".join(r["errors"]))

    def test_ids_after_m108_cannot_be_pending(self):
        self.assertEqual(conformance.MN.last_pendable, 108)
        text = MCP_TEXT + "**M108** last\n**M109** new\n"
        r = conformance.check(text, [("/x/a.py", "One", {"M1": TEST, "M2": TEST}, set()),
                                     ("/x/b.py", "Two", {"M3": TEST}, {"M108", "M109"})],
                              reqs=conformance.MN)
        self.assertEqual(len(r["errors"]), 1, r["errors"])
        self.assertRegex(r["errors"][0], r"M109 is newer than M108 and can't be pending")


class TestMcpRequirements(unittest.TestCase):
    """docs/requirements-mcp.md: its own Mn IDs, linked from docs/requirements.md."""
    MCP = os.path.join(conformance.CODE, "docs", "requirements-mcp.md")

    def read(self, path):
        with open(path) as f:
            return f.read()

    def test_ids_are_unique_and_well_formed(self):
        text = self.read(self.MCP)
        ids = re.findall(r"\*\*([A-Z]+)(\d+)\*\*", text)
        self.assertTrue(ids)
        self.assertEqual({prefix for prefix, _ in ids}, {"M"}, "only Mn IDs, no Rn")
        numbers = [int(n) for _, n in ids]
        dups = sorted({n for n in numbers if numbers.count(n) > 1})
        self.assertEqual(dups, [], f"duplicate IDs: {dups}")
        self.assertEqual(numbers[0], 1, "IDs start at M1")

    def test_linked_from_requirements_without_m_ids(self):
        text = self.read(conformance.REQUIREMENTS)
        self.assertIn("(requirements-mcp.md)", text)
        self.assertNotRegex(text, r"\*\*M\d+\*\*")


if __name__ == "__main__":
    unittest.main()
