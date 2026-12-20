"""Owner-only, local diagnostic previews. No tool, provider or dispatch dependency."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from delegation_policy import evaluate_delegation, ROLE_ACCESS
from playbook import endpoint_revision

TASKS = ("read_sensors", "collect_inventory")
LIMITS = {"tool_calls": 2, "model_turns": 1, "changes": 0, "elapsed_seconds": 60}


class GrantStore:
    def __init__(self, directory):
        self.path = Path(directory) / "delegation-v1.json"
        self.lock = threading.Lock()

    def _load(self):
        try:
            record = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("owners"), dict):
            raise ValueError("unsupported grant store")
        return record["owners"]

    def _write(self, owners):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as out:
            try:
                json.dump({"version": 1, "owners": owners}, out, allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
                os.replace(out.name, self.path)
            finally:
                Path(out.name).unlink(missing_ok=True)

    def takeover(self, server):
        """A manual takeover pauses every existing grant on that server, even after restart."""
        with self.lock:
            owners = self._load()
            changed = False
            for grants in owners.values():
                grant = grants.get(server)
                if grant and not grant["paused"]:
                    grant["paused"] = True
                    grant["revision"] += 1
                    changed = True
            if changed:
                self._write(owners)

    @staticmethod
    def _preview(owner, role, server, cfg, item, now, takeover):
        binding = endpoint_revision(cfg) if cfg else None
        result = {"server": server, "binding": binding, "revision": 0, "tasks": [], "decisions": {}}
        if not item:
            return result
        result.update({key: item[key] for key in ("revision", "tasks", "expires_at", "paused")})
        # Use the configured name and endpoint fingerprint together. Never follow a rename.
        grant = {"id": server, "owner": owner, "grant_revision": item["revision"],
                 "target": {"uuid": server, "revision": int(item["binding"], 16)},
                 "trigger": "schedule", "tasks": item["tasks"], "access": "read",
                 "limits": LIMITS, "expires_at": item["expires_at"], "data_consent": {"local": True}}
        context = {"now": now, "grant_revision": item["revision"], "trigger": "schedule",
                   "target": {"uuid": server, "revision": int(binding, 16)} if binding else None,
                   "actor": {"name": owner, "role": role, "effective_access": ROLE_ACCESS[role]},
                   "ceilings": {"agent_access": "read", "mcp": "read",
                                "target": cfg.get("access", "read") if cfg else None},
                   "pauses": {"grant": item["paused"], "manual_takeover": server == takeover},
                   "provider_consent": {"local": True}}
        for task in TASKS:
            decision = evaluate_delegation(grant, {"type": task}, context)
            result["decisions"][task] = decision.get("reason", decision["decision"])
        return result

    def request(self, owner, role, targets, takeover, body=None):
        with self.lock:
            now = int(time.time())
            owners = self._load()
            grants = owners.setdefault(owner, {})
            if body is not None:
                server = body.get("server")
                if not isinstance(server, str) or server not in set(targets) | set(grants):
                    raise ValueError("unknown server")
                old = grants.get(server, {})
                revision = body.get("revision")
                if type(revision) is not int or revision != old.get("revision", 0):
                    return 409, {"error": "Grant changed. Reload before saving."}
                fields = {"action", "server", "revision"}
                if body.get("action") == "pause" and old and set(body) == fields:
                    new = dict(old, paused=True)
                elif body.get("action") == "save" and set(body) == fields | {"tasks", "expires_at", "binding"}:
                    if server not in targets or body["binding"] != endpoint_revision(targets[server]):
                        return 409, {"error": "Target changed. Reload before saving."}
                    if server == takeover:
                        return 409, {"error": "Manual takeover is active."}
                    tasks, expiry = body["tasks"], body["expires_at"]
                    if (not isinstance(tasks, list) or not 1 <= len(tasks) <= len(TASKS)
                            or any(task not in TASKS for task in tasks) or len(set(tasks)) != len(tasks)
                            or type(expiry) is not int or not now < expiry <= now + 86400):
                        raise ValueError("select diagnostic tasks and an expiry within 24 hours")
                    if role != "admin" and (not old or old["paused"] or old["binding"] != body["binding"]
                                            or expiry > old["expires_at"] or not set(tasks) <= set(old["tasks"])):
                        return 403, {"error": "Only admins can create, renew, rebind or widen a grant."}
                    new = dict(tasks=tasks, binding=body["binding"], expires_at=expiry, paused=False)
                else:
                    raise ValueError("invalid grant action or fields")
                grants[server] = dict(new, revision=revision + 1)
                self._write(owners)
            return 200, {"owner": owner, "role": role, "preview_only": True, "now": now,
                         "grants": [self._preview(owner, role, key, targets.get(key), grants.get(key), now, takeover)
                                    for key in sorted(set(targets) | set(grants))]}
