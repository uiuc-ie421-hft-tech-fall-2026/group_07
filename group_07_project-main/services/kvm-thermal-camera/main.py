#!/usr/bin/env python3
"""Loopback-only thermal camera sidecar: reads a thermal camera (or a fake one), keeps the latest
frame with its statistics, renders a false-colour PNG, and saves snapshots on request.

kvm-web proxies /api/thermal-camera/* here with the session already checked (docs/THERMAL-CAMERA.md).
It talks to no BMC and no server: it only reads the camera.
"""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import camera_frames as frames  # noqa: E402
from camera_sources import SourceError, make_source  # noqa: E402

DEFAULT_PORT = 8005
SNAPSHOT_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{4}$")
SNAPSHOT_LIST_MAX = 50
SNAPSHOT_INTERVAL_S = 1.0


class ConfigError(Exception):
    pass


DEFAULTS = {
    "enabled": False, "source": "fake", "fps": 2.0, "server": "", "stale_s": 10.0,
    "snapshot_dir": "/var/lib/kvm/thermal-camera", "snapshot_keep": 100,
    "scale_min_c": None, "scale_max_c": None,
    "fake_width": 64, "fake_height": 48, "fake_ambient_c": 27.0, "fake_blob_c": 52.0, "fake_hotspot": None,
    "uvc_device": "/dev/video0", "uvc_width": 256, "uvc_height": 192, "uvc_ffmpeg": "/usr/bin/ffmpeg",
    "uvc_units_per_kelvin": 64.0,
}
SOURCES = ("fake", "uvc")


def _number(key, value, low, high):
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number") from None
    if not math.isfinite(number) or not low <= number <= high:
        raise ConfigError(f"{key} must be {low:g} to {high:g}")
    return number


def parse_config(text):
    """KEY=VALUE lines -> config dict. Unknown keys are an error, so a typo is not silently ignored."""
    config = dict(DEFAULTS)
    config["regions"] = []
    seen_regions = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigError(f"line {number}: expected KEY=VALUE")
        key, value = (part.strip() for part in line.split("=", 1))
        upper = key.upper()
        try:
            if upper.startswith("REGION_"):
                region = frames.parse_region(upper[len("REGION_"):], value)
                if region.name in seen_regions:
                    raise ConfigError(f"region {region.name} is defined twice")
                if len(config["regions"]) >= frames.MAX_REGIONS:
                    raise ConfigError(f"at most {frames.MAX_REGIONS} regions")
                seen_regions.add(region.name)
                config["regions"].append(region)
            elif upper == "ENABLED":
                if value not in ("0", "1"):
                    raise ConfigError("ENABLED must be 0 or 1")
                config["enabled"] = value == "1"
            elif upper == "SOURCE":
                if value not in SOURCES:
                    raise ConfigError("SOURCE must be " + " or ".join(SOURCES))
                config["source"] = value
            elif upper == "FPS":
                config["fps"] = _number(upper, value, 0.2, 8)
            elif upper == "SERVER":
                if value and not re.match(r"^[A-Za-z0-9._-]{1,64}$", value):
                    raise ConfigError("SERVER must be a server name from bmc-targets.ini")
                config["server"] = value
            elif upper == "STALE_S":
                config["stale_s"] = _number(upper, value, 2, 600)
            elif upper == "SNAPSHOT_DIR":
                if not value.startswith("/"):
                    raise ConfigError("SNAPSHOT_DIR must be an absolute path")
                config["snapshot_dir"] = value
            elif upper == "SNAPSHOT_KEEP":
                config["snapshot_keep"] = int(_number(upper, value, 1, 10000))
            elif upper in ("SCALE_MIN_C", "SCALE_MAX_C"):
                config[upper.lower()] = _number(upper, value, -40, 600) if value else None
            elif upper in ("FAKE_WIDTH", "FAKE_HEIGHT"):
                config[upper.lower()] = int(_number(upper, value, 4, 256 if upper == "FAKE_WIDTH" else 192))
            elif upper in ("FAKE_AMBIENT_C", "FAKE_BLOB_C"):
                config[upper.lower()] = _number(upper, value, -20, 300)
            elif upper == "FAKE_HOTSPOT":
                if not value:
                    config["fake_hotspot"] = None
                    continue
                parts = value.split(",")
                if len(parts) != 4:
                    raise ConfigError("FAKE_HOTSPOT is x,y,radius,peak_c (fractions of the frame, degrees C)")
                config["fake_hotspot"] = (_number(upper, parts[0], 0, 1), _number(upper, parts[1], 0, 1),
                                          _number(upper, parts[2], 0.005, 1), _number(upper, parts[3], -20, 600))
            elif upper == "UVC_DEVICE":
                if not value.startswith("/dev/"):
                    raise ConfigError("UVC_DEVICE must be a /dev path")
                config["uvc_device"] = value
            elif upper in ("UVC_WIDTH", "UVC_HEIGHT"):
                config[upper.lower()] = int(_number(upper, value, 8, 1024))
            elif upper == "UVC_FFMPEG":
                if not value.startswith("/"):
                    raise ConfigError("UVC_FFMPEG must be an absolute path")
                config["uvc_ffmpeg"] = value
            elif upper == "UVC_UNITS_PER_KELVIN":
                config["uvc_units_per_kelvin"] = _number(upper, value, 1, 1000)
            else:
                raise ConfigError(f"unknown key {key}")
        except ValueError as error:   # parse_region
            raise ConfigError(f"line {number}: {error}") from None
        except ConfigError as error:
            raise ConfigError(f"line {number}: {error}") from None
    if config["scale_min_c"] is not None and config["scale_max_c"] is not None \
            and config["scale_max_c"] <= config["scale_min_c"]:
        raise ConfigError("SCALE_MAX_C must be above SCALE_MIN_C")
    return config


