"""Skips for a tool or file a machine may lack, which the commit hook's machine has.

Without the openssl command, the repository root or the small-limit upload server, the tests that
need them skip. With KVM_TEST_REQUIRE=1, which scripts/check_staged.sh sets, those skips fail
instead, so a dependency lost from the hook's machine cannot quietly turn its checks off. What the
hook's machine lacks on purpose stays an ordinary skip: websockets 13 or later (WSL's Ubuntu 22.04
has no pip and packages an older one) and the optional 2 GiB stress upload.
"""

import os
import unittest


def required():
    return os.environ.get("KVM_TEST_REQUIRE") == "1"


def skip(test, reason):
    """test.skipTest(reason); a failure under KVM_TEST_REQUIRE=1."""
    if required():
        test.fail(f"{reason} (KVM_TEST_REQUIRE=1 makes this a failure)")
    test.skipTest(reason)


def needs(available, reason):
    """Like unittest.skipUnless(available, reason) on a test or class; a failure under KVM_TEST_REQUIRE=1."""
    if available:
        return lambda target: target
    if not required():
        return unittest.skip(reason)
    message = f"{reason} (KVM_TEST_REQUIRE=1 makes this a failure)"

    def fail(target):
        if isinstance(target, type):
            def set_up_class(cls):
                raise AssertionError(message)
            target.setUpClass = classmethod(set_up_class)
            return target

        def failing(self, *args, **kwargs):
            self.fail(message)
        failing.__name__, failing.__doc__ = target.__name__, target.__doc__
        return failing
    return fail
