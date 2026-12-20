"""Offline transaction boundaries and a deliberately ambiguous mock reply."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_delegation_policy import context, grant
from delegation_queue import transaction
from delegation_reservations import ReservationModel, SimulatedLED, planned_start_review


class ReservationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "model.sqlite"
        self.led = SimulatedLED()
        self.model = ReservationModel(self.path, self.led)
        self.g = grant()
        self.c = context()

    def current(self, owner, grant_id, target):
        self.assertEqual(grant_id, self.g["id"])
        self.assertEqual((owner, target), ("casey", "host-a"))
        return self.g, self.c

    def reserve(self, n="s"):
        return self.model.reserve("run-" + n, n, self.g, self.c)

    def debits(self):
        with transaction(self.path) as db:
            return [tuple(row) for row in db.execute(
                "SELECT tool_calls, model_turns, changes, elapsed_seconds FROM debits")]

    def test_competing_reservations_and_dispatch(self):
        keys = [str(i) for i in range(12)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            status = list(pool.map(self.reserve, keys))
            self.assertCountEqual(status, ["reserved"] + ["busy"] * 11)
            step = keys[status.index("reserved")]
            self.assertEqual(self.model.manual("manual", "host-a", "alex"), "busy")
            results = list(pool.map(lambda _: self.model.dispatch(step, self.current), keys))
        self.assertCountEqual(results, ["verified"] + ["blocked"] * 11)
        self.assertEqual(self.led.calls, [(step, "host-a", 3, 15)])
        self.assertEqual(self.debits(), [(2, 1, 1, 30)])
        self.assertEqual(self.model.trace(step), ["intent:identify_led:15s", "unknown", "verified"])
        self.assertEqual(self.reserve(step), "duplicate")
        self.assertEqual(self.model.reserve("run-" + step, "other", self.g, self.c), "duplicate")
        self.assertEqual(self.reserve("another"), "limit_exceeded")

    def test_lost_reply_restart_duplicate_actor_and_read_only_reconciliation(self):
        self.reserve()
        self.assertEqual(self.model.dispatch("s", self.current, lose_reply=True), "unknown")
        restarted = ReservationModel(self.path, self.led)
        self.assertEqual(restarted.recover(), ["s"])
        self.assertEqual(restarted.cancel("s", "casey"), "unknown")
        other = grant(owner="alex")
        peer = context(actor=dict(self.c["actor"], name="alex"))
        with ThreadPoolExecutor(max_workers=6) as pool:
            attempts = list(pool.map(lambda i: restarted.reserve(str(i), "s", other, peer), range(12)))
        self.assertEqual(attempts, ["duplicate"] * 12)
        self.assertEqual(restarted.dispatch("s", self.current), "blocked")
        self.assertEqual(restarted.manual("m", "host-a", "alex", takeover=True), "busy")
        self.assertEqual(restarted.reserve("r2", "s2", other, peer), "busy")
        for bad in [None, ("host-b", 3, "verified"), ("host-a", 4, "verified"), ("host-a", 3)]:
            self.led.observations["s"] = bad
            self.assertEqual(restarted.reconcile("s"), "unknown")
        self.led.observations["s"] = ("host-a", 3, "verified")
        self.assertEqual(restarted.reconcile("s"), "verified")
        self.assertEqual(restarted.manual("m", "host-a", "alex"), "manual")
        self.assertEqual((len(self.led.calls), self.led.reads, len(self.debits())), (1, 5, 1))

    def test_audit_failure_rolls_back_intent_lease_and_cost(self):
        with transaction(self.path) as db:
            db.execute("""CREATE TRIGGER unavailable BEFORE INSERT ON journal
                          BEGIN SELECT RAISE(ABORT,'offline'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.reserve()
        self.assertEqual(self.model.trace("s"), [])
        self.assertEqual(self.debits(), [])
        self.assertEqual(self.model.dispatch("s", self.current), "blocked")
        self.assertFalse(self.led.calls)
        with transaction(self.path) as db:
            db.execute("DROP TRIGGER unavailable")
        self.assertEqual(self.reserve(), "reserved")

    def test_audit_lost_before_dispatch(self):
        self.reserve()
        with transaction(self.path) as db:
            db.execute("DROP TABLE journal")
        with self.assertRaises(sqlite3.OperationalError):
            self.model.dispatch("s", self.current)
        with self.assertRaises(RuntimeError):
            ReservationModel(self.path, self.led)
        self.assertFalse(self.led.calls)

    def test_takeover_and_manual_release(self):
        self.reserve()
        self.assertEqual(self.model.manual("m", "host-a", "alex", takeover=True), "manual")
        self.assertEqual(self.model.dispatch("s", self.current), "blocked")
        self.assertEqual(self.model.trace("s")[-1], "taken_over")
        self.assertEqual(self.reserve("next"), "busy")
        self.assertEqual(self.model.release_manual("m", "other"), "blocked")
        self.assertEqual(self.model.release_manual("m", "alex"), "released")
        self.assertFalse(self.led.calls)

    def test_cancel_and_restart_of_unused_approval(self):
        self.reserve()
        self.assertEqual(self.model.cancel("s", "other"), "blocked")
        self.assertEqual(self.model.cancel("s", "casey"), "cancelled")
        self.assertEqual(self.model.dispatch("s", self.current), "blocked")
        self.g["id"] = "new-grant"
        self.assertEqual(self.reserve("new"), "reserved")
        restarted = ReservationModel(self.path, self.led)
        self.assertEqual(restarted.dispatch("new", self.current), "blocked")
        self.assertEqual(restarted.recover(), [])
        self.assertEqual(self.model.dispatch("new", self.current), "blocked")
        self.assertEqual(restarted.trace("new")[-1], "expired")
        self.assertFalse(self.led.calls)

    def test_demotion_drift_pause_or_expiry_blocks_dispatch(self):
        for i, change in enumerate([dict(actor=dict(self.c["actor"], role="viewer")),
                                    dict(pauses={"manual_takeover": True}),
                                    dict(grant_revision=8), dict(now=1201), dict(now=900),
                                    dict(provider_enabled=False), dict(target={"uuid": "host-b"})]):
            self.g = grant(id=str(i))
            self.c = context()
            self.assertEqual(self.reserve(str(i)), "reserved")
            self.c.update(change)
            self.assertNotEqual(self.model.dispatch(str(i), self.current), "verified")
            self.c = context()
            self.assertEqual(self.model.dispatch(str(i), self.current), "blocked")
        self.assertFalse(self.led.calls)

    def test_planned_start_is_separate_even_with_current_evidence(self):
        target = self.g["target"]
        window = dict(job="job-1", target=target, armed=True, power="off", armed_at=800,
                      maintenance=False, operator_active=False, start=990, end=1100)
        record = dict(job="job-1", target=target, verified=True, at=900, valid_until=1010)
        self.assertEqual(planned_start_review(target, 1000, window, record), "owner_review_only")
        for changes in [dict(at=790), dict(valid_until=1000), dict(job="old"), dict(verified=False),
                        dict(target=dict(target, revision=4)), dict(at=1001)]:
            self.assertEqual(planned_start_review(target, 1000, window, dict(record, **changes)),
                             "unverified_shutdown")
        for changes in [dict(power="unknown"), dict(maintenance=True), dict(operator_active=True),
                        dict(armed=False), dict(end=1000)]:
            self.assertEqual(planned_start_review(target, 1000, dict(window, **changes), record),
                             "blocked")
        self.assertFalse(self.led.calls)
        self.assertFalse(self.debits())

    def test_crash_before_mock_acceptance_never_retries(self):
        self.reserve()
        with patch.object(self.led, "identify", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.model.dispatch("s", self.current)
        restarted = ReservationModel(self.path, self.led)
        self.assertEqual(restarted.recover(), ["s"])
        self.assertEqual(restarted.dispatch("s", self.current), "blocked")
        self.assertEqual(restarted.reconcile("s"), "unknown")
        self.assertEqual(restarted.manual("m", "host-a", "alex", takeover=True), "busy")
        self.assertEqual(self.led.calls, [])
        self.assertEqual(len(self.debits()), 1)

    def test_disappearing_intent_blocks_dispatch(self):
        self.reserve()
        with transaction(self.path) as db:
            db.execute("DELETE FROM journal")
        with self.assertRaisesRegex(RuntimeError, "missing audit intent"):
            self.model.dispatch("s", self.current)
        self.assertFalse(self.led.calls)

    def test_other_target_is_independent_and_wide_revision_is_exact(self):
        self.assertEqual(self.model.manual("m", "host-b", "alex"), "manual")
        rev = 2**128 - 1
        self.g["target"]["revision"] = self.c["target"]["revision"] = rev
        self.c["evidence"]["target_revision"] = rev
        self.assertEqual(self.reserve(), "reserved")
        self.assertEqual(self.model.dispatch("s", self.current), "verified")
        self.assertEqual(self.led.calls, [("s", "host-a", rev, 15)])