def read_config(path):
    path = Path(path)
    if not path.exists():
        return {**DEFAULTS, "regions": []}
    return parse_config(path.read_text())


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class ThermalCamera:
    """The capture loop's latest frame and what is derived from it."""

    def __init__(self, config, source=None, clock=time.monotonic, wall=time.time):
        self.config = config
        self.source = source if source is not None else (make_source(config) if config["enabled"] else None)
        self.clock, self.wall = clock, wall
        self.lock = threading.Lock()
        self.frame = None
        self.reading = None
        self.png = None             # rendered on first request for the current frame
        self.updated_at = None      # clock()
        self.observed_epoch = None
        self.error = None
        self.frames = 0
        self.snapshot_lock = threading.Lock()
        self.last_snapshot = None

    # capture

    def capture_once(self):
        if self.source is None:
            return
        try:
            frame = self.source.read(self.wall())
            result = frames.reading(frame, self.config["regions"])
            result["scale"] = frames.scale_for(frame, self.config["scale_min_c"], self.config["scale_max_c"])
        except (SourceError, OSError, ValueError) as error:
            with self.lock:
                self.error = str(error)[:300]
            return
        with self.lock:
            self.frame, self.reading, self.png = frame, result, None
            self.updated_at, self.observed_epoch = self.clock(), self.wall()
            self.error = None
            self.frames += 1

    def run(self, stop):
        period = 1 / self.config["fps"]
        while not stop.is_set():
            started = self.clock()
            try:
                self.capture_once()
            except Exception as error:   # keep the loop alive whatever a source does
                print(f"kvm-thermal-camera: capture failed ({type(error).__name__})", file=sys.stderr)
                with self.lock:
                    self.error = "capture failed"
            if self.error:
                stop.wait(2)             # a missing camera: retry, but not in a tight loop
            elif not getattr(self.source, "paced", False):
                stop.wait(max(0.0, period - (self.clock() - started)))

    # views

    def stale(self):
        with self.lock:
            updated = self.updated_at
        return updated is None or self.clock() - updated > self.config["stale_s"]

    def status(self):
        with self.lock:
            frame, error, observed, count = self.frame, self.error, self.observed_epoch, self.frames
        config = self.config
        return {"configured": config["enabled"], "source": config["source"] if config["enabled"] else None,
                # No real-camera backend has been run against a camera yet; the fake needs none.
                "verified": False if config["enabled"] and config["source"] != "fake" else None,
                "server": config["server"] or None, "fps": config["fps"],
                "width": frame.width if frame else None, "height": frame.height if frame else None,
                "observed_at": iso(observed) if observed else None, "stale": self.stale(),
                "frames": count, "error": error,
                "regions": [region.public() for region in config["regions"]],
                "snapshots": self.config["enabled"]}

    def _sample(self):
        """Pin one capture while the producer continues publishing new frames."""
        with self.lock:
            frame, result, observed, error = self.frame, self.reading, self.observed_epoch, self.error
            updated = self.updated_at
        if result is None:
            return None, None
        return frame, {**result, "observed_at": iso(observed), "stale": self.clock() - updated > self.config["stale_s"],
                       "error": error, "source": self.config["source"], "server": self.config["server"] or None}

    def current(self, with_grid=False):
        """The latest reading, or None before the first frame."""
        frame, result = self._sample()
        if result is None:
            return None
        if with_grid:
            result["grid"] = frames.grid(frame)
        return result

    def image(self):
        with self.lock:
            if self.frame is None:
                return None
            if self.png is None:
                self.png = frames.frame_png(self.frame, self.reading["scale"])
            return self.png

    # snapshots

    def snapshot(self):
        """Save the current image and reading. Returns (status, body)."""
        if not self.snapshot_lock.acquire(blocking=False):
            return 409, {"error": "snapshot_in_progress"}
        try:
            now = self.clock()
            if self.last_snapshot is not None and now - self.last_snapshot < SNAPSHOT_INTERVAL_S:
                return 429, {"error": "too_many_snapshots"}
            frame, reading = self._sample()
            if reading is None or reading["stale"]:
                return 503, {"error": "no_fresh_frame"}
            image = frames.frame_png(frame, reading["scale"])
            folder = Path(self.config["snapshot_dir"])
            stamp = datetime.fromtimestamp(self.wall(), timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            snapshot_id = f"{stamp}-{secrets.token_hex(2)}"
            record = {"id": snapshot_id, "saved_at": iso(self.wall()), "reading": reading,
                      "image": snapshot_id + ".png"}
            try:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / (snapshot_id + ".png")).write_bytes(image)
                (folder / (snapshot_id + ".json")).write_bytes(json.dumps(record, separators=(",", ":")).encode())
            except OSError as error:
                print(f"kvm-thermal-camera: cannot save a snapshot: {error}", file=sys.stderr)
                return 500, {"error": "snapshot_not_saved"}
            self.last_snapshot = now
            self.prune(folder)
            return 200, {"status": "ok", "id": snapshot_id, "saved_at": record["saved_at"],
                         "observed_at": reading["observed_at"], "max_c": reading["max_c"],
                         "min_c": reading["min_c"], "hottest": reading["hottest"],
                         "alerts": reading["alerts"], "regions": [
                             {"name": item["name"], "max_c": item["max_c"], "state": item["state"]}
                             for item in reading["regions"]]}
        finally:
            self.snapshot_lock.release()

    def snapshot_ids(self, folder=None):
        folder = Path(folder or self.config["snapshot_dir"])
        try:
            names = [path.stem for path in folder.glob("*.json") if SNAPSHOT_ID.match(path.stem)]
        except OSError:
            return []
        return sorted(names, reverse=True)

    def prune(self, folder):
        for snapshot_id in self.snapshot_ids(folder)[self.config["snapshot_keep"]:]:
            for suffix in (".png", ".json"):
                try:
                    (folder / (snapshot_id + suffix)).unlink()
                except OSError:
                    pass

    def snapshots(self):
        listed = []
        for snapshot_id in self.snapshot_ids()[:SNAPSHOT_LIST_MAX]:
            try:
                record = json.loads((Path(self.config["snapshot_dir"]) / (snapshot_id + ".json")).read_text())
                reading = record.get("reading") or {}
                listed.append({"id": snapshot_id, "saved_at": record.get("saved_at"),
                               "max_c": reading.get("max_c"), "min_c": reading.get("min_c"),
                               "alerts": [item.get("region") for item in reading.get("alerts", [])]})
            except (OSError, ValueError, AttributeError):
                continue
        return {"snapshots": listed}

    def snapshot_file(self, name):
        stem, _, suffix = name.rpartition(".")
        if suffix not in ("png", "json") or not SNAPSHOT_ID.match(stem):
            return None
        try:
            return (Path(self.config["snapshot_dir"]) / name).read_bytes()
        except OSError:
            return None

    def close(self):
        if self.source is not None:
            self.source.close()


