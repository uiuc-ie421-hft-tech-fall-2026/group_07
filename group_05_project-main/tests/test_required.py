"""KVM_TEST_REQUIRE=1 turns the skips in required.py into failures, and the commit hook sets it."""

import os
from pathlib import Path
import unittest
from unittest import mock

import required

PROJECT = Path(__file__).resolve().parents[1]


def outcome(case):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    return {"run": result.testsRun, "skipped": len(result.skipped),
            "failed": len(result.failures) + len(result.errors)}


def cases():
    """A class needing something missing, a test needing it, and a test that skips inline."""
    @required.needs(False, "needs a missing tool")
    class WholeClass(unittest.TestCase):
        def test_one(self):
            pass

    class OneTest(unittest.TestCase):
        @required.needs(False, "needs a missing tool")
        def test_needing(self):
            pass

        def test_skipping(self):
            required.skip(self, "the tool is missing")

    return WholeClass, OneTest


class RequiredTest(unittest.TestCase):
    def test_skips_without_the_variable(self):
        with mock.patch.dict(os.environ, {"KVM_TEST_REQUIRE": ""}):
            whole, one = cases()
            self.assertEqual(outcome(whole), {"run": 1, "skipped": 1, "failed": 0})
            self.assertEqual(outcome(one), {"run": 2, "skipped": 2, "failed": 0})

    def test_fails_with_it(self):
        with mock.patch.dict(os.environ, {"KVM_TEST_REQUIRE": "1"}):
            whole, one = cases()
            self.assertEqual(outcome(whole)["failed"], 1)
            self.assertEqual(outcome(one), {"run": 2, "skipped": 0, "failed": 2})

    def test_what_is_there_runs_either_way(self):
        for value in ("", "1"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"KVM_TEST_REQUIRE": value}):
                ran = []

                @required.needs(True, "unused")
                class Present(unittest.TestCase):
                    def test_one(self):
                        ran.append(1)
                self.assertEqual(outcome(Present), {"run": 1, "skipped": 0, "failed": 0})
                self.assertEqual(ran, [1])

    def test_the_commit_hook_requires_them(self):
        self.assertIn("export KVM_TEST_REQUIRE=1", (PROJECT / "scripts" / "check_staged.sh").read_text())


if __name__ == "__main__":
    unittest.main()
