"""Tests for tests/run.py, the parallel test runner."""
import os
import subprocess
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
import run  # noqa: E402


class Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ready = True

    def test_a(self):
        self.assertTrue(self.ready)

    def test_b(self):
        self.assertTrue(self.ready)


@testenv.slow
class SlowClass(unittest.TestCase):
    """Marked slow: only in --all and --slow runs (the marker's own test)."""
    def test_c(self):
        pass


class SlowMethod(unittest.TestCase):
    @testenv.slow
    def test_slow(self):
        pass

    def test_quick(self):
        pass


class TestRunner(unittest.TestCase):
    def test_units_are_tests_except_classes_with_shared_setup(self):
        units = run.discover(["test_run."])
        self.assertIn("test_run.TestRunner.test_units_are_tests_except_classes_with_shared_setup",
                      units)
        self.assertIn("test_run.Shared", units)
        self.assertFalse([u for u in units if u.startswith("test_run.Shared.")])

    def test_slow_tests_only_with_all_or_slow(self):
        quick = run.discover(["test_run.Slow"])
        self.assertEqual(quick, ["test_run.SlowMethod.test_quick"])
        slow = run.discover(["test_run.Slow"], which="slow")
        self.assertEqual(sorted(slow), ["test_run.SlowClass.test_c",
                                        "test_run.SlowMethod.test_slow"])
        self.assertEqual(sorted(run.discover(["test_run.Slow"], which="all")),
                         sorted(quick + slow))

    def test_a_module_marked_slow_is_slow(self):
        module = types.ModuleType("slow_module_for_test")
        module.SLOW = True
        sys.modules[module.__name__] = module
        self.addCleanup(sys.modules.pop, module.__name__)
        case = type("Case", (unittest.TestCase,), {"__module__": module.__name__,
                                                  "test_x": lambda self: None})
        self.assertTrue(run.is_slow(case("test_x")))
        module.SLOW = False
        self.assertFalse(run.is_slow(case("test_x")))
        self.assertFalse(run.is_slow(SlowMethod("test_quick")))

    def test_every_module_imports_in_the_runner(self):
        # A module that fails to import is one unit, run whole: slow marks unseen.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import run; "
                "print([u for u in run.discover(which='all') if '.' not in u])")
        p = subprocess.run([sys.executable, "-c", code, os.path.dirname(run.__file__)],
                           capture_output=True, text=True, cwd=os.path.dirname(run.CODE))
        self.assertEqual(p.stdout.strip(), "[]", p.stdout + p.stderr)

    def test_slow_modules_go_first(self):
        units = ["test_msm.A.test_x", "test_scripts.B.test_y", "test_scenarios.C.test_z"]
        self.assertEqual(run.order(units), [units[2], units[1], units[0]])

    def test_a_failing_unit_fails_the_run_with_its_output(self):
        ok = run.run_unit("test_run.Shared")
        self.assertEqual(ok[1], 0, ok[2])
        self.assertEqual(run.counts(ok[2]), (2, 0))
        bad = run.run_unit("test_run.NoSuchClass")
        self.assertNotEqual(bad[1], 0)
        self.assertIn("NoSuchClass", bad[2])

    def test_command_line(self):
        p = subprocess.run([sys.executable, run.__file__, "-j", "2", "test_run.Shared"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Ran 2 tests in 1 processes, 2 jobs", p.stdout)
        self.assertIn("quick set", p.stdout)
        p = subprocess.run([sys.executable, run.__file__, "--all", "test_run.SlowClass"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Ran 1 tests in 1 processes", p.stdout)
        p = subprocess.run([sys.executable, run.__file__, "test_run.SlowClass"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("--all", p.stderr)
        p = subprocess.run([sys.executable, run.__file__, "no-such-test"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)


if __name__ == "__main__":
    unittest.main()
