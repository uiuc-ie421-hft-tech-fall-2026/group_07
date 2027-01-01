"""Bounded telemetry history for the hub's fleet view.

The fleet poller and the node_exporter scraper already observe every server
continuously; this module keeps what they see as time series so the console
can graph history instead of only the latest reading.

Series recorded per server:
- ``cpu.percent``, ``mem.percent``, ``disk.percent`` from node_exporter vitals
- ``temp.<sensor>`` (degrees C) and ``fan.<sensor>`` (RPM) from BMC sensor readings

Honesty and resource rules:
- In-memory ring, pruned by age (default 24h) and by count per series.
- Samples closer together than MIN_SAMPLE_GAP_S for the same series are
  dropped: recording follows the observation cadence, never inventing points.
- When the clock is set back by more than CLOCK_JITTER_S, the points now in the
  future are never shown, and are deleted by the next sample of a series that
  holds any. Loading alone deletes none: a hub can boot with its clock behind.
- Disk state is a compact JSON snapshot per server, rewritten atomically at
  most every flush interval and loaded on startup. A restart loses at most
  one flush interval of history; the files are not an archive and must never
  grow past the retention window.
- Numeric values only. Non-finite or missing readings are skipped, never
  stored as zero.
"""

import json
import math
import os
import re
import threading
import time
from pathlib import Path

DEFAULT_RETENTION_S = 24 * 3600
MAX_POINTS_PER_SERIES = 2880
MIN_SAMPLE_GAP_S = 10
CLOCK_JITTER_S = 120          # a point further ahead of the clock than this means the clock was set back
FLUSH_INTERVAL_S = 600
MAX_SERIES_PER_SERVER = 128
MAX_SENSOR_NAME = 64

_KEY_SAFE = re.compile(r"[^A-Za-z0-9_. -]+")


def _clean_series_name(name):
    """Sensor names come from the BMC; keep them readable but bounded and safe."""
    text = _KEY_SAFE.sub("", str(name or "")).strip()[:MAX_SENSOR_NAME]
    return text or "unnamed"


