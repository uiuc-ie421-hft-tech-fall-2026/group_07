"""Operator-triggered, read-only evidence snapshot for one configured BMC."""

import json
import os
from pathlib import Path
import threading
import time
import urllib.request


class DiagnosticRun:
    SOURCES = (("overview", "server_overview", {"events": 0}),
               ("inventory", "get_inventory", {}),
               ("events", "get_event_log", {"last": 20}))

    def __init__(self, hub, auth_url, state_dir):
        self.hub = hub
        self.auth_url = auth_url
        self.path = Path(state_dir) / "diagnostic-run.json"
        self.lock = threading.Lock()
        self.running = False

    def current(self):
        try:
            value = json.loads(self.path.read_text())
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def run(self, server, cookie, actor):
        if not isinstance(server, str) or server not in self.hub.targets:
            raise ValueError("select a configured BMC target")
        with self.lock:
            if self.running:
                raise ValueError("a diagnostic run is already in progress")
            self.running = True
        try:
            sources = {}
            for label, tool, options in self.SOURCES:
                try:
                    data, _ = self.hub.call(tool, {"server": server, **options},
                                            caller={"name": "diagnostic:" + actor, "access": "read"})
                    sources[label] = {"status": "observed", "data": data}
                except Exception as error:
                    sources[label] = {"status": "unavailable", "detail": str(error)[:300]}
            if getattr(self.hub, "screen_reader", None) is not None:
                # What the screen shows (read_screen: cache and rate limit bound the model's cost).
                try:
                    data, _ = self.hub.call("read_screen", {"server": server},
                                            caller={"name": "diagnostic:" + actor, "access": "read"})
                    sources["screen"] = {"status": "observed", "data": data}
                except Exception as error:
                    sources["screen"] = {"status": "unavailable", "detail": str(error)[:300]}
            try:
                request = urllib.request.Request(self.auth_url + "/api/agent/observation",
                                                 headers={"Cookie": cookie})
                with urllib.request.urlopen(request, timeout=8) as response:
                    data = json.loads(response.read(1 << 20))
                if not isinstance(data, dict):
                    raise ValueError("invalid local observation")
                sources["local"] = {"status": "observed", "scope": "hub-console-unlinked", "data": data}
            except Exception as error:
                sources["local"] = {"status": "unavailable", "scope": "hub-console-unlinked",
                                    "detail": str(error)[:300]}
            result = {"server": server, "recorded_at": time.time(), "recorded_by": actor,
                      "verification": "recorded-evidence-only", "sources": sources}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, separators=(",", ":")))
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            return result
        finally:
            with self.lock:
                self.running = False
