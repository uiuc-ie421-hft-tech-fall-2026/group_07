"""Check the import artifact locally. --promtool writes query fixtures for CI."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitoring.grafana import build

HOST = 'job="linux",instance="alpha"'
DISK = 'mountpoint="/",device="disk-a",fstype="ext4"'
SENSOR = 'chip="board",sensor="temp1"'


def cases():
    """Evaluate the actual dashboard expressions, including each duplicate stat/trend."""
    data = json.loads(build.OUTPUT.read_text(encoding="utf-8"))
    series = []

    def add(name, values, labels="", host=HOST):
        tags = host + ("," + labels if labels else "")
        series.append({"series": f"{name}{{{tags}}}", "values": values})

    add("up", "1+0x5")
    add("node_time_seconds", "10000+60x5")
    add("node_boot_time_seconds", "1000+0x4 10290")
    add("node_cpu_seconds_total", "0+30x5", 'cpu="0",mode="idle"')
    add("node_cpu_seconds_total", "0+60x5", 'cpu="1",mode="idle"')
    add("node_cpu_seconds_total", "0+30x5", 'cpu="0",mode="user"')
    add("node_memory_MemAvailable_bytes", "25+0x5")
    add("node_memory_MemTotal_bytes", "100+0x5")
    for tags, size in ((DISK, 100), ('mountpoint="/tmp",fstype="tmpfs"', 200),
                       ('mountpoint="/empty",fstype="ext4"', 0)):
        add("node_filesystem_size_bytes", f"{size}+0x5", tags)
        add("node_filesystem_avail_bytes", "40+0x5", tags)
    add("node_hwmon_temp_celsius", "52+0x5", SENSOR)
    for other in ('job="linux",instance="beta"', 'job="hub",instance="alpha"'):
        add("up", "1+0x5", host=other)
        add("node_boot_time_seconds", "20+0x5", host=other)
        add("node_time_seconds", "99+60x5", host=other)

    expected = {"Scrape": ("up", 1), "Uptime": ("", 10), "CPU": ("", 25), "Memory": ("", 75),
                "{{mountpoint}} · {{device}}": ("", 60), "{{chip}} · {{sensor}}": ("node_hwmon_temp_celsius", 52)}
    tests = []
    for state, up in (("healthy", "1+0x5"), ("failed", "1+0x4 0"), ("stale", "1+0x3 _ _"),
                      ("no-sensors", "1+0x5"), ("no-cpu", "1+0x5")):
        inputs = [dict(series[0], values=up)] + series[1:]
        if state == "no-sensors":
            inputs = [s for s in inputs if not s["series"].startswith("node_hwmon_")]
        if state == "no-cpu":
            inputs = [dict(series, values="0+30x2 _ _ _") if series["series"].startswith("node_cpu_") else series
                      for series in inputs]
        checks = []
        for panel in data["panels"]:
            for query in panel["targets"]:
                expr = query["expr"].replace("$job", "linux").replace("$instance", "alpha")
                legend = query["legendFormat"]
                name, value = expected[legend]
                tags = HOST
                if panel["id"] == 7:
                    tags += "," + DISK
                if panel["id"] == 8:
                    tags += "," + SENSOR
                labels = f"{name}{{{tags}}}"
                samples = [{"labels": labels, "value": value}]
                if (state == "stale" or (state == "no-sensors" and panel["id"] == 8)
                        or (state == "no-cpu" and legend == "CPU")):
                    samples = []
                if state == "failed":
                    samples = [{"labels": labels, "value": 0}] if legend == "Scrape" else []
                checks.append({"expr": expr, "eval_time": "5m", "exp_samples": samples})
                if state == "healthy" and legend == "Uptime":
                    checks.append({"expr": expr, "eval_time": "4m", "exp_samples": [{"labels": labels, "value": 9240}]})
        tests.append({"name": state, "interval": "1m", "input_series": inputs, "promql_expr_test": checks})
    return {"evaluation_interval": "1m", "tests": tests}


class DashboardTest(unittest.TestCase):
    def test_import_file_is_current_and_portable(self):
        self.assertEqual(build.OUTPUT.read_bytes(), build.render().encode())
        data = build.dashboard()
        self.assertEqual(data["__inputs"][0]["name"], "DS_PROMETHEUS")
        self.assertNotIn("http", build.render())
        variables = data["templating"]["list"]
        self.assertEqual([var["name"] for var in variables], ["job", "instance"])
        self.assertIn('job="$job"', variables[1]["query"]["query"])
        for var in variables:
            self.assertEqual(var["datasource"], build.SOURCE)
            self.assertFalse(var["multi"] or var["includeAll"])

    def test_layout_and_target_scoping(self):
        cells = set()
        panels = build.dashboard()["panels"]
        self.assertEqual([p["id"] for p in panels], list(range(1, 9)))
        for panel in panels:
            grid = panel["gridPos"]
            for x in range(grid["x"], grid["x"] + grid["w"]):
                self.assertIn(x, range(24))
                for y in range(grid["y"], grid["y"] + grid["h"]):
                    self.assertNotIn((x, y), cells)
                    cells.add((x, y))
            for target in panel["targets"]:
                self.assertEqual(target["datasource"], build.SOURCE)
                self.assertEqual(target["instant"], panel["type"] == "stat")
                self.assertIn(build.SCRAPE, target["expr"])
                for selector in target["expr"].split("{")[1:]:
                    self.assertTrue(selector.startswith(build.HOST))
        self.assertEqual(sum(len(t["promql_expr_test"]) for t in cases()["tests"]), 47)


if __name__ == "__main__":
    if sys.argv[1:] == ["--promtool"]:
        print(json.dumps(cases(), indent=2))
    else:
        unittest.main()
