"""Generate a portable Grafana dashboard without a live data source."""

import argparse
import json
from pathlib import Path

OUTPUT = Path(__file__).with_name("server-metrics.json")
SOURCE = {"type": "prometheus", "uid": "${DS_PROMETHEUS}"}
HOST = 'job="$job",instance="$instance"'
UP = f"up{{{HOST}}}"
SCRAPE = f"{UP} and (time() - timestamp({UP}) < 120)"


def live(expr):
    """Suppress old samples when the last scrape failed or collection stopped."""
    return f"({expr}) and on(job, instance) (({SCRAPE}) == 1)"


UPTIME = live(f"(node_time_seconds{{{HOST}}} - node_boot_time_seconds{{{HOST}}}) >= 0")
CPU_COUNTER = f'node_cpu_seconds_total{{{HOST},mode="idle"}}'
CPU = live(f'(100 * (1 - avg by(job, instance) (rate({CPU_COUNTER}[5m])))) and on(job, instance) (time() - max by(job, instance) (timestamp({CPU_COUNTER})) < 120)')
RAM = live(f"100 * (1 - node_memory_MemAvailable_bytes{{{HOST}}} / (node_memory_MemTotal_bytes{{{HOST}}} > 0))")
DISKS = HOST + ',fstype!~"tmpfs|devtmpfs|squashfs|overlay|ramfs|nsfs|iso9660",device_error!="1"'
STORAGE = live(f"100 * (1 - node_filesystem_avail_bytes{{{DISKS}}} / (node_filesystem_size_bytes{{{DISKS}}} > 0))")
TEMPS = live(f"node_hwmon_temp_celsius{{{HOST}}}")


def variable(name, label, expression):
    return {"type": "query", "name": name, "label": label, "datasource": SOURCE,
            "refresh": 1, "multi": False, "includeAll": False, "sort": 1,
            "query": {"query": expression, "refId": "StandardVariableQuery"}}


def panel(number, title, description, unit, series):
    stat = number <= 4
    grid = ({"x": (number - 1) * 6, "y": 0, "w": 6, "h": 4} if stat else
            {"x": (number - 5) % 2 * 12, "y": 4 + (number - 5) // 2 * 9, "w": 12, "h": 9})
    defaults = {"unit": unit, "noValue": "No data", "color": {"mode": "palette-classic"}}
    if unit == "percent":
        defaults.update(min=0, max=100, decimals=1)
    if stat:
        options = {"reduceOptions": {"calcs": ["last"], "values": False, "fields": ""},
                   "textMode": "value", "graphMode": "none", "colorMode": "value"}
        defaults["color"] = {"mode": "fixed", "fixedColor": "blue"}
    else:
        options = {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                   "tooltip": {"mode": "multi", "sort": "desc"}}
        defaults["custom"] = {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 9,
                              "spanNulls": False, "showPoints": "never"}
    if number == 1:
        defaults["mappings"] = [{"type": "value", "options": {
            "0": {"text": "Failed", "color": "red"}, "1": {"text": "OK", "color": "green"}}}]
    return {"id": number, "title": title, "description": description, "gridPos": grid,
            "type": "stat" if stat else "timeseries", "datasource": SOURCE, "options": options,
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "targets": [{"refId": chr(65 + i), "expr": expr, "legendFormat": legend,
                         "datasource": SOURCE, "instant": stat, "range": not stat, "format": "time_series"}
                        for i, (legend, expr) in enumerate(series)]}


def dashboard():
    return {
        "uid": "ie421-server-metrics", "title": "Server metrics", "schemaVersion": 39, "version": 1,
        "description": "Linux OS readings for one Prometheus job and instance. Missing readings stay blank.",
        "__inputs": [{"name": "DS_PROMETHEUS", "label": "Prometheus", "type": "datasource",
                      "pluginId": "prometheus", "pluginName": "Prometheus"}],
        "tags": ["ie421", "node-exporter"], "timezone": "browser", "refresh": "30s",
        "time": {"from": "now-6h", "to": "now"},
        "templating": {"list": [variable("job", "Job", "label_values(up, job)"),
                                variable("instance", "Server", 'label_values(up{job="$job"}, instance)')]},
        "panels": [
            panel(1, "Exporter scrape", "Last Prometheus scrape within two minutes. A failure does not prove power loss.",
                  "none", [("Scrape", SCRAPE)]),
            panel(2, "OS uptime", "Elapsed time since Linux boot, using the server clock.",
                  "dtdurations", [("Uptime", UPTIME)]),
            panel(3, "CPU busy", "Mean non-idle time across logical CPUs over five minutes.",
                  "percent", [("CPU", CPU)]),
            panel(4, "Memory used", "Share of physical memory outside MemAvailable.",
                  "percent", [("Memory", RAM)]),
            panel(5, "OS uptime over time", "A reset can indicate a reboot. Gaps mean no current sample.",
                  "dtdurations", [("Uptime", UPTIME)]),
            panel(6, "CPU and memory", "Five-minute CPU average and current memory use.",
                  "percent", [("CPU", CPU), ("Memory", RAM)]),
            panel(7, "Filesystem usage", "Space unavailable to ordinary users by mount, including reserved blocks.",
                  "percent", [("{{mountpoint}} · {{device}}", STORAGE)]),
            panel(8, "Hardware temperatures", "Linux hwmon sensors where available. Verify chip labels before attributing a board hotspot.",
                  "celsius", [("{{chip}} · {{sensor}}", TEMPS)]),
        ],
    }


def render():
    return json.dumps(dashboard(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output.write_text(render(), encoding="utf-8")
