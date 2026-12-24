"""API keys for the hub agent's model providers.

A key belongs to a provider: anthropic, openai, or local (any OpenAI-compatible API, where the "key"
is an address plus an optional key). Several keys per provider may be saved; the agent settings pick
one active key per provider (KEY_ANTHROPIC, KEY_OPENAI, KEY_LOCAL) and may give the chat or the
health check model its own (CHAT_KEY, WATCH_KEY). Secrets live only in this file (0600, next to
agent.conf) and are never sent back to the browser.
"""

import json
import os
from pathlib import Path
import threading
import time
import uuid

KEY_PROVIDERS = ("anthropic", "openai", "local")
PROVIDER_LABELS = {"anthropic": "Claude", "openai": "OpenAI", "local": "OpenAI-compatible API"}
MAX_KEYS = 50


class KeyStoreError(Exception):
    pass


def hint(secret):
    return ("…" + secret[-4:]) if secret and len(secret) > 8 else ("set" if secret else "")


class KeyStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self, writing=False):
        """The saved keys; none if the file cannot be read. A writer gets KeyStoreError instead, so that it never
        replaces what it could not read."""
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            if writing:
                raise KeyStoreError(f"could not read {self.path}, so nothing was changed: {error}") from error
            return []
        return [key for key in data.get("keys", []) if isinstance(key, dict) and key.get("id")]

    def _save(self, keys):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump({"keys": keys}, handle, indent=1)
        os.replace(temp, self.path)

    @staticmethod
    def public(key):
        return {"id": key["id"], "provider": key["provider"], "label": key.get("label", ""),
                "base_url": key.get("base_url", ""), "hint": hint(key.get("secret", "")),
                "created": key.get("created", "")}

    def list(self):
        return [self.public(key) for key in self._load()]

    def get(self, key_id):
        if not key_id:
            return None
        return next((key for key in self._load() if key["id"] == key_id), None)

    def for_provider(self, provider):
        return [key for key in self._load() if key["provider"] == provider]

    def add(self, provider, secret="", label="", base_url=""):
        secret, label, base_url = str(secret or "").strip(), " ".join(str(label or "").split())[:60], \
            str(base_url or "").strip()
        if provider not in KEY_PROVIDERS:
            raise KeyStoreError(f"provider must be one of {', '.join(KEY_PROVIDERS)}")
        if provider != "local" and not secret:
            raise KeyStoreError(f"enter the {PROVIDER_LABELS[provider]} API key")
        if provider == "local" and not base_url:
            raise KeyStoreError("enter the API's address, e.g. 192.168.1.50:11434")
        if any(ch in secret + label + base_url for ch in "\r\n"):
            raise KeyStoreError("keys, names and addresses must be one line")
        with self.lock:
            keys = self._load(writing=True)
            for key in keys:
                if key["provider"] == provider and key.get("secret", "") == secret and \
                        key.get("base_url", "") == base_url:
                    raise KeyStoreError(f"that key is already saved as {key.get('label') or key['id']!r}")
            if len(keys) >= MAX_KEYS:
                raise KeyStoreError(f"at most {MAX_KEYS} keys")
            count = sum(1 for key in keys if key["provider"] == provider)
            entry = {"id": "k" + uuid.uuid4().hex[:8], "provider": provider,
                     "label": label or f"{PROVIDER_LABELS[provider]} key {count + 1}",
                     "base_url": base_url, "secret": secret, "created": time.strftime("%Y-%m-%d")}
            keys.append(entry)
            self._save(keys)
            return entry

    def remove(self, key_id):
        with self.lock:
            keys = self._load(writing=True)
            kept = [key for key in keys if key["id"] != key_id]
            if len(kept) == len(keys):
                raise KeyStoreError(f"no key {key_id!r}")
            self._save(kept)