def handler_for(camera):
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, content_type="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlsplit(self.path)
            try:
                query = parse_qs(parsed.query, strict_parsing=True) if parsed.query else {}
            except ValueError:
                self.send(400, {"error": "invalid_query"})
                return
            if parsed.path == "/status" and not query:
                self.send(200, camera.status())
                return
            if not camera.config["enabled"]:
                self.send(503, {"error": "thermal_camera_off"})
                return
            if parsed.path == "/reading":
                if query and query != {"grid": ["1"]}:
                    self.send(400, {"error": "invalid_query"})
                    return
                result = camera.current(with_grid=bool(query))
                self.send(200, result) if result else self.send(503, {"error": "no_frame_yet", "detail": camera.error})
            elif parsed.path == "/frame.png" and not query:
                image = camera.image()
                self.send(200, image, "image/png") if image else self.send(503, {"error": "no_frame_yet"})
            elif parsed.path == "/snapshots" and not query:
                self.send(200, camera.snapshots())
            elif parsed.path.startswith("/snapshots/") and not query:
                name = parsed.path[len("/snapshots/"):]
                data = camera.snapshot_file(name)
                if data is None:
                    self.send(404, {"error": "not_found"})
                else:
                    self.send(200, data, "image/png" if name.endswith(".png") else "application/json")
            else:
                self.send(404, {"error": "not_found"})

        def do_POST(self):
            length = self.headers.get("Content-Length", "0")
            if not length.isdecimal() or int(length) > 256:
                self.send(400, {"error": "invalid_body"})
                return
            self.rfile.read(int(length))
            if urlsplit(self.path).path != "/snapshot":
                self.send(404, {"error": "not_found"})
                return
            if not camera.config["enabled"]:
                self.send(503, {"error": "thermal_camera_off"})
                return
            self.send(*camera.snapshot())

        def log_message(self, _format, *_args):
            pass

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default="/etc/kvm/thermal-camera.conf")
    parser.add_argument("--port", type=int, default=int(os.environ.get("KVM_THERMAL_CAMERA_PORT") or DEFAULT_PORT))
    parser.add_argument("--check", action="store_true", help="read the config, take one frame, print it and exit")
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
    except (ConfigError, OSError) as error:
        print(f"kvm-thermal-camera: {args.config}: {error}", file=sys.stderr)
        return 2
    camera = ThermalCamera(config)
    if args.check:
        camera.capture_once()
        result = camera.current()
        print(json.dumps(result or {"error": camera.error or "camera off (ENABLED=0)"}, indent=1))
        camera.close()
        return 0 if result else 1
    stop = threading.Event()
    thread = threading.Thread(target=camera.run, args=(stop,), daemon=True)
    thread.start()

    def terminate(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(camera)) as server:
            server.serve_forever()
    finally:
        stop.set()
        camera.close()
        thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
