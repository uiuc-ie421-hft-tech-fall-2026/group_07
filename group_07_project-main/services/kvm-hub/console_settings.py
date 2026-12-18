"""Hub-wide console settings, shown in the Settings menu (the gear) and changed by an admin.

view_only_wake: whether a view-only BMC console (access = read in bmc-targets.ini) may wake a
sleeping host display with the console page's Wake button, one Left Shift tap. Off by default:
waking can raise the server's power draw or change its fan curve by changing its power state.

kvm-bmc-video asks for these on loopback (GET /hub/bmc-video-settings, which Caddy does not
proxy) each time a view-only viewer asks to wake and each time the console page lists the
servers, so a change takes effect without restarting it.

Kept in <state dir>/console-settings.json, written atomically.
"""

import json
import os
from pathlib import Path
import threading
import time

FILE_NAME = "console-settings.json"
DEFAULTS = {"view_only_wake": False}


class ConsoleSettings:
    def __init__(self, state_dir, clock=time.time):
        self.path = Path(state_dir) / FILE_NAME
        self.lock = threading.Lock()
        self.clock = clock

    def load(self):
        """The settings, with updated and updated_by. A missing or unreadable file, or a value of
        the wrong type, gives the default: a setting is never turned on by accident."""
        try:
            record = json.loads(self.path.read_text())
        except (OSError, ValueError):
            record = {}
        if not isinstance(record, dict):
            record = {}
        values = {name: record[name] if isinstance(record.get(name), type(default)) else default
                  for name, default in DEFAULTS.items()}
        values.update(updated=record.get("updated"), updated_by=record.get("updated_by"))
        return values

    def save(self, changes, actor):
        """Change some settings; returns the new record. Raises ValueError for an unknown name or a
        value of the wrong type, changing nothing."""
        if not isinstance(changes, dict) or not changes:
            raise ValueError("send the settings to change, e.g. {\"view_only_wake\": true}")
        for name, value in changes.items():
            if name not in DEFAULTS:
                raise ValueError(f"unknown console setting {name}")
            if not isinstance(value, type(DEFAULTS[name])):
                raise ValueError(f"{name} must be true or false")
        with self.lock:
            current = self.load()
            record = {name: current[name] for name in DEFAULTS}
            record.update(changes)
            record.update(updated=time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock())),
                          updated_by=actor)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f"{FILE_NAME}.{threading.get_ident()}.tmp")
            try:
                with open(temp, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, indent=1) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                try:
                    temp.unlink()
                except OSError:
                    pass
        return record
