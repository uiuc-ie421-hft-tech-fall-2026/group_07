"""Pure repair preview and a separate durable supervisor with an injected executor."""

from contextlib import closing, contextmanager
import sqlite3
import time
import functools
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys


SCHEMA = "kvm.repair-image-preview.v1"
FIXED_STEP_KINDS = ("mount", "arm", "power", "observe")
BOOT_METHOD = "virtual-media-cdrom"
REQUIRED_CAPABILITIES = ("virtual_media", "boot_device", "power")


@functools.lru_cache(maxsize=1)
def _mcp_server_module():
    path = Path(__file__).resolve().parents[1] / "kvm-mcp" / "server.py"
    spec = importlib.util.spec_from_file_location("kvm_mcp_server_for_repair_plan", path)
    module = importlib.util.module_from_spec(spec)
    added = str(path.parent)
    sys.path.insert(0, added)
    try:
        spec.loader.exec_module(module)
    finally:
        try:
            sys.path.remove(added)
        except ValueError:
            pass
    return module


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value.lower())


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _bool(value):
    return isinstance(value, bool)


def _normal_boot(boot):
    if not isinstance(boot, dict):
        return None, ["invalid_boot"]
    reasons = []
    method = boot.get("method")
    if method != BOOT_METHOD:
        reasons.append("unavailable_boot_method")
    efi = boot.get("efi", False)
    persistent = boot.get("persistent", False)
    if not _bool(efi) or not _bool(persistent):
        reasons.append("invalid_boot_flags")
    if persistent:
        reasons.append("persistent_boot_not_allowed")
    expect = boot.get("expect_label", "rescue_login")
    timeout = boot.get("timeout_seconds", 600)
    if not _text(expect) or not _number(timeout) or timeout <= 0:
        reasons.append("invalid_recovery_observation")
    return {
        "method": method,
        "device": "cdrom",
        "efi": efi,
        "persistent": persistent,
        "expect_label": expect,
        "timeout_seconds": timeout,
    }, reasons


def _step_kinds(step_kinds):
    if step_kinds is None:
        return list(FIXED_STEP_KINDS), []
    if not isinstance(step_kinds, list) or any(not isinstance(kind, str) for kind in step_kinds):
        return list(FIXED_STEP_KINDS), ["invalid_steps"]
    if step_kinds != list(FIXED_STEP_KINDS):
        unknown = [kind for kind in step_kinds if kind not in FIXED_STEP_KINDS]
        if unknown:
            return list(FIXED_STEP_KINDS), ["unknown_step"]
        return list(FIXED_STEP_KINDS), ["reordered_or_missing_step"]
    return step_kinds, []


def _tool_steps(server, image_url, boot):
    return [
        {"tool": "mount_virtual_media", "args": {"server": server, "image": image_url}},
        {"tool": "set_boot_device", "args": {"server": server, "device": boot["device"],
                                             "efi": boot["efi"], "persistent": boot["persistent"]}},
        {"tool": "power", "args": {"server": server, "action": "reset"}},
        {"wait": {"expect_label": boot["expect_label"], "timeout_s": boot["timeout_seconds"]}},
    ]


def _phases(server, image, boot):
    mount, arm, power, wait = _tool_steps(server, image["url"], boot)
    return [
        {"id": "mount-image", "kind": "mount", "tool": mount["tool"], "args": mount["args"],
         "mutates": True, "approval_boundary": "before-dispatch",
         "success_observation": "the BMC reports the exact reviewed image inserted"},
        {"id": "arm-boot", "kind": "arm", "tool": arm["tool"], "args": arm["args"],
         "mutates": True, "approval_boundary": "before-dispatch",
         "success_observation": "the next boot is aimed at the virtual CD without persistence"},
        {"id": "power-into-image", "kind": "power", "tool": power["tool"], "args": power["args"],
         "mutates": True, "approval_boundary": "separate-manual-power-approval",
         "success_observation": "exactly one accepted power action is recorded"},
        {"id": "observe-recovery", "kind": "observe", "wait": wait["wait"],
         "mutates": False, "approval_boundary": "none",
         "success_observation": f"{boot['expect_label']} is observed within {boot['timeout_seconds']} seconds"},
    ]


def _allowed_image_reason(image, allowed_images):
    if not isinstance(allowed_images, dict):
        return "invalid_image_allowlist"
    allowed = allowed_images.get(image["name"])
    if isinstance(allowed, dict):
        allowed = allowed.get("sha256")
    if not _sha256(allowed):
        return "image_not_allowlisted"
    if allowed.lower() != image["sha256"].lower():
        return "image_drift"
    return None


