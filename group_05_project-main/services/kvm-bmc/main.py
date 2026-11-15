#!/usr/bin/env python3
"""Loopback-only cached, read-only BMC telemetry sidecar."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import urllib.error
from urllib.parse import parse_qs, urlsplit

from probe import ProbeError, RedfishClient, read_config


class SnapshotCache:
    def __init__(self, config, client_factory=RedfishClient, clock=time.monotonic):
        self.config = config
        self.client_factory = client_factory
        self.clock = clock
        self.lock = threading.Lock()
        self.data = None
        self.observed_at = None
        self.updated_at = None
        self.error = None

    def poll_once(self):
        if not self.config["enabled"]:
            return
        try:
            data = self.client_factory(self.config).snapshot()
            if not isinstance(data, dict):
                raise ProbeError("invalid BMC snapshot")
            with self.lock:
                self.data = data
                self.observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.updated_at = self.clock()
                self.error = None
        except (ProbeError, urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError):
            with self.lock:
                self.error = "BMC telemetry unavailable"

    def run(self, stop):
        while not stop.is_set():
            self.poll_once()
            stop.wait(self.config.get("poll_interval_s", 3))

    def snapshot(self):
        with self.lock:
            data = self.data
            observed_at = self.observed_at
            updated_at = self.updated_at
            error = self.error
        interval = self.config.get("poll_interval_s", 3)
        stale = updated_at is None or self.clock() - updated_at > max(2 * interval, 5) or error is not None
        return {"configured": self.config["enabled"], "reachable": bool(data) and not stale,
                "stale": stale, "observed_at": observed_at, "error": error,
                "protocol": "redfish" if self.config["enabled"] else None,
                "power": data.get("power") if data else None,
                "firmwareVersion": data.get("firmwareVersion") if data else None,
                "sensors": data.get("sensors", []) if data else [],
                "events": data.get("events", []) if data else []}


def handler_for(cache):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path not in ("/health", "/sensors", "/events"):
                self.send_error(404)
                return
            try:
                params = parse_qs(parsed.query, strict_parsing=True) if parsed.query else {}
            except ValueError:
                self.send_error(400)
                return
            if parsed.query and (parsed.path != "/events" or set(params) != {"since"} or len(params["since"]) != 1):
                self.send_error(400)
                return
            since = params.get("since", [None])[0]
            if since and (len(since) != 20 or since[4] != "-" or since[7] != "-" or
                          since[10] != "T" or since[13] != ":" or since[16] != ":" or
                          since[19] != "Z" or not all(since[i].isdigit() for i in
                          list(range(4)) + list(range(5, 7)) + list(range(8, 10)) +
                          list(range(11, 13)) + list(range(14, 16)) + list(range(17, 19)))):
                self.send_error(400)
                return
            snapshot = cache.snapshot()
            if parsed.path == "/health":
                result = {key: snapshot[key] for key in (
                    "configured", "reachable", "stale", "observed_at", "error", "protocol",
                    "power", "firmwareVersion")}
            else:
                key = parsed.path[1:]
                result = {"reachable": snapshot["reachable"], "stale": snapshot["stale"],
                          "observed_at": snapshot["observed_at"], key: snapshot[key]}
                if key == "events" and since:
                    result[key] = [item for item in result[key] if isinstance(item.get("ts"), str) and item["ts"] >= since]
            body = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_error(405)

        def log_message(self, _format, *_args):
            pass

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/etc/kvm/bmc.conf")
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args(argv)
    config = read_config(args.config)
    cache = SnapshotCache(config)
    stop = threading.Event()
    thread = threading.Thread(target=cache.run, args=(stop,), daemon=True)
    thread.start()
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(cache)) as server:
            server.serve_forever()
    finally:
        stop.set()
        thread.join(timeout=1)


if __name__ == "__main__":
    main()
