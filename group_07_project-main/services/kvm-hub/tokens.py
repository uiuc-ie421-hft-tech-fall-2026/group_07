"""Bearer tokens the hub issues to agents that connect to /mcp from other machines.

Stored as `name:sha256(token):access:created` lines in a 0600 file; the token
itself is shown once when it is created and never written down by the hub.
"""

import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import threading
import time

TOKENS_PATH = "/etc/kvm/hub-tokens"
ACCESS_LEVELS = ("read", "control", "full", "nbd")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}")
PREFIX = "khub_"


class TokenError(Exception):
    pass


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class TokenStore:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("KVM_HUB_TOKENS") or TOKENS_PATH)
        self.lock = threading.Lock()

    def _read(self, writing=False):
        """The saved entries. A file that cannot be read has none, so verify() refuses every token; a writer
        gets TokenError instead, so that it never replaces tokens it could not read."""
        entries = []
        try:
            lines = self.path.read_text().splitlines()
        except FileNotFoundError:
            return entries
        except (OSError, ValueError) as error:
            if writing:
                raise TokenError(f"could not read {self.path}, so nothing was changed: {error}") from error
            return entries
        for line in lines:
            parts = line.strip().split(":")
            if len(parts) >= 3 and not line.startswith("#") and parts[2] in ACCESS_LEVELS:
                entries.append({"name": parts[0], "hash": parts[1], "access": parts[2],
                                "created": int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else None})
        return entries

    def _write(self, entries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            for entry in entries:
                handle.write(f"{entry['name']}:{entry['hash']}:{entry['access']}:{entry['created'] or 0}\n")
        os.replace(temp, self.path)

    def list(self):
        return [{key: entry[key] for key in ("name", "access", "created")} for entry in self._read()]

    def add(self, name, access="control"):
        if not NAME_RE.fullmatch(name or ""):
            raise TokenError("token name: letters, digits, '.', '_' or '-' (up to 48)")
        if access not in ACCESS_LEVELS:
            raise TokenError(f"access must be one of {', '.join(ACCESS_LEVELS)}")
        token = PREFIX + secrets.token_urlsafe(32)
        with self.lock:
            entries = [entry for entry in self._read(writing=True) if entry["name"] != name]
            entries.append({"name": name, "hash": digest(token), "access": access, "created": int(time.time())})
            self._write(entries)
        return token

    def remove(self, name):
        with self.lock:
            entries = self._read(writing=True)
            kept = [entry for entry in entries if entry["name"] != name]
            if len(kept) == len(entries):
                return False
            self._write(kept)
            return True

    def verify(self, token):
        """The token's entry ({name, access}) or None."""
        if not token or not token.startswith(PREFIX):
            return None
        wanted = digest(token)
        match = None
        for entry in self._read():
            if hmac.compare_digest(entry["hash"], wanted):
                match = entry
        return match and {"name": match["name"], "access": match["access"]}