def build_repair_preview(request):
    """Return one bounded preview or a machine-readable blocked preview.

    The function never dispatches a device call.  Ordinary authorization, freshness and evidence
    failures are data in `review_reasons`; structurally invalid input still produces a blocked
    preview whenever enough identity exists to describe it.
    """
    if not isinstance(request, dict):
        raise ValueError("request must be an object")
    server = request.get("server")
    target_revision = request.get("target_revision")
    image = request.get("image") if isinstance(request.get("image"), dict) else {}
    reasons = []
    if not _text(server):
        reasons.append("invalid_server")
    if not _text(target_revision):
        reasons.append("invalid_target_revision")
    if not _text(image.get("name")) or not _text(image.get("url")) or not _sha256(image.get("sha256", "")):
        reasons.append("invalid_image")

    boot, boot_reasons = _normal_boot(request.get("boot"))
    reasons.extend(boot_reasons)
    kinds, step_reasons = _step_kinds(request.get("steps"))
    reasons.extend(step_reasons)

    safe_server = server if _text(server) else "invalid"
    safe_image = {
        "name": image.get("name") if _text(image.get("name")) else "invalid",
        "url": image.get("url") if _text(image.get("url")) else "invalid",
        "sha256": image.get("sha256").lower() if _sha256(image.get("sha256", "")) else "0" * 64,
    }
    safe_boot = boot or {"method": None, "device": "cdrom", "efi": False, "persistent": False,
                         "expect_label": "rescue_login", "timeout_seconds": 600}
    phases = _phases(safe_server, safe_image, safe_boot)
    identity = {"server": safe_server, "target_revision": target_revision, "image": safe_image,
                "boot": safe_boot, "steps": kinds}
    plan_id = hashlib.sha256(_canonical(identity).encode()).hexdigest()[:24]

    allowlist_reason = _allowed_image_reason(safe_image, request.get("allowed_images"))
    if allowlist_reason:
        reasons.append(allowlist_reason)

    approval = request.get("approval") if isinstance(request.get("approval"), dict) else {}
    approval_id = approval.get("id")
    if not _text(approval_id):
        reasons.append("missing_approval")
    else:
        if approval.get("server") != server:
            reasons.append("unrelated_target")
        if approval.get("target_revision") != target_revision:
            reasons.append("target_changed")
        approval_digest = approval.get("image_sha256")
        if not isinstance(approval_digest, str) or approval_digest.lower() != safe_image["sha256"].lower():
            reasons.append("image_drift")
        if approval.get("boot_method") != BOOT_METHOD:
            reasons.append("boot_method_mismatch")
    now = request.get("now")
    expires_at = approval.get("expires_at")
    if not _number(now) or not _number(expires_at):
        reasons.append("invalid_approval_time")
    elif expires_at <= now:
        reasons.append("approval_expired")

    capabilities = request.get("capabilities") if isinstance(request.get("capabilities"), dict) else {}
    for capability in REQUIRED_CAPABILITIES:
        if capabilities.get(capability) is not True:
            reasons.append("missing_capability_" + capability)

    deduped = list(dict.fromkeys(reasons))
    impact = _mcp_server_module().plan_impact(_tool_steps(safe_server, safe_image["url"], safe_boot))
    return {
        "schema": SCHEMA,
        "state": "ready" if not deduped else "blocked",
        "review_reasons": deduped,
        "plan_id": plan_id,
        "server": safe_server,
        "target_revision": target_revision,
        "image": safe_image,
        "boot": safe_boot,
        "steps": kinds,
        "phases": phases,
        "impact": {"name": request.get("impact_name", "repair-image-boot"), **impact},
        "approval": {
            "id": approval_id if _text(approval_id) else None,
            "required": True,
            "separate_from_preview": True,
            "expires_at": expires_at,
        },
        "approval_boundary": {
            "manual_checkpoint": "an operator must approve this exact plan_id before any executor starts",
            "power_checkpoint": "power-into-image requires a separate manual power approval",
        },
        "recovery": {
            "observable_criteria": [phase["success_observation"] for phase in phases],
            "uncertain_power": "do not retry automatically; preserve inserted media until independent evidence shows whether reset reached the BMC",
            "failure_owner": "operator",
        },
        "device_calls": 0,
    }


