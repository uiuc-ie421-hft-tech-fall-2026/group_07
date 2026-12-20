"""Offline boot-cost reducer fixtures; no hardware boot is involved."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "evaluation/boot_cost.py"
spec = importlib.util.spec_from_file_location("boot_cost", SCRIPT)
boot_cost = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot_cost)


def event(run, phase, offset, boot_type="ram", **extra):
    return {"run": run, "phase": phase, "offset": offset, "boot_type": boot_type, **extra}


def complete_trace(run="cold", image_bytes=2048, first=5, last=8, boot_type="ram", completion=9):
    return [
        event(run, "power", 0, boot_type=boot_type),
        event(run, "firmware", 3, boot_type=boot_type),
        event(run, "menu_decision", 5, boot_type=boot_type),
        event(run, "operator_wait", 5, boot_type=boot_type, duration=2),
        event(run, "transfer", first, boot_type=boot_type, artifact="loader", bytes=512),
        event(run, "transfer", last, boot_type=boot_type, artifact="image", bytes=image_bytes),
        event(run, "transfer_complete", completion, boot_type=boot_type),
        event(run, "ram_usage", 11, boot_type=boot_type, bytes=4096),
        event(run, "prompt", 12, boot_type=boot_type),
    ]


class BootCostTest(unittest.TestCase):
    def test_reference_trace_separates_operator_wait_and_reports_costs(self):
        result = boot_cost.reduce_boot_events(complete_trace())
        row, = result["runs"]
        self.assertTrue(row["boot_completed"])
        self.assertTrue(row["measurement_complete"])
        self.assertEqual(row["incomplete_reasons"], [])
        self.assertEqual(row["durations"]["total_seconds"], 12)
        self.assertEqual(row["durations"]["excluding_operator_wait_seconds"], 10)
        self.assertEqual(row["operator_wait_seconds"], 2)
        self.assertEqual(row["durations"]["power_to_firmware_seconds"], 3)
        self.assertEqual(row["durations"]["firmware_to_menu_decision_seconds"], 2)
        self.assertEqual(row["durations"]["transfer_window_seconds"], 4)
        self.assertEqual(row["bytes"]["loader"], 512)
        self.assertEqual(row["bytes"]["image"], 2048)
        self.assertEqual(row["bytes"]["total"], 2560)
        self.assertAlmostEqual(row["rates"]["transfer_bytes_per_second"], 640)
        self.assertEqual(row["rates"]["boot_bytes_per_second"], 256)
        self.assertEqual(row["max_ram_bytes"], 4096)

    def test_runs_are_grouped_before_reduction_and_retries_add_bytes(self):
        events = complete_trace("cold")
        events += complete_trace("repeat", image_bytes=100, first=5, last=6)
        events += [event("cold", "transfer", 8.5, artifact="image", bytes=100)]
        rows = boot_cost.reduce_boot_events(events)["runs"]
        self.assertEqual([row["run"] for row in rows], ["cold", "repeat"])
        cold, repeat = rows
        self.assertEqual(cold["bytes"]["image"], 2148)
        self.assertEqual(cold["bytes"]["total"], 2660)
        self.assertAlmostEqual(cold["rates"]["transfer_bytes_per_second"], 665)
        self.assertEqual(repeat["bytes"]["total"], 612)
        self.assertEqual(repeat["rates"]["transfer_bytes_per_second"], 153)

    def test_cache_miss_and_hit_have_comparable_link_rates(self):
        hit = complete_trace("hit", image_bytes=100, first=5, last=6)
        miss = complete_trace("miss", image_bytes=900, first=5, last=9)
        rows = {row["run"]: row for row in boot_cost.reduce_boot_events(hit + miss)["runs"]}
        self.assertLess(rows["hit"]["bytes"]["total"], rows["miss"]["bytes"]["total"])
        self.assertNotEqual(rows["hit"]["rates"]["transfer_bytes_per_second"],
                            rows["miss"]["rates"]["transfer_bytes_per_second"])
        self.assertEqual(rows["hit"]["boot_type"], rows["miss"]["boot_type"])

    def test_missing_prompt_leaves_the_run_incomplete(self):
        events = [row for row in complete_trace() if row["phase"] != "prompt"]
        row, = boot_cost.reduce_boot_events(events)["runs"]
        self.assertFalse(row["boot_completed"])
        self.assertFalse(row["measurement_complete"])
        self.assertIn("missing_prompt", row["incomplete_reasons"])
        self.assertIsNone(row["durations"]["total_seconds"])
        self.assertIsNone(row["rates"]["boot_bytes_per_second"])

    def test_loader_only_never_counts_as_full_ram_image_transfer(self):
        events = [row for row in complete_trace() if not (
            row["phase"] == "transfer" and row.get("artifact") == "image")]
        row, = boot_cost.reduce_boot_events(events)["runs"]
        self.assertFalse(row["measurement_complete"])
        self.assertIn("missing_full_image_transfer", row["incomplete_reasons"])
        self.assertEqual(row["bytes"]["image"], 0)
        self.assertEqual(row["bytes"]["loader"], 512)

    def test_missing_bytes_are_unknown_not_zero_or_invented(self):
        events = [row for row in complete_trace() if row["phase"] not in ("transfer", "transfer_complete")]
        row, = boot_cost.reduce_boot_events(events)["runs"]
        self.assertFalse(row["bytes_known"])
        self.assertIsNone(row["bytes"]["total"])
        self.assertIsNone(row["bytes"]["image"])
        self.assertIsNone(row["rates"]["transfer_bytes_per_second"])
        self.assertIsNone(row["rates"]["boot_bytes_per_second"])
        self.assertIn("missing_transfer_bytes", row["incomplete_reasons"])
        self.assertTrue(row["boot_completed"])

    def test_observed_transfer_with_unknown_byte_count_still_reports_timing(self):
        events = complete_trace()
        for row in events:
            if row["phase"] == "transfer" and row.get("artifact") == "image":
                del row["bytes"]
        row, = boot_cost.reduce_boot_events(events)["runs"]
        self.assertTrue(row["boot_completed"])
        self.assertFalse(row["measurement_complete"])
        self.assertIn("unknown_transfer_bytes", row["incomplete_reasons"])
        self.assertIn("unknown_full_image_transfer", row["incomplete_reasons"])
        self.assertEqual(row["durations"]["total_seconds"], 12)
        self.assertEqual(row["durations"]["transfer_window_seconds"], 4)
        self.assertIsNone(row["bytes"]["total"])
        self.assertIsNone(row["bytes"]["image"])
        self.assertEqual(row["bytes"]["loader"], 512)

    def test_pre_boot_transfer_is_rejected_as_negative_evidence(self):
        events = complete_trace()
        events.insert(0, event("cold", "transfer", 0, artifact="loader", bytes=10))
        for row in events:
            if row["phase"] == "power":
                row["offset"] = 1
        with self.assertRaisesRegex(ValueError, "first transfer"):
            boot_cost.reduce_boot_events(events)

    def test_transfer_completion_is_optional_when_prompt_and_bytes_are_present(self):
        events = [row for row in complete_trace() if row["phase"] != "transfer_complete"]
        row, = boot_cost.reduce_boot_events(events)["runs"]
        self.assertTrue(row["measurement_complete"])
        self.assertEqual(row["incomplete_reasons"], [])
        self.assertTrue(row["boot_completed"])

    def test_malformed_clock_and_negative_durations_are_refused(self):
        bad_clock = complete_trace()
        del bad_clock[0]["offset"]
        with self.assertRaisesRegex(ValueError, "missing offset"):
            boot_cost.reduce_boot_events(bad_clock)
        backwards = complete_trace()
        backwards[0]["offset"] = 4  # power after firmware would imply a negative duration
        with self.assertRaisesRegex(ValueError, "negative duration"):
            boot_cost.reduce_boot_events(backwards)
        wait_too_long = complete_trace()
        for row in wait_too_long:
            if row["phase"] == "operator_wait":
                row["duration"] = 13
        with self.assertRaisesRegex(ValueError, "operator wait exceeds"):
            boot_cost.reduce_boot_events(wait_too_long)
        late_byte = complete_trace()
        late_byte[4]["offset"] = 9.5
        with self.assertRaisesRegex(ValueError, "transfer completion"):
            boot_cost.reduce_boot_events(late_byte)

    def test_data_disk_and_san_root_rows_remain_distinct(self):
        data = complete_trace("disk", boot_type="data-disk")
        san = complete_trace("san", boot_type="san-root")
        san += [event("san", "transfer", 10, boot_type="san-root", artifact="data", bytes=300)]
        rows = {row["run"]: row for row in boot_cost.reduce_boot_events(data + san)["runs"]}
        self.assertEqual(rows["disk"]["boot_type"], "data-disk")
        self.assertEqual(rows["san"]["boot_type"], "san-root")
        self.assertEqual(rows["san"]["bytes"]["data"], 300)
        self.assertEqual(rows["san"]["durations"]["transfer_window_seconds"], 5)
        self.assertEqual(rows["san"]["bytes"]["total"], 2860)
        self.assertEqual(rows["san"]["rates"]["transfer_bytes_per_second"], 572)
        self.assertEqual(rows["disk"]["bytes"]["data"], 0)

    def test_cli_writes_a_report_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "events.json"
            output_path = root / "report.json"
            input_path.write_text(json.dumps({"events": complete_trace()}))
            command = [sys.executable, str(SCRIPT), str(input_path), "--output", str(output_path)]
            first = subprocess.run(command, capture_output=True, text=True, timeout=5)
            self.assertEqual(first.returncode, 0, first.stderr)
            report = json.loads(output_path.read_text())
            self.assertEqual(report["runs"][0]["durations"]["excluding_operator_wait_seconds"], 10)
            second = subprocess.run(command, capture_output=True, text=True, timeout=5)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("exists", second.stderr)


if __name__ == "__main__":
    unittest.main()
