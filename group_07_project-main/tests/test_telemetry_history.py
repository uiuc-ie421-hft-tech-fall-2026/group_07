"""TelemetryHistory: bounded time series for fleet vitals and BMC sensors."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "kvm-hub"))

import telemetry_history as th


def make(clock=None, **kwargs):
    tmp = tempfile.TemporaryDirectory()
    history = th.TelemetryHistory(tmp.name, clock=clock or (lambda: 1000.0), autosave=False, **kwargs)
    history._tmp = tmp
    return history


class RecordTest(unittest.TestCase):

    def test_numeric_samples_accumulate_in_order(self):
        history = make()
        history.record("x9", "cpu.percent", 10.0, at=1000)
        history.record("x9", "cpu.percent", 20.0, at=1030)
        series = history.snapshot("x9")["series"]["cpu.percent"]
        self.assertEqual(series, [[1000.0, 10.0], [1030.0, 20.0]])

    def test_samples_closer_than_the_gap_are_dropped(self):
        history = make()
        history.record("x9", "cpu.percent", 10.0, at=1000)
        history.record("x9", "cpu.percent", 99.0, at=1005)  # inside 10s gap
        series = history.snapshot("x9")["series"]["cpu.percent"]
        self.assertEqual(len(series), 1)

    def test_non_finite_and_non_numeric_values_are_never_stored(self):
        history = make()
        for bad in (float("nan"), float("inf"), "12", None, True):
            history.record("x9", "cpu.percent", bad, at=1000)
        self.assertEqual(history.snapshot("x9")["series"], {})

    def test_retention_prunes_old_points(self):
        clock = [10000.0]
        history = make(clock=lambda: clock[0], retention_s=100)
        history.record("x9", "cpu.percent", 1.0, at=9800)   # older than window at snapshot time
        history.record("x9", "cpu.percent", 2.0, at=9970)
        series = history.snapshot("x9")["series"]["cpu.percent"]
        self.assertEqual([v for _, v in series], [2.0])

    def test_points_per_series_are_capped(self):
        end = 1000 + (th.MAX_POINTS_PER_SERIES + 50) * 15
        history = make(clock=lambda: end)
        for index in range(th.MAX_POINTS_PER_SERIES + 50):
            history.record("x9", "cpu.percent", 1.0, at=1000 + index * 15)
        series = history.snapshot("x9")["series"]["cpu.percent"]
        self.assertEqual(len(series), th.MAX_POINTS_PER_SERIES)
        self.assertEqual(series[0][0], 1000 + 50 * 15)  # oldest dropped first


class UsageTest(unittest.TestCase):

    def test_vitals_become_percentage_series(self):
        history = make()
        usage = {"cpu": {"percent": 33.3},
                 "memory": {"used_bytes": 30, "total_bytes": 100},
                 "storage": {"used_bytes": 60, "total_bytes": 200}}
        history.record_usage("x9", usage, at=1000)
        series = history.snapshot("x9")["series"]
        self.assertEqual(series["cpu.percent"], [[1000.0, 33.3]])
        self.assertEqual(series["mem.percent"], [[1000.0, 30.0]])
        self.assertEqual(series["disk.percent"], [[1000.0, 30.0]])

    def test_stale_or_partial_usage_is_skipped(self):
        history = make()
        history.record_usage("x9", {"stale": True, "cpu": {"percent": 5}}, at=1000)
        history.record_usage("x9", {"cpu": None}, at=1000)
        self.assertEqual(history.snapshot("x9")["series"], {})


class SensorTest(unittest.TestCase):

    def test_temperatures_and_fans_are_recorded_by_name(self):
        history = make()
        readings = [{"name": "CPU1 Temp", "kind": "temperature", "value": 41.0},
                    {"name": "FAN1", "kind": "fan", "value": 4200},
                    {"name": "12V Rail", "kind": "voltage", "value": 12.1},
                    {"name": "DIMMA1 Temp", "kind": "temperature", "value": "na"}]
        history.record_sensors("x9", readings, at=1000)
        series = history.snapshot("x9")["series"]
        self.assertEqual(series["temp.CPU1 Temp"], [[1000.0, 41.0]])
        self.assertEqual(series["fan.FAN1"], [[1000.0, 4200]])
        self.assertNotIn("voltage.12V Rail", series)   # out of scope for the graphs
        self.assertNotIn("temp.DIMMA1 Temp", series)   # non-numeric never stored


class PersistenceTest(unittest.TestCase):

    def test_flush_and_reload_round_trip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        history = th.TelemetryHistory(tmp.name, clock=lambda: 1000.0, autosave=False)
        history.record("x9", "cpu.percent", 10.0, at=900)
        history.flush()
        reloaded = th.TelemetryHistory(tmp.name, clock=lambda: 1000.0, autosave=False)
        series = reloaded.snapshot("x9")["series"]["cpu.percent"]
        self.assertEqual(series, [[900.0, 10.0]])

    def test_damaged_files_are_dropped_not_trusted(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name) / "telemetry"
        directory.mkdir()
        (directory / "x9.json").write_text("{not json")
        (directory / "x10.json").write_text(json.dumps({"server": "x10", "series": "oops"}))
        history = th.TelemetryHistory(tmp.name, clock=lambda: 1000.0, autosave=False)
        self.assertEqual(history.servers(), [])

    def test_expired_points_are_pruned_on_load(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name) / "telemetry"
        directory.mkdir()
        (directory / "x9.json").write_text(json.dumps(
            {"server": "x9", "series": {"cpu.percent": [[100.0, 5.0]]}}))
        history = th.TelemetryHistory(tmp.name, clock=lambda: 100000.0, autosave=False)
        self.assertEqual(history.snapshot("x9")["series"], {})


class ClockStepTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.now = [100000.0]

    def history(self):
        return th.TelemetryHistory(self.dir, clock=lambda: self.now[0], autosave=False)

    def times(self, history, series="cpu.percent", server="x9"):
        return [t for t, _ in history.snapshot(server)["series"].get(series, [])]

    def fast_hour(self, history):
        """One good point, then points stamped while the clock was an hour fast; then it is corrected."""
        history.record("x9", "cpu.percent", 1.0)
        self.now[0] += 3600
        for server, series in (("x9", "cpu.percent"), ("x9", "gone"), ("x10", "cpu.percent")):
            history.record(server, series, 2.0)
        self.now[0] -= 3540

    def test_recording_continues_after_the_clock_is_set_back(self):
        history = self.history()
        self.fast_hour(history)
        self.assertEqual(self.times(history), [100000.0])   # hidden before anything new arrives
        history.record("x9", "cpu.percent", 3.0)
        self.now[0] += 30
        history.record("x9", "cpu.percent", 4.0)
        self.assertEqual(self.times(history), [100000.0, 100060.0, 100090.0])
        self.now[0] += 7200                                 # the deleted points do not come back
        self.assertEqual(self.times(history), [100000.0, 100060.0, 100090.0])
        self.assertEqual(self.times(history, "gone"), [])
        self.assertEqual(self.times(history, server="x10"), [])

    def test_no_future_points_after_a_restart(self):
        history = self.history()
        self.fast_hour(history)
        history.flush()
        history = self.history()
        self.assertEqual(self.times(history), [100000.0])
        history.record("x9", "cpu.percent", 3.0)
        history.flush()
        self.now[0] += 7200
        reloaded = self.history()
        self.assertEqual(self.times(reloaded), [100000.0, 100060.0])
        self.assertEqual(self.times(reloaded, "gone"), [])

    def test_a_boot_with_the_clock_behind_deletes_nothing(self):
        history = self.history()
        history.record("x9", "cpu.percent", 1.0)
        history.flush()
        self.now[0] -= 3600
        history = self.history()                            # not yet synchronised
        history.flush()
        self.now[0] += 3600
        self.assertEqual(self.times(history), [100000.0])
        self.assertEqual(self.times(self.history()), [100000.0])

    def test_jitter_and_late_samples_delete_nothing(self):
        history = self.history()
        for step in range(3):
            self.now[0] = 100000.0 + 30 * step
            history.record("x9", "cpu.percent", 1.0)
        self.now[0] -= 45                                   # small step back
        history.record("x9", "cpu.percent", 2.0)
        self.assertEqual(self.times(history), [100000.0, 100030.0, 100060.0])
        self.now[0] = 100600.0
        history.record("x9", "cpu.percent", 3.0, at=99000)  # a scrape that took very long
        history.record("x9", "cpu.percent", 4.0)
        self.assertEqual(self.times(history), [100000.0, 100030.0, 100060.0, 100600.0])


if __name__ == "__main__":
    unittest.main()