class RepairRun:
    """One immutable approval, one attempt. Only observations can resume after dispatch.

    The caller supplies trusted decisions and fresh target/image evidence, never a
    request body from a browser. The journal stores no URLs, credentials or frames.
    """

    def __init__(self, directory, approval_id, clock=time.time):
        if not _text(approval_id):
            raise ValueError("missing approval id")
        self.id = approval_id
        self.clock = clock
        self.path = Path(directory) / "repair-runs.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path)) as db:
            self.path.chmod(0o600)
            db.execute("CREATE TABLE IF NOT EXISTS runs "
                       "(id TEXT PRIMARY KEY, power_id TEXT UNIQUE, record TEXT NOT NULL)")

    @contextmanager
    def _edit(self):
        # Never hold this transaction over a device call or while awaiting evidence.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT record FROM runs WHERE id=?", (self.id,)).fetchone()
            record = json.loads(row[0]) if row else {}
            yield record
            if not record:
                raise ValueError("unknown repair approval")
            if record.get("state") in ("dispatched", "observing") and self.clock() >= record["deadline"]:
                record.update(state="unknown", reason="timeout")
            db.execute("INSERT INTO runs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "power_id=excluded.power_id, record=excluded.record",
                       (self.id, record.get("power_id"), _canonical(record)))

    def prepare(self, request, before_boot_id):
        plan = build_repair_preview(dict(request, now=self.clock()))
        if plan["state"] != "ready" or plan["approval"]["id"] != self.id or not _text(before_boot_id):
            raise ValueError("a ready, bound preview and previous boot identity are required")
        with self._edit() as record:
            if record:
                raise ValueError("approval already recorded")
            record.update(plan_id=plan["plan_id"], server=plan["server"], revision=plan["target_revision"],
                          expires=plan["approval"]["expires_at"], before=before_boot_id,
                          label=plan["boot"]["expect_label"], state="pending", phase="review", evidence=[])
        return record

    def status(self):
        with self._edit() as record:
            return record

    def takeover(self, actor):
        if not _text(actor):
            raise ValueError("missing operator")
        with self._edit() as record:
            if record.get("state") in ("pending", "dispatched", "observing"):
                record.update(state="taken_over", stopped_by=actor)
        return record

    def dispatch(self, request, actor, role, approval, power, executor):
        plan = build_repair_preview(dict(request, now=self.clock()))
        with self._edit() as record:
            if record.get("state") != "pending":
                raise ValueError("only a pending plan can start")

            def approved(decision, kind):
                return (isinstance(decision, dict) and decision.get("approved") is True
                        and decision.get("actor") == actor and decision.get("kind") == kind
                        and decision.get("plan_id") == record["plan_id"]
                        and decision.get("approval_id") == self.id)

            if (not _text(actor) or role not in ("operator", "admin") or plan["state"] != "ready"
                    or plan["plan_id"] != record["plan_id"] or plan["approval"]["id"] != self.id
                    or plan["approval"]["expires_at"] != record["expires"]
                    or not approved(approval, "repair") or not approved(power, "reset")
                    or not _text(power.get("id")) or power["id"] == self.id
                    or not _number(power.get("expires_at"))
                    or self.clock() >= min(record["expires"], power["expires_at"])):
                record.update(state="denied", reason="approval_or_plan_mismatch")
                return record
            record.update(state="dispatched", phase="preflight", actor=actor, power_id=power["id"],
                          deadline=min(record["expires"], power["expires_at"]))

        def checkpoint(tool, args):
            with self._edit() as current:
                index = len(current["evidence"])
                now = self.clock()
                if current["state"] != "dispatched" or now >= current["deadline"]:
                    raise ValueError("repair stopped")
                if tool == "rollback":
                    # MED01 can clear the override after uncertain power, never eject.
                    if args.get("server") != current["server"] or not (
                        (args.get("action") == "clear_override" and index in (2, 3)) or
                        (args.get("action") == "eject" and index in (1, 2))
                    ):
                        raise ValueError("unsafe rollback")
                    current.setdefault("rollback_steps", []).append(args["action"])
                    return
                if index >= 3:
                    raise ValueError("unexpected extra step")
                step = plan["phases"][index]
                if tool != step["tool"] or args != step["args"]:
                    raise ValueError("unexpected repair action")
                current["phase"] = step["id"]
                current["evidence"].append({"phase": step["id"], "sent_at": now})
                if tool == "power":
                    current["deadline"] = now + plan["boot"]["timeout_seconds"]

        try:
            executor(plan, actor, checkpoint)
        except Exception as error:
            with self._edit() as current:
                if current["state"] == "dispatched":
                    rollback = getattr(error, "rollback", None) or {}
                    current.update(state="unknown", reason="dispatch_incomplete",
                                   rollback=rollback.get("media_decision"))
            return current
        with self._edit() as current:
            if current["state"] == "dispatched":
                if current["phase"] == "power-into-image":
                    current.update(state="observing", phase="observe-recovery")
                else:
                    current.update(state="unknown", reason="missing_dispatch_evidence")
        return current

    def observe(self, evidence):
        """Only an independent, fresh observation from the approved endpoint closes a run."""
        with self._edit() as record:
            if record.get("state") not in ("dispatched", "observing"):
                return record
            now = self.clock()
            if now >= record["deadline"]:
                record.update(state="unknown", reason="timeout")
            elif record["phase"] not in ("power-into-image", "observe-recovery"):
                record.update(state="unknown", reason="incomplete_sequence")
            elif (not isinstance(evidence, dict) or evidence.get("source") != "console"
                  or evidence.get("server") != record["server"]
                  or evidence.get("target_revision") != record["revision"]
                  or not _number(evidence.get("observed_at"))
                  or not record["evidence"][-1]["sent_at"] < evidence["observed_at"] <= now
                  or evidence.get("label") != record["label"] or not _text(evidence.get("boot_id"))
                  or evidence["boot_id"] == record["before"]):
                record.update(state="unknown", reason="unverified_observation")
            else:
                record.update(state="verified", phase="observe-recovery")
                record["evidence"].append({key: evidence[key] for key in
                                           ("source", "observed_at", "boot_id", "label")})
        return record
