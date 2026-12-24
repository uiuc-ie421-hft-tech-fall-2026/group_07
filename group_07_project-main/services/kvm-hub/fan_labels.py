"""Operator-assigned custom labels for raw BMC fan identifiers.

Labels are purely display metadata shown alongside the authoritative raw fan
number or sensor name reported by the BMC. Fan control safety logic never reads
or acts on these labels.

Stored in <state dir>/fan-labels.json, written atomically.
"""

import json
import os
from pathlib import Path
import re
import threading
import time

FILE_NAME = "fan-labels.json"
SIDECAR_ID = "@bmc"
SERVER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
MAX_LABEL = 64
MAX_FAN_KEY = 64
MAX_FANS_PER_SERVER = 64
MAX_SERVERS = 64


def _has_control_chars(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


class LabelStoreError(Exception):
    """The label file is there but cannot be read, so it must not be replaced."""


def normalize_server(value):
    """Validate a server scope: a bmc-targets.ini name or '@bmc' for the sidecar."""
    if not isinstance(value, str):
        raise ValueError("server must be a string")
    server = value.strip()
    if server == SIDECAR_ID or SERVER_RE.fullmatch(server):
        return server
    raise ValueError(f"invalid server name (expected a target name or {SIDECAR_ID})")


def normalize_fan_key(value):
    """Validate a raw fan identifier key."""
    if not isinstance(value, str):
        raise ValueError("fan must be a string")
    key = value.strip()
    if not key:
        raise ValueError("fan must not be empty")
    if len(key) > MAX_FAN_KEY:
        raise ValueError(f"fan identifier must be at most {MAX_FAN_KEY} characters")
    if _has_control_chars(key):
        raise ValueError("fan identifier must not contain control characters")
    return key


def normalize_label(value):
    """Normalize a custom fan label; None or whitespace-only clears the label."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("label must be a string or null")
    if _has_control_chars(value.replace("\t", " ").replace("\r", " ").replace("\n", " ")):
        raise ValueError("label must not contain control characters")
    clean = " ".join(value.split())
    if len(clean) > MAX_LABEL:
        raise ValueError(f"label must be at most {MAX_LABEL} characters")
    return clean


class FanLabelStore:
    def __init__(self, state_dir, clock=time.time):
        self.path = Path(state_dir) / FILE_NAME
        self.lock = threading.Lock()
        self.clock = clock

    def load(self):
        """Return sanitized stored labels. A missing or unreadable file yields an empty map."""
        try:
            record = self._read()
        except LabelStoreError:
            record = {}
        return self._clean(record)

    def _read(self):
        """The stored record; {} only when there is no file. Raises LabelStoreError otherwise."""
        try:
            record = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError) as error:
            raise self._unusable(type(error).__name__) from error
        if not isinstance(record, dict) or not isinstance(record.get("servers", {}), dict):
            raise self._unusable("not a label file")
        return record

    def _unusable(self, why):
        return LabelStoreError(f"Label not saved: {self.path} cannot be read ({why}). It was left as it is. "
                               "Repair or restore it, or move it aside to start with no labels.")

    @staticmethod
    def _clean(record):
        raw_servers = record.get("servers")
        servers = {}
        if isinstance(raw_servers, dict):
            for raw_server, raw_labels in raw_servers.items():
                if len(servers) >= MAX_SERVERS or not isinstance(raw_labels, dict):
                    continue
                try:
                    server = normalize_server(raw_server)
                except ValueError:
                    continue
                cleaned = {}
                for raw_fan, raw_label in raw_labels.items():
                    if len(cleaned) >= MAX_FANS_PER_SERVER:
                        break
                    try:
                        fan = normalize_fan_key(raw_fan)
                        label = normalize_label(raw_label)
                    except ValueError:
                        continue
                    if label:
                        cleaned[fan] = label
                if cleaned:
                    servers[server] = cleaned
        return {
            "servers": servers,
            "updated": record.get("updated") if isinstance(record.get("updated"), str) else None,
            "updated_by": record.get("updated_by") if isinstance(record.get("updated_by"), str) else None,
        }

    def get(self, server):
        """Return the label view for one server scope."""
        scope = normalize_server(server)
        with self.lock:
            record = self.load()
        return {
            "server": scope,
            "labels": dict(record["servers"].get(scope, {})),
            "max_length": MAX_LABEL,
            "updated": record["updated"],
            "updated_by": record["updated_by"],
        }

    def has_label(self, server, fan):
        """Return whether a stored label currently exists for (server, fan)."""
        scope = normalize_server(server)
        fan_key = normalize_fan_key(fan)
        with self.lock:
            record = self.load()
        return fan_key in record["servers"].get(scope, {})

    def has_server(self, server):
        """Return whether any stored labels currently exist for server."""
        scope = normalize_server(server)
        with self.lock:
            record = self.load()
        return bool(record["servers"].get(scope))

    def set_label(self, server, fan, label, actor):
        """Set or clear (empty/None) a custom label for one raw fan identifier.

        Returns (view, fan_key, clean_label). Writes atomically via fsync + replace.
        """
        scope = normalize_server(server)
        fan_key = normalize_fan_key(fan)
        clean = normalize_label(label)
        with self.lock:
            record = self._clean(self._read())  # never save over labels that could not be read
            servers = record["servers"]
            labels = dict(servers.get(scope, {}))
            if clean:
                if scope not in servers and len(servers) >= MAX_SERVERS:
                    raise ValueError(f"at most {MAX_SERVERS} servers can store fan labels")
                if fan_key not in labels and len(labels) >= MAX_FANS_PER_SERVER:
                    raise ValueError(f"at most {MAX_FANS_PER_SERVER} fan labels per server")
                labels[fan_key] = clean
                servers[scope] = labels
            else:
                labels.pop(fan_key, None)
                if labels:
                    servers[scope] = labels
                else:
                    servers.pop(scope, None)
            now = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock()))
            updated_record = {
                "servers": servers,
                "updated": now,
                "updated_by": actor,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f"{FILE_NAME}.{threading.get_ident()}.tmp")
            try:
                with open(temp, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(updated_record, indent=1, sort_keys=True) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
                if os.name != "nt":
                    directory = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            finally:
                try:
                    temp.unlink()
                except OSError:
                    pass
        view = {
            "server": scope,
            "labels": dict(servers.get(scope, {})),
            "max_length": MAX_LABEL,
            "updated": now,
            "updated_by": actor,
        }
        return view, fan_key, clean