class TelemetryHistory:
    def __init__(self, state_dir, retention_s=DEFAULT_RETENTION_S, clock=time.time,
                 flush_interval_s=FLUSH_INTERVAL_S, autosave=True):
        self.dir = Path(state_dir) / "telemetry"
        self.retention_s = retention_s
        self.clock = clock
        self.flush_interval_s = flush_interval_s
        self._lock = threading.Lock()
        # server -> series name -> list of [epoch, value], ascending by time
        self._series = {}
        self._dirty = set()
        self._stop = threading.Event()
        self._flush_thread = None
        self._load_all()
        if autosave:
            self._flush_thread = threading.Thread(target=self._flush_loop, daemon=True)
            self._flush_thread.start()

    # Recording -----------------------------------------------------------

    def record(self, server, series, value, at=None):
        """Append one numeric sample. Non-numeric or non-finite values are dropped."""
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            return
        at = float(at if at is not None else self.clock())
        value = round(float(value), 2)
        cutoff = at - self.retention_s
        with self._lock:
            # Judged against the clock, not this sample's time: a slow scrape arrives with an old one.
            limit = self.clock() + CLOCK_JITTER_S
            held = self._series.get(server, {}).get(series)
            if held and held[-1][0] > limit:
                self._drop_after(limit)
            server_series = self._series.setdefault(server, {})
            if len(server_series) >= MAX_SERIES_PER_SERVER and series not in server_series:
                return
            points = server_series.setdefault(series, [])
            if points and at - points[-1][0] < MIN_SAMPLE_GAP_S:
                return
            points.append([at, value])
            while points and points[0][0] < cutoff:
                points.pop(0)
            if len(points) > MAX_POINTS_PER_SERIES:
                del points[:len(points) - MAX_POINTS_PER_SERIES]
            self._dirty.add(server)

    def _drop_after(self, limit):
        """Delete every point later than limit. Caller must hold the lock."""
        for server, series in self._series.items():
            for points in series.values():
                while points and points[-1][0] > limit:
                    points.pop()
                    self._dirty.add(server)

    def record_usage(self, server, usage, at=None):
        """Record node_exporter vitals as percentages. Missing pieces are skipped."""
        if not isinstance(usage, dict) or usage.get("stale"):
            return
        cpu = usage.get("cpu")
        if isinstance(cpu, dict) and cpu.get("percent") is not None:
            self.record(server, "cpu.percent", cpu["percent"], at)
        memory = usage.get("memory")
        if isinstance(memory, dict) and memory.get("total_bytes"):
            self.record(server, "mem.percent",
                        100.0 * memory.get("used_bytes", 0) / memory["total_bytes"], at)
        storage = usage.get("storage")
        if isinstance(storage, dict) and storage.get("total_bytes"):
            self.record(server, "disk.percent",
                        100.0 * storage.get("used_bytes", 0) / storage["total_bytes"], at)

    def record_sensors(self, server, readings, at=None):
        """Record temperature and fan readings from a sensor list, keyed by sensor name."""
        if not isinstance(readings, list):
            return
        for sensor in readings:
            if not isinstance(sensor, dict):
                continue
            kind = sensor.get("kind")
            value = sensor.get("value")
            if kind not in ("temperature", "fan") or not isinstance(value, (int, float)):
                continue
            prefix = "temp." if kind == "temperature" else "fan."
            self.record(server, prefix + _clean_series_name(sensor.get("name")), value, at)

    # Reading -------------------------------------------------------------

    def snapshot(self, server):
        """API payload for one server: series with ascending [epoch, value] points."""
        now = self.clock()
        cutoff = now - self.retention_s
        limit = now + CLOCK_JITTER_S
        with self._lock:
            server_series = self._series.get(server) or {}
            series = {}
            for name in sorted(server_series):
                points = [point for point in server_series[name] if cutoff <= point[0] <= limit]
                if points:
                    series[name] = points
        return {"server": server, "series": series, "retention_s": self.retention_s,
                "generated_at": self.clock()}

    def servers(self):
        with self._lock:
            return sorted(self._series)

    # Persistence ---------------------------------------------------------

    def _path(self, server):
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(server))[:64] or "unknown"
        return self.dir / f"{safe}.json"

    def flush(self, server=None):
        """Rewrite dirty server snapshots atomically. Best effort: a failed write
        must never break the poller that produced the samples."""
        with self._lock:
            names = [server] if server else sorted(self._dirty)
            payloads = {}
            for name in names:
                if name in self._series:
                    payloads[name] = self.snapshot_unlocked(name)
            for name in names:
                self._dirty.discard(name)
        for name, series in payloads.items():
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                temp = self._path(name).with_suffix(".json.tmp")
                temp.write_text(json.dumps({"server": name, "series": series}))
                os.replace(temp, self._path(name))
            except (OSError, TypeError, ValueError):
                with self._lock:
                    self._dirty.add(name)

    def snapshot_unlocked(self, server):
        """Compact series dict for disk. Caller must hold the lock."""
        return {name: [[round(t, 1), v] for t, v in points]
                for name, points in sorted((self._series.get(server) or {}).items()) if points}

    def _load_all(self):
        if not self.dir.is_dir():
            return
        cutoff = self.clock() - self.retention_s
        try:
            files = sorted(self.dir.glob("*.json"))
        except OSError:
            return
        for path in files:
            try:
                data = json.loads(path.read_text())
                server = data["server"]
                series = data["series"]
                if not isinstance(server, str) or not isinstance(series, dict):
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue  # a damaged file is dropped, never trusted partially
            for name, points in series.items():
                if not isinstance(name, str) or not isinstance(points, list):
                    continue
                clean = []
                for point in points[-MAX_POINTS_PER_SERIES:]:
                    if (isinstance(point, list) and len(point) == 2
                            and isinstance(point[0], (int, float)) and isinstance(point[1], (int, float))
                            and math.isfinite(point[0]) and math.isfinite(point[1])
                            and point[0] >= cutoff):
                        clean.append([float(point[0]), float(point[1])])
                if clean and len(self._series.setdefault(server, {})) < MAX_SERIES_PER_SERVER:
                    self._series[server][name[:MAX_SENSOR_NAME + 8]] = sorted(clean)

    def _flush_loop(self):
        while not self._stop.wait(self.flush_interval_s):
            self.flush()

    def stop(self):
        self._stop.set()
        if self._flush_thread is not None:
            self._flush_thread.join(timeout=5)
        self.flush()
