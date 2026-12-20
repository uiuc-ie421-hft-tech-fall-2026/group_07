"""No hub, device, provider or background worker is needed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from test_delegation_policy import grant, context
from delegation_queue import DiagnosticQueue, transaction


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "queue.sqlite"
        self.q = DiagnosticQueue(self.path)
        self.local = datetime(2026, 11, 1, 1, 30)
        self.now = int(datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc).timestamp())
        self.g = grant(trigger="schedule", expires_at=self.now + 86400)
        self.c = context(trigger="schedule", now=self.now)

    def add(self, key="one", offset=0, cents=0):
        return self.q.enqueue(self.g, key, self.local + timedelta(seconds=offset),
                              "America/Chicago", 60, cents=cents)

    def consume(self, offset=0):
        now = self.now + offset
        return DiagnosticQueue(self.path).consume(
            now, lambda *args: (self.g, dict(self.c, now=now)),
            {("host-a", 3): ["private-reading"], ("host-b", 3): [1, 2]})

    def charges(self):
        with transaction(self.path) as db:
            return [dict(r) for r in db.execute("SELECT * FROM debits")]

    def test_fold_once_gap_never(self):
        self.assertTrue(self.add())
        self.assertFalse(self.q.enqueue(self.g, "two", self.local.replace(fold=1),
                                        "America/Chicago", 60))
        self.q.enqueue(self.g, "gap", datetime(2026, 3, 8, 2, 15), "America/Chicago", 60)
        self.assertIsNone(self.consume(-1))
        self.assertEqual(self.consume(), "complete")
        self.assertIsNone(self.consume(3600))
        first, gap = self.q.ledger()
        self.assertEqual((first["opens"], first["closes"]), (self.now, self.now + 60))
        self.assertEqual((gap["opens"], gap["status"]), (None, "missing_hour"))
        self.assertEqual(first["samples"], 1)
        self.assertNotIn("private-reading", str(first))

    def test_duplicate_alert_restart_and_race(self):
        self.g["trigger"] = self.c["trigger"] = "monitor"
        self.g["limits"]["daily_cents"] = 10
        self.assertTrue(self.add(cents=3))
        self.assertFalse(self.add(offset=1))
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertCountEqual(pool.map(self.consume, [0] * 8), ["complete"] + [None] * 7)
        self.assertFalse(self.add(offset=2))
        self.assertEqual([r["cents"] for r in self.charges()], [3])
        self.g["target"]["uuid"] = "host-b"
        self.assertTrue(self.add())

    def test_missed_window_does_not_catch_up(self):
        self.add()
        self.assertEqual(self.consume(60), "missed_window")
        self.assertIsNone(self.consume())
        self.assertEqual(self.charges(), [])

    def test_fresh_context_before_access(self):
        for i, (changes, reason) in enumerate([
                ({"pauses": {"manual_takeover": True}}, "paused"),
                ({"pauses": {"grant": True}}, "paused"),
                ({"provider_consent": {}}, "data_consent_withdrawn"),
                ({"ceilings": {}}, "untrusted_permissions"),
                ({"target": {"uuid": "host-a", "revision": 4}}, "target_revision_changed"),
                ({"grant_revision": 9}, "policy_drift"),
                ({"actor": {}}, "owner_mismatch")]):
            self.add(str(i), i)
            now = self.now + i
            self.assertEqual(self.q.consume(now, lambda *a: (self.g, dict(self.c, now=now, **changes)),
                                            None), reason)
        self.assertEqual(self.charges(), [])

    def test_rebound_or_missing_policy(self):
        self.add()
        self.add("two", 1)
        self.add("three", 2)
        self.assertEqual(self.q.consume(self.now, lambda *a: None, None), "unavailable_policy")
        self.assertEqual(self.q.consume(self.now + 1, lambda *a: (self.g, self.c), None),
                         "uncertain_time")
        self.g["grant_revision"] += 1
        self.assertEqual(self.consume(2), "policy_drift")
        self.assertEqual(self.charges(), [])

    def test_each_budget_survives_restart(self):
        for i, (key, limit) in enumerate([("model_turns", 1), ("tool_calls", 1),
                                          ("elapsed_seconds", 30), ("daily_cents", 3)]):
            with self.subTest(key=key):
                i *= 2
                self.g = grant(id=str(i), owner=str(i), trigger="schedule", expires_at=self.now + 120)
                self.c["actor"]["name"] = str(i)
                self.g["limits"].update(daily_cents=100)
                self.g["limits"][key] = limit
                self.add(str(i), i, 2)
                self.add(str(i) + "b", i + 1, 2)
                self.assertEqual(self.consume(i), "complete")
                self.assertEqual(self.consume(i + 1),
                                 "spend_exceeded" if key == "daily_cents" else "limit_exceeded")
        self.assertEqual(len(self.charges()), 4)

    def test_no_paid_default_or_control_fallback(self):
        self.add(cents=1)
        self.assertEqual(self.consume(), "spend_exceeded")
        self.add("two", 1)
        self.g["tasks"] = ["identify_led"]
        self.assertEqual(self.consume(1), "task_not_granted")
        self.assertEqual(self.charges(), [])

    def test_observed_usage_cannot_be_reset_by_stale_context(self):
        self.g["limits"]["tool_calls"] = 10
        self.c["usage"] = {"tool_calls": 9}
        self.add()
        self.assertEqual(self.consume(), "complete")
        self.c["usage"] = {}
        self.add("again", 1)
        self.assertEqual(self.consume(1), "limit_exceeded")

    def test_failure_before_commit_rolls_back_charge_and_queue_state(self):
        self.add()
        with transaction(self.path) as db:
            db.execute("""CREATE TRIGGER unavailable BEFORE UPDATE ON diagnostics
                          BEGIN SELECT RAISE(ABORT,'ledger unavailable'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "ledger unavailable"):
            self.consume()
        self.assertEqual(self.charges(), [])
        self.assertEqual(self.q.ledger()[0]["status"], "queued")
        with transaction(self.path) as db:
            db.execute("DROP TRIGGER unavailable")
        self.assertEqual(self.consume(), "complete")
        self.assertEqual(len(self.charges()), 1)

    def test_daily_allowance_is_shared_across_targets_and_resets_at_utc_midnight(self):
        self.g["limits"]["daily_cents"] = 1
        self.add(cents=1)
        self.assertEqual(self.consume(), "complete")
        self.g["target"]["uuid"] = self.c["target"]["uuid"] = "host-b"
        self.add(cents=1)
        self.assertEqual(self.consume(), "spend_exceeded")
        # 18:00 local is midnight UTC once standard time resumes.
        self.add("next", 16 * 3600 + 1800, 1)
        self.assertEqual(self.consume(17 * 3600 + 1800), "complete")
