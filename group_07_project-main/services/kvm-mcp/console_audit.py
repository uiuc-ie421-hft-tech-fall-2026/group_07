"""Records in kvm-web's audit log (POST /api/audit/internal, docs/AUTH.md), so the console's Activity
view shows what the hub, its agent and the BMC tools did. kvm-hub and kvm-mcp keep their own JSONL
audit files as before; this sends a copy. Best effort: a missing token (no kvm-web on this machine)
or a refused request never stops the action being recorded locally."""

import json
import os
from pathlib import Path
import re
import threading
import urllib.error
import urllib.request

META_MAX = 3500   # kvm-web allows 4096 bytes of meta, and adds "source"

# Records the caller already sends to the console itself, in a richer form (routine.py).
SENT_ELSEWHERE = {"routine_sweep"}


def _short(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _printable(text, limit):
    return _short(re.sub(r"[\x00-\x1f\x7f]", " ", str(text)), limit)


def send(source, action, result, target, meta, user=None, timeout=5):
    """POST one record. Returns "ok", "off", or why it was not written."""
    token_path = os.environ.get("KVM_AUDIT_TOKEN_PATH") or "/run/kvm/audit.token"
    if token_path == "off":
        return "off"
    try:
        token = Path(token_path).read_text().strip()
    except OSError:
        return "no token (kvm-web not running?)"
    if not token:
        return "no token (kvm-web not running?)"
    base = (os.environ.get("KVM_WEB_URL") or "http://127.0.0.1:8000").rstrip("/")
    record = {"source": source, "action": action, "result": result, "user": _printable(user or source, 64),
              "target": _printable(target, 256), "meta": meta}
    body = json.dumps(record, default=str).encode()
    if len(json.dumps(meta, default=str)) > META_MAX:
        record["meta"] = {"truncated": True}
        body = json.dumps(record, default=str).encode()
    request = urllib.request.Request(base + "/api/audit/internal", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-KVM-Internal-Token": token})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read(4096)
        return "ok"
    except urllib.error.HTTPError as error:
        return f"refused ({error.code})"
    except (OSError, ValueError) as error:
        return f"unavailable ({_short(error, 80)})"


def record_for(entry):
    """kvm-mcp's audit entry ({"tool", "actor", "arguments", "ok", "result"|"error"}) as the
    arguments of send()."""
    tool = re.sub(r"[^a-z0-9_.-]", "_", str(entry.get("tool") or "unknown").lower())[:64]
    if not tool[:1].isalpha():
        tool = "tool_" + tool[:59]
    arguments = entry.get("arguments") if isinstance(entry.get("arguments"), dict) else {}
    target = arguments.get("server") or "hub"
    meta = {key: entry[key] for key in ("arguments", "result", "error") if key in entry}
    return ("kvm-mcp", tool, "ok" if entry.get("ok") else "error", target, meta, entry.get("actor") or "kvm-mcp")


def forward(entry, sender=send):
    """Send a copy of one kvm-mcp audit entry in the background, so a slow or absent kvm-web never
    holds up a BMC action. Returns the thread, or None when the entry is not sent."""
    if entry.get("tool") in SENT_ELSEWHERE:
        return None
    thread = threading.Thread(target=sender, args=record_for(entry), daemon=True, name="console-audit")
    thread.start()
    return thread
