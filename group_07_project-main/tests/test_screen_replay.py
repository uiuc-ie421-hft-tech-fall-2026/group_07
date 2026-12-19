"""Offline S6 evaluation. No hub, keys or external inference."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
import screen_replay as replay  # noqa: E402


def reply(label, state):
    return {"sha256": label["sha256"], "reply": json.dumps({"state": state, "summary": "Test only"})}


class ScreenReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.labels = json.loads((replay.SCREENS / "labels.json").read_text())

    def test_baseline_recognizes_both_blanks_and_abstains_on_text(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network access")):
            report = replay.evaluate()
        self.assertEqual(report["mode"], "local_only")
        self.assertNotIn("model_stage", report)
        self.assertEqual({row["expected"] for row in report["frames"]}, set(replay.screen_read.STATES) - {"unknown"})
        for row in report["frames"]:
            blank = row["expected"] == "blank_or_asleep"
            self.assertEqual(row["predicted"], "blank_or_asleep" if blank else "unknown")
        self.assertEqual(report["summary"]["correct"], 2)
        self.assertEqual(report["summary"]["abstained"], 10)
        self.assertEqual(report["summary"]["accuracy"], 2 / 12)

    def test_actual_reader_validates_replies_by_digest_and_keeps_missing_cases(self):
        records = [reply(self.labels[2], "not_a_state"), reply(self.labels[1], "kernel_panic"),
                   reply(self.labels[0], "bios_post"), reply(self.labels[9], "login_prompt")]
        with patch("socket.socket.connect", side_effect=AssertionError("network access")):
            report = replay.evaluate(records)
        rows = report["frames"]
        self.assertEqual([row["source"] for row in rows[:4]], ["saved_reply", "saved_reply", "invalid", "missing"])
        self.assertTrue(rows[0]["correct"])
        self.assertFalse(rows[1]["correct"])
        self.assertEqual(rows[9]["source"], "local")
        self.assertEqual(report["summary"]["accuracy"], 3 / 12)
        self.assertEqual(report["model_stage"]["accuracy"], 1 / 10)
        self.assertEqual(report["model_stage"]["coverage"], 2 / 10)
        self.assertEqual(report["model_stage"]["accuracy_when_classified"], 0.5)
        self.assertIsNone(replay.evaluate([])["model_stage"]["accuracy_when_classified"])

    def test_confidence_overflow_is_an_abstention_and_next_frame_is_scored(self):
        malformed = reply(self.labels[0], "bios_post")
        malformed["reply"] = json.dumps({"state": "bios_post", "summary": "POST", "confidence": 10 ** 320})
        report = replay.evaluate([malformed, reply(self.labels[1], "bios_setup")])
        first, second = report["frames"][:2]
        self.assertEqual((first["source"], first["predicted"]), ("invalid", "unknown"))
        self.assertTrue(second["correct"])
        self.assertEqual(report["model_stage"]["abstained"], 9)
        self.assertEqual(report["model_stage"]["accuracy"], 1 / 10)

    def test_wrong_or_duplicate_frame_and_reply_digests_fail(self):
        entry = reply(self.labels[0], "bios_post")
        for records in ([entry, entry], [dict(entry, sha256="0" * 64)], [dict(entry, reply=42)], {}):
            with self.assertRaises(ValueError):
                replay.evaluate(records)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            name = self.labels[0]["file"]
            (folder / name).write_bytes((replay.SCREENS / name).read_bytes())
            for labels in ([dict(self.labels[0], sha256="wrong")], [self.labels[0]] * 2,
                           [dict(self.labels[0], expected="unknown")], []):
                (folder / "labels.json").write_text(json.dumps(labels))
                with self.assertRaises(ValueError):
                    replay.evaluate(folder=folder)

    def test_cli_never_replaces_an_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            command = [sys.executable, replay.__file__, "--output", str(path)]
            subprocess.run(command, check=True, capture_output=True, timeout=15)
            self.assertEqual(json.loads(path.read_text())["dataset"], "synthetic")
            path.write_text("keep")
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(path.read_text(), "keep")
