#!/usr/bin/env python3
"""kvm-hub: the hub's front door for agents and other PCs.

Runs behind Caddy on 127.0.0.1:8003 and serves:

/mcp            MCP over HTTP (streamable HTTP, JSON responses) for agents on other
                machines, authenticated with hub-issued bearer tokens.
/ca.crt         the hub's HTTPS root certificate, so a new PC can trust the hub.
/hub/api/...    the console's Hub page: connection details and setup commands,
                tokens, network status, and the hosted agent (settings, chat,
                approvals, alerts); the fleet view (every server's latest
                health and the agent's summary, fleet.py); screen readings
                (screen_read.py); screen snapshots for the dashboard
                (snapshots.py); the rack layout (racks.py); and the hub-wide
                console settings (console_settings.py). Uses the console's own
                sign-in.
/hub/bmc-video-settings
                the console settings kvm-bmc-video needs, for it on loopback
                (Caddy does not proxy this path).

    hub.py serve [--listen 127.0.0.1:8003]
    hub.py token add NAME [--access read|control|full] [--host HOST]
    hub.py token list | token rm NAME
    hub.py connect [--host HOST]           print how to connect a PC
    hub.py recovery-runs [--state FILE]    the hung-host playbook's runs for evaluation/score.py
    hub.py routine-sweep [--trigger WHO]   the daily read-only health sweep (kvm-routine.timer)
    hub.py routine-runs [--state FILE]     the routine event-log clears as runs for evaluation/score.py
"""

import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent
MCP_DIR = HERE.parent / "kvm-mcp"
for path in (str(HERE), str(MCP_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import agent as hosted  # noqa: E402
from delegation_store import GrantStore
from fleet import Fleet  # noqa: E402
import hub_network  # noqa: E402
import server as mcp  # noqa: E402
import supermicro  # noqa: E402
from ipmi import IpmiError, BOOT_DEVICES  # noqa: E402
import targets as target_config  # noqa: E402
from agent_keys import KeyStoreError  # noqa: E402
from agent_memory import NoteError  # noqa: E402
from bios_optimize import BiosOptimizer  # noqa: E402
from thermal_tuning import ThermalTuner  # noqa: E402
from experiment_orchestrator import ExperimentOrchestrator  # noqa: E402
from playbook import Playbook, PlaybookError  # noqa: E402
from diagnostic_run import DiagnosticRun  # noqa: E402
from recovery import HungHostRecovery, evaluation_from_file  # noqa: E402
import routine  # noqa: E402
import racks as rack_layout  # noqa: E402
from console_settings import ConsoleSettings  # noqa: E402
import fan_labels as fan_label_store  # noqa: E402
from screen_read import ScreenReader  # noqa: E402
from snapshots import Snapshots  # noqa: E402
import hardware_profile  # noqa: E402
from inventory_merge import merge as merge_inventory, candidates as inventory_candidates  # noqa: E402
from tokens import ACCESS_LEVELS, TokenError, TokenStore  # noqa: E402

DEFAULT_LISTEN = "127.0.0.1:8003"
CADDY_CA = "/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
# A *.ts.net name is served with Tailscale's Let's Encrypt certificate, not Caddy's, and its
# ECDSA chain ends at ISRG Root X2. The disk client trusts exactly the root it is given.
PUBLIC_CA = "/etc/ssl/certs/ISRG_Root_X2.pem"
HUB_ENV = "/etc/kvm/hub.env"
MAX_BODY = 1 << 20
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}


# --- connection details ---------------------------------------------------------------

def hub_host():
    """The primary name from install time (KVM_HOST in /etc/kvm/hub.env)."""
    host = os.environ.get("KVM_HOST")
    if not host:
        try:
            host = hub_network.parse_conf(Path(os.environ.get("KVM_HUB_ENV", HUB_ENV)).read_text()).get("KVM_HOST")
        except OSError:
            host = None
    return host or "kvm.lab"


def ca_info(path):
    try:
        pem = Path(path).read_text()
    except OSError:
        return {"available": False}
    body = "".join(line for line in pem.splitlines() if line and not line.startswith("-----"))
    try:
        der = base64.b64decode(body)
    except ValueError:
        return {"available": False}
    digest = hashlib.sha256(der).hexdigest().upper()
    return {"available": True, "path": "/ca.crt",
            "sha256": ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))}


def snippets(host, token="<TOKEN>", name="hub"):
    """Copy-paste setup for a PC: trust the hub's certificate and add it as an MCP server."""
    url = f"https://{host}/mcp"
    auth = f"Authorization: Bearer {token}"
    add = f'claude mcp add --transport http --scope user {name} {url} --header "{auth}"'
    return {
        "mcp_url": url,
        "console_url": f"https://{host}/",
        "windows": "\n".join([
            f'curl.exe -fsSk -o "$HOME\\hub-ca.crt" https://{host}/ca.crt',
            'Import-Certificate -FilePath "$HOME\\hub-ca.crt" -CertStoreLocation Cert:\\CurrentUser\\Root',
            '[Environment]::SetEnvironmentVariable("NODE_EXTRA_CA_CERTS", "$HOME\\hub-ca.crt", "User")',
            '$env:NODE_EXTRA_CA_CERTS = "$HOME\\hub-ca.crt"',
            add]),
        "macos": "\n".join([
            f"curl -fsSko ~/hub-ca.crt https://{host}/ca.crt",
            "security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db ~/hub-ca.crt",
            "echo 'export NODE_EXTRA_CA_CERTS=\"$HOME/hub-ca.crt\"' >> ~/.zshrc",
            'export NODE_EXTRA_CA_CERTS="$HOME/hub-ca.crt"',
            add]),
        "linux": "\n".join([
            f"curl -fsSko ~/hub-ca.crt https://{host}/ca.crt",
            "sudo cp ~/hub-ca.crt /usr/local/share/ca-certificates/kvm-hub.crt && sudo update-ca-certificates",
            "echo 'export NODE_EXTRA_CA_CERTS=\"$HOME/hub-ca.crt\"' >> ~/.bashrc",
            'export NODE_EXTRA_CA_CERTS="$HOME/hub-ca.crt"',
            add]),
        "mcp_json": json.dumps({"mcpServers": {name: {"type": "http", "url": url,
                                                      "headers": {"Authorization": f"Bearer {token}"}}}}, indent=2),
        "curl_test": (f"curl -s {url} -H \"{auth}\" -H 'Content-Type: application/json' "
                      "-H 'Accept: application/json, text/event-stream' "
                      "-d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}'"),
    }


# --- the service ---------------------------------------------------------------------------

class ConsoleUnavailable(Exception):
    """kvm-web could not say whose session a cookie is."""


UPLINK_STATUS = "/run/kvm-uplink/status.json"


def uplink_status():
    """kvm-uplink's last round (scripts/uplink_failover.py), in the shape plans/API-CATALOG.md gives
    /api/uplink: which uplink carries the WireGuard endpoint, its round trip, and whether the tunnel
    has a fresh handshake. Not set up: configured false."""
    path = Path(os.environ.get("KVM_UPLINK_STATUS") or UPLINK_STATUS)
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return {"configured": False, "active": None, "rtt_ms": None, "wg": None,
                "hint": "set ENABLE=1 in /etc/kvm/uplink.conf and start kvm-uplink.service (docs/UPLINK-FAILOVER.md)"}
    except (OSError, ValueError) as error:
        return {"configured": True, "active": None, "rtt_ms": None, "wg": None, "error": str(error)}
    names = {"primary": "eth", "backup": "wwan"}
    tunnel = state.get("wg") or None
    return {"configured": True, "active": names.get(state.get("active")), "iface": state.get("active_iface"),
            "rtt_ms": state.get("rtt_ms"), "reachable": state.get("reachable"),
            "wg": tunnel.get("up") if tunnel else None, "handshake_age_s": tunnel.get("handshake_age_s") if tunnel else None,
            "checked": state.get("checked"), "since": state.get("since"),
            "interfaces": state.get("interfaces", {}), "switches": state.get("switches", [])[:5]}


class BootIncomplete(Exception):
    """A boot sequence that stopped part-way; completed says what the BMC already accepted."""

    def __init__(self, error, step, completed, rollback=None, details=None):
        super().__init__(str(error))
        self.error = error
        self.step = step
        self.completed = completed
        self.rollback = rollback
        self.details = details or {}


def boot_power_action(server, state, require_off=False):
    """The power action that makes a host enter its next boot: never guessed from a transitional state.

    When `require_off` is True (e.g. Run memtest), only a confirmed `off` state is allowed; `on`
    and any unknown/transitional state raise a conflict error (HTTP 409) without resetting or
    powering the host off.
    """
    if state == "off":
        return "on"
    if require_off:
        if state == "on":
            raise mcp.ToolError(f"cannot run memtest on {server!r}: power down this server before running "
                                "memtest (power state is on)", "conflict")
        raise mcp.ToolError(f"cannot run memtest on {server!r}: confirm this server is powered off before "
                            f"running memtest (power state is {state or 'unknown'})", "conflict")
    if state == "on":
        return "reset"
    raise mcp.ToolError(f"cannot boot {server!r} safely: its power state is {state or 'unknown'}; "
                        "wait for it to settle and try again", "unavailable")


def virtual_cd_inserted(status):
    devices = (status or {}).get("devices") or []
    cds = [device for device in devices
           if any(str(kind).upper() in ("CD", "DVD") for kind in device.get("media_types") or [])]
    if cds:
        return any(bool(device.get("inserted")) for device in cds)
    return bool(devices and devices[0].get("inserted"))


def virtual_cd_snapshot(status):
    """The exact virtual-CD attachment a boot must preserve, or an explicit unavailable result.

    The drivers normalize three differently-shaped statuses (X9 ATEN, standard Redfish and the
    X10 OEM VM1 tree) into `devices`, sometimes plus `share`.  A boolean inserted/not-inserted
    answer is not enough to roll back safely: an empty/malformed status is evidence of nothing,
    and an inserted disc whose image cannot be named must never be treated as expendable.  The
    result is deliberately small and JSON-serializable:

    - available: whether the status is complete enough to base rollback on;
    - inserted: True/False for a usable status, None when unavailable;
    - device: the exact CD/DVD device identifier involved (the empty device when none is inserted);
    - image: the exact image URL when the BMC reports one, else None;
    - image_known: whether the attachment's image identity is known.  For a verifiably empty
      drive this is True (the exact state is "no image"); for an inserted disc it is true only
      when `image` names that disc.

    `virtual_cd_inserted` remains for older callers, but orchestrated boot uses this strict form.
    """
    method = status.get("method") if isinstance(status, dict) and isinstance(status.get("method"), str) else None

    def unavailable(reason):
        return {"available": False, "inserted": None, "device": None, "image": None,
                "image_known": False, "method": method, "reason": reason}

    if not isinstance(status, dict):
        return unavailable("the virtual media status is not an object")
    devices = status.get("devices")
    if not isinstance(devices, list) or not devices:
        return unavailable("the virtual media status lists no devices")
    cds = []
    for device in devices:
        if not isinstance(device, dict):
            return unavailable("a virtual media device entry is not an object")
        kinds = device.get("media_types")
        if not isinstance(kinds, list) or any(not isinstance(kind, str) or not kind for kind in kinds):
            return unavailable("a virtual media device has no usable media type list")
        if not any(kind.upper() in ("CD", "DVD") for kind in kinds):
            continue
        identifier = device.get("id")
        if not isinstance(identifier, str) or not identifier:
            return unavailable("a virtual CD/DVD device has no usable identifier")
        if not isinstance(device.get("inserted"), bool):
            return unavailable(f"virtual CD/DVD device {identifier!r} has no boolean inserted state")
        cds.append(device)
    if not cds:
        return unavailable("the virtual media status lists no CD/DVD device")
    inserted = [device for device in cds if device["inserted"]]
    if len(inserted) > 1:
        return unavailable("more than one virtual CD/DVD device reports inserted media")
    share = status.get("share") if isinstance(status.get("share"), dict) else {}
    if inserted:
        device = inserted[0]
        image = next((value for value in (device.get("image"), share.get("image"))
                      if isinstance(value, str) and value), None)
        return {"available": True, "inserted": True, "device": device["id"], "image": image,
                "image_known": image is not None, "method": method}
    return {"available": True, "inserted": False, "device": cds[0]["id"], "image": None,
            "image_known": True, "method": method}


def boot_lock(hub, server):
    """The per-server lock for one orchestrated boot at a time (not the driver cache lock)."""
    with hub.lock:
        return hub.vmedia_boot_locks.setdefault(server, threading.Lock())


def fan_lock(hub, server):
    """The per-server lock serializing gateway fan writes (not the driver cache lock)."""
    with hub.lock:
        if not hasattr(hub, "fan_write_locks"):
            hub.fan_write_locks = {}
        return hub.fan_write_locks.setdefault(server, threading.Lock())


SIDECAR_URL = "http://127.0.0.1:8002"


def fan_sidecar_state(url=None, timeout=2.0):
    """Probe the fan-control sidecar's ownership evidence.

    None means unreachable — and unreachable means ownership is unknown, never that the
    controller is absent. Only a reached sidecar's own state can say what it owns.
    """
    base = (url or os.environ.get("KVM_BMC_SIDECAR_URL") or SIDECAR_URL).rstrip("/")
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/fans"), timeout=timeout) as response:
            state = json.loads(response.read(1 << 20))
    except Exception:
        return None
    return state if isinstance(state, dict) else None


def _resolve_host(host):
    """Best-effort numeric address for a configured host, None when unresolvable."""
    if not host:
        return None
    try:
        return socket.gethostbyname(host)
    except (OSError, UnicodeError):
        return None


def fan_ownership(target, state, resolver=_resolve_host):
    """Reduce sidecar evidence to one fleet target's fan-ownership picture.

    `controlled` is three-valued: True — the controller is engaged on this target, so a manual
    duty write would compete with it; False — the evidence says no controller owns this target;
    None — ownership is ambiguous (no probe answer), and ambiguity must block writes. When the
    sidecar watches a different machine its engagement is evidence about that machine, never
    about this one, so a mismatch is not control of this target.

    The comparison is by numeric address, not literal string: fleet targets may be configured
    by DNS name while the sidecar requires a literal IPv4, and the same machine must never
    look like two different ones. A host that cannot be resolved makes the match unprovable —
    and an unprovable match is ambiguous, never a clean bill.
    """
    if not isinstance(state, dict):
        return {"probe": "unreachable", "controlled": None}
    sidecar = state.get("sidecar") if isinstance(state.get("sidecar"), dict) else {}
    host = sidecar.get("host")
    target_host = (target or {}).get("host")
    if host and target_host and host == target_host:
        controls = True
    elif host and target_host:
        sidecar_ip = resolver(host)
        target_ip = resolver(target_host)
        if sidecar_ip and target_ip:
            controls = sidecar_ip == target_ip
        else:
            # Unresolvable on either side: the match cannot be proven either way.
            return {"probe": "reached", "sidecar_host": host, "controlled": None,
                    "match": "unresolvable"}
    else:
        controls = False
    return {
        "probe": "reached",
        "sidecar_host": host,
        "controls_this_target": controls,
        "engaged": state.get("engaged") is True,
        "controlled": (state.get("engaged") is True) if controls else False,
        "ownership_blocked": state.get("ownership_blocked") is True,
        "controller_mode": state.get("mode"),
        "observed_mode": state.get("observed_mode"),
        "sample_fresh": state.get("sample_fresh") is True,
        "telemetry_stale": sidecar.get("stale"),
    }


def fan_write_eligibility(result, ownership):
    """The gateway's single source of truth for whether fan writes may be proposed.

    Every reason is stated, never just a boolean: the panel shows why a control is dead.
    Thermal evidence means the target's own fan sensors answered in the fresh status read;
    without it a duty change is flying blind. Ownership ambiguity blocks everything.
    """
    reasons = []
    if ownership.get("controlled") is None:
        reasons.append("the fan controller's ownership is unknown (its sidecar did not answer)")
    elif ownership.get("controlled"):
        reasons.append("the automatic fan controller owns this target; a manual write would compete with it")
    if ownership.get("ownership_blocked"):
        reasons.append("the fan controller's ownership evidence is damaged")
    # The mode must be a verified readback, not a cached or never-read placeholder: some BMCs
    # (iDRAC 7/8) cannot report their mode at all, and their drivers say so with a note.
    mode = result.get("mode") if isinstance(result, dict) else None
    if mode is None or (isinstance(mode, str) and mode.startswith("unknown")):
        reasons.append("the current fan mode could not be read")
    elif isinstance(result, dict) and result.get("note"):
        reasons.append("this BMC cannot report its fan mode; what is shown is not a verified readback")
    # get_fan_status puts the sensor list itself under "fans"; a dict there is the error carrier.
    # An empty list, or one where every sensor is unreadable, is no thermal evidence at all.
    fans = result.get("fans") if isinstance(result, dict) else None
    if not isinstance(fans, list) or not any(isinstance(sensor, dict) and isinstance(sensor.get("value"), (int, float))
                                             for sensor in fans):
        reasons.append("no fresh fan telemetry from this target")
    zones = result.get("zones") if isinstance(result, dict) else None
    duty_reasons = list(reasons)
    if not isinstance(zones, list) or not zones:
        duty_reasons.append("no zone duty readback is available")
    return {
        "mode": {"eligible": not reasons, "reasons": reasons},
        "duty": {"eligible": not duty_reasons, "reasons": duty_reasons},
    }


def rollback_boot(hub, server, caller, media_before, clear_override=True, eject_media=True, checkpoint=None):
    """Undo what a failed boot sequence changed, using the exact pre-boot media evidence.

    A CD override may be cleared whenever this sequence may have armed it.  Media is different:
    an image that was already attached is never ejected, whether it is the requested image or a
    different one.  Only a verifiably empty original drive justifies an eject, because the media
    being removed can then be the image this sequence inserted.  After an uncertain power dispatch
    the caller passes eject_media=False: the host may already be booting that image.
    """
    if isinstance(media_before, bool):  # compatibility with the original boolean helper
        media_before = {"available": True, "inserted": media_before, "device": None, "image": None,
                        "image_known": not media_before}
    media_before = dict(media_before or {"available": False, "inserted": None, "image_known": False})
    media_was_inserted = media_before.get("inserted") is True
    media_available = media_before.get("available") is True
    actions = {}
    if clear_override:
        if checkpoint:
            checkpoint("rollback", {"server": server, "action": "clear_override"})
        try:
            result, _ = hub.call("set_boot_device", {"server": server, "device": "none"}, caller=caller)
            actions["boot_override"] = {"ok": True, "result": result}
        except Exception as error:
            actions["boot_override"] = {"ok": False, "error": str(error) or type(error).__name__}
    if eject_media and media_available and not media_was_inserted:
        if checkpoint:
            checkpoint("rollback", {"server": server, "action": "eject"})
        try:
            result, _ = hub.call("unmount_virtual_media", {"server": server}, caller=caller)
            actions["media"] = {"ok": True, "result": result}
        except Exception as error:
            actions["media"] = {"ok": False, "error": str(error) or type(error).__name__}

    media_action = actions.get("media") or {}
    if not eject_media:
        media_decision, media_left = "left_inserted_after_uncertain_power", True
    elif media_was_inserted:
        media_decision, media_left = "left_preexisting_image", True
    elif not media_available:
        media_decision, media_left = "not_ejected_unknown_original", None
    elif media_action.get("ok") is True:
        media_decision, media_left = "ejected_image_inserted_by_boot", False
    elif media_action:
        media_decision, media_left = "eject_failed", None
    else:
        media_decision, media_left = "no_media_change", False
    return {"ok": all(action["ok"] for action in actions.values()), "actions": actions,
            "media_was_inserted": media_was_inserted, "media_before": media_before,
            "media_decision": media_decision, "media_left_inserted": media_left}


def uncertain_power_details(action, image):
    """Machine-readable state after a power command whose acknowledgement was lost.

    The power write is deliberately not repeated and the image deliberately not ejected: either
    automatic action can turn an accepted-but-unacknowledged reset into a second destructive
    action or cut away the disk of the boot that reset started.
    """
    return {
        "outcome": "uncertain",
        "power_result": "uncertain",
        "action": action,
        "power_command_reached_bmc": "uncertain",
        "second_reset_sent": False,
        "second_power_command_sent": False,
        "media_left_inserted": True,
        "media_speculatively_ejected": False,
        "media": {"image": image, "left_inserted": True, "speculatively_ejected": False},
        "reconciliation_steps": [
            "Treat the power command as possibly delivered; do not retry it automatically.",
            "Read the current BMC power state and inspect the host console or video independently.",
            "If the host is resetting or booting the image, leave the virtual CD inserted until the boot no longer needs it.",
            "If independent evidence proves the command never reached the BMC, restore or eject the media deliberately before any new boot attempt.",
            "Check the audit record for exactly one power dispatch before authorizing another power action."
        ],
    }


def boot_virtual_media_locked(hub, server, image, efi, persistent, actor, require_power_off=False, checkpoint=None):
    """Mount an image, aim the next boot at its virtual CD, then power the host into it.

    Power is read once before changing anything (a transitional state stops before any write)
    and again immediately before the action: a host can change power while a slow virtual-media
    mount is still running.  When `require_power_off` is True, both checks require a fresh `off`
    state (refusing `on` or `unknown` with a conflict before any power command is sent).  The
    media snapshot is exact, not a boolean: rollback may eject only media this sequence inserted
    into a verifiably empty drive and must preserve any preexisting attachment.
    """
    if require_power_off:
        persistent = False
    target = hub.target(server)
    if not target_config.allows(target, "control"):
        raise mcp.ToolError(f"booting {server!r} from virtual media needs access=control but the server is "
                            f"configured with access={target['access']} (edit the hub's bmc-targets.ini)", "denied")
    parsed = hub.allowed_image(server, image)
    driver = hub.driver(server)
    capabilities = driver.capabilities()
    notes = getattr(driver, "capability_notes", lambda: {})()
    missing = [capability for capability in ("virtual_media", "boot_device", "power")
               if not capabilities.get(capability)]
    if missing:
        why = "; ".join(notes.get(capability) or f"{capability} is not supported by the {driver.family} driver"
                        for capability in missing)
        raise mcp.ToolError(f"booting {server!r} from virtual media is unsupported: {why}", "unsupported")
    caller = {"name": actor, "access": "control"}
    completed = {}
    # Refuse a host already in transition (or powered on when require_power_off) before changing anything.
    try:
        initial_action = boot_power_action(server, driver.power_state(), require_off=require_power_off)
        if checkpoint and initial_action != "reset":
            raise ValueError("the approved repair requires a powered-on target")
    except Exception as error:
        raise BootIncomplete(error, "power_state", dict(completed)) from error
    try:
        media_before = virtual_cd_snapshot(driver.virtual_media_status())
    except Exception as error:
        raise BootIncomplete(error, "media_snapshot", dict(completed)) from error
    if not media_before["available"]:
        reason = media_before.get("reason") or "the virtual media status is unusable"
        error = mcp.ToolError(f"cannot boot {server!r} from virtual media safely: {reason}; the exact original "
                              "attachment is unknown, so rollback cannot be proven safe", "unavailable")
        raise BootIncomplete(error, "media_snapshot", dict(completed))
    if media_before["inserted"] and not media_before["image_known"]:
        error = mcp.ToolError(f"cannot boot {server!r} from virtual media safely: virtual CD/DVD device "
                              f"{media_before['device']!r} reports inserted media but does not identify the image; "
                              "refusing to risk a preexisting attachment", "unavailable")
        raise BootIncomplete(error, "media_snapshot", dict(completed))
    steps = (("mount", "mount_virtual_media", {"server": server, "image": parsed["url"]}),
             ("boot_device", "set_boot_device", {"server": server, "device": "cdrom",
                                                 "persistent": persistent, "efi": efi}))
    for key, tool, args in steps:
        # The optional repair supervisor journals dispatch before each write.
        # A stopped supervisor must not trigger another write via error cleanup.
        if checkpoint:
            checkpoint(tool, args)
        try:
            completed[key], _ = hub.call(tool, args, caller=caller)
            if key == "mount":
                if completed[key].get("inserted") is not True:
                    raise mcp.ToolError("the BMC accepted the mount but did not confirm insertion", "failed")
                attached = completed[key].get("image")
                if attached != parsed["url"]:
                    raise mcp.ToolError(f"the BMC confirmed {attached or 'an unknown image'} as inserted, not the "
                                        f"requested {parsed['url']}", "failed")
        except Exception as error:
            # A failed write can still have reached the BMC; undo only what this sequence may have changed.
            rollback = rollback_boot(hub, server, caller, media_before, clear_override=key == "boot_device", checkpoint=checkpoint)
            raise BootIncomplete(error, key, dict(completed), rollback=rollback) from error
    try:
        action = boot_power_action(server, driver.power_state(), require_off=require_power_off)
    except Exception as error:
        # No power command was sent, so removing the image cannot cut it away during a boot.
        rollback = rollback_boot(hub, server, caller, media_before, checkpoint=checkpoint)
        raise BootIncomplete(error, "power_state", dict(completed), rollback=rollback) from error
    if checkpoint:
        checkpoint("power", {"server": server, "action": action})
    try:
        completed["power"], _ = hub.call("power", {"server": server, "action": action}, caller=caller)
    except Exception as error:
        # A lost answer can mean the BMC accepted the reset. Clear the armed override, but leave the
        # image in place: if the reset is happening anyway, ejecting now would cut its boot disk away.
        rollback = rollback_boot(hub, server, caller, media_before, eject_media=False, checkpoint=checkpoint)
        details = uncertain_power_details(action, parsed["url"])
        raise BootIncomplete(error, "power_dispatch", dict(completed), rollback=rollback, details=details) from error
    return {"server": server, "image": parsed["url"], "power_before": completed["power"].get("power_before"),
            "media_before": media_before, **completed}


def boot_virtual_media(hub, server, image, efi, persistent, actor, require_power_off=False, checkpoint=None):
    # Refuse a second sequence rather than queue it: a queued one could reset the host again
    # while the first booted image is still starting.
    lock = boot_lock(hub, server)
    if not lock.acquire(blocking=False):
        raise mcp.ToolError(f"a virtual-media boot of {server!r} is already running; wait for it to finish",
                            "busy")
    try:
        return boot_virtual_media_locked(hub, server, image, efi, persistent, actor,
                                         require_power_off=require_power_off, checkpoint=checkpoint)
    finally:
        lock.release()


def repair_executor(hub):
    """Inject this adapter only after independent operator and power decisions."""
    from playbook import endpoint_revision

    def execute(plan, actor, checkpoint):
        server = plan["server"]

        def guard(tool, args):
            if endpoint_revision(hub.target(server)) != plan["target_revision"]:
                raise ValueError("target changed")
            checkpoint(tool, args)

        return boot_virtual_media(hub, server, plan["image"]["url"], plan["boot"]["efi"],
                                  False, actor, checkpoint=guard)

    return execute


class HubService:
    def __init__(self, hub, tokens, agents, auth_url=None, ca_path=None, network_conf=None, fleet=None):
        self.hub = hub
        self.tokens = tokens
        self.agents = agents
        self.fleet = fleet or Fleet(hub, agents)
        self.auth_url = (auth_url or os.environ.get("KVM_WEB_URL") or "http://127.0.0.1:8000").rstrip("/")
        self.ca_path = ca_path or os.environ.get("KVM_CADDY_CA") or CADDY_CA
        self.public_ca_path = os.environ.get("KVM_PUBLIC_CA") or PUBLIC_CA
        self.network_conf = network_conf
        self.playbook = Playbook(hub, self.auth_url, agents.state_dir, agents)
        self.diagnostic_run = DiagnosticRun(hub, self.auth_url, agents.state_dir)
        self.recovery = HungHostRecovery(hub, agents, agents.state_dir)
        self.bios = BiosOptimizer(hub, agents, agents.state_dir)
        self.routine = routine.RoutineActions(hub, agents, agents.state_dir)
        # read_screen (kvm-mcp) for the hosted agent, /mcp clients, the playbooks and the Servers page.
        self.screen = ScreenReader(hub, agents, agents.state_dir)
        hub.screen_reader = self.screen
        # The dashboard's screen pictures: the screen reader's frames, never its model (snapshots.py).
        self.snapshots = Snapshots(hub, self.screen)
        self.thermal = ThermalTuner(hub, agents, agents.state_dir)
        self.experiments = ExperimentOrchestrator(hub, agents, agents.state_dir)
        self.delegation = GrantStore(agents.state_dir)
        self.racks = rack_layout.RackStore(agents.state_dir)
        # Hub-wide console settings from the Settings menu (console_settings.py).
        self.console_settings = ConsoleSettings(agents.state_dir)
        # Operator-assigned custom labels shown alongside raw BMC fan identifiers (fan_labels.py).
        self.fan_labels = fan_label_store.FanLabelStore(agents.state_dir)
        # Hardware profiles and their questions (hardware_profile.py): the power supply count, the
        # Servers page's "info needed" marker, and the model's lookups after each fleet check.
        self.hardware = hardware_profile.HardwareProfiles(hub, agents, agents.state_dir)
        hub.hardware_profiles = self.hardware
        self.fleet.info_needed = self.hardware.info_needed
        self.fleet.after_check.append(self.hardware.after_check)
        self.session_cache = {}
        self.cache_lock = threading.Lock()
        self.serial_locks = {server: threading.Lock() for server in hub.targets}
        self.console_frame_lock = threading.Lock()
        self.console_frame_generations = {}
        self.console_frame_committed = {}

    def console_user(self, cookie, fresh=False):
        """Ask kvm-web who owns this session cookie; cached briefly unless `fresh`. None when kvm-web says
        the session is not valid; ConsoleUnavailable when kvm-web could not answer, which is
        not cached, so a kvm-web restart does not sign anyone out."""
        if not cookie:
            return None
        key = hashlib.sha256(cookie.encode()).hexdigest()
        now = time.monotonic()
        with self.cache_lock:
            hit = self.session_cache.get(key)
            if hit and hit[0] > now and not fresh:
                return hit[1]
        request = urllib.request.Request(self.auth_url + "/api/auth/me", headers={"Cookie": cookie})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                user = json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code != 401:
                raise ConsoleUnavailable(f"kvm-web answered {error.code}") from error
            user = None
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ConsoleUnavailable("kvm-web did not answer") from error
        if not isinstance(user, dict) or user.get("role") not in ROLE_RANK:
            user = None
        with self.cache_lock:
            self.session_cache[key] = (now + 15, user)
            if len(self.session_cache) > 256:
                self.session_cache.clear()
        return user

    def actor(self, cookie, name):
        """For the hosted agent: a function that returns this person's console role now, asked fresh from
        kvm-web (kvm-web ends a session when its user is removed or given another role). None once the
        session is gone or belongs to someone else."""
        def role():
            user = self.console_user(cookie, fresh=True)
            return user["role"] if user and user.get("user", "console") == name else None
        return role

    def agent_grants(self):
        """Standing grants outside agent.conf, for the Hub page's "In effect now"."""
        try:
            routine_grant = self.routine.config.load().get("ROUTINE_CLEAR_GRANT") == "1"
        except Exception:  # an unreadable routine.conf grants nothing
            routine_grant = False
        return ["Routine event-log clears an admin approves run with access=full (ROUTINE_CLEAR_GRANT), "
                "whatever the agent's own access is."] if routine_grant else []

    def console_frame_host(self):
        """The BMC the browser console (kvm-bmc-video) shows: the one Supermicro X9 target."""
        hosts = [t["host"] for t in self.hub.targets.values() if t.get("driver") == "supermicro-x9"]
        return hosts[0] if len(hosts) == 1 else None

    def store_console_frame(self, data, directory=None, server=None):
        """Keep the latest frame the browser console decoded, for console_screenshot and the
        dashboard's snapshots (by server name). The console names the server it shows
        (kvm-bmc-video serves several); without a name, the one X9. A name must be a target
        kvm-bmc-video can show (its aten_console rule)."""
        if server is not None:
            target = self.hub.targets.get(server) if isinstance(server, str) else None
            if (target is None or target.get("driver") not in ("supermicro-x9", "supermicro", "auto")
                    or target.get("web") == "off"):
                raise ValueError("unknown server for the browser console frame")
            host = target["host"]
        else:
            host = self.console_frame_host()
            server = next((name for name, target in self.hub.targets.items()
                           if target.get("driver") == "supermicro-x9"), None)
        if host is None:
            raise ValueError("no single Supermicro X9 target for the browser console")
        if not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")) or len(data) < 64:
            raise ValueError("expected a JPEG or PNG frame")
        path = supermicro.console_frame_path(host, directory)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The upload carries no capture timestamp, so the hub's arrival order is the ordering.
        # Allocate it before the slower file write; overlapping posts must not be reordered
        # by their sizes or thread scheduling.
        with self.console_frame_lock:
            generation = self.console_frame_generations.get(host, 0) + 1
            self.console_frame_generations[host] = generation
        # A temporary file beside its target is on the same filesystem, so os.replace is atomic.
        fd, tmpname = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        tmp = Path(tmpname)
        replaced = False
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            with self.console_frame_lock:
                # Never move an older arrival over a newer one already in place. Its temporary
                # file is removed below either way.
                if generation > self.console_frame_committed.get(host, 0):
                    os.replace(tmp, path)
                    replaced = True
                    self.console_frame_committed[host] = generation
                    # Keep dashboard publication in the same order as file replacement.
                    self.snapshots.note(server, data, None, "hub browser console", "browser console")
        finally:
            if not replaced:
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return {"host": host, "bytes": len(data)}

    def connect_info(self):
        config = hub_network.load(self.network_conf)
        report = hub_network.status(config)
        hosts = hub_network.sites(hub_host(), config, report)
        return {"hosts": hosts, "primary": hosts[0] if hosts else hub_host(), "ca": ca_info(self.ca_path),
                "tools": {"tailscale": bool(shutil.which("tailscale")), "cloudflared": bool(shutil.which("cloudflared"))},
                "snippets": snippets(hosts[0] if hosts else hub_host())}


class Handler(BaseHTTPRequestHandler):
    server_version = "kvm-hub"
    protocol_version = "HTTP/1.1"
    # Headers and body go out in separate writes. On a kept-alive connection (Caddy keeps its
    # upstream connections open) Nagle's algorithm then holds the body until the client's delayed
    # ACK, about 40 ms on Linux, on every response. TCP_NODELAY sends it at once.
    disable_nagle_algorithm = True

    @property
    def service(self):
        return self.server.service

    def log_message(self, fmt, *args):
        if os.environ.get("KVM_HUB_ACCESS_LOG") == "1":
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # helpers

    def send_json(self, status, payload, headers=None):
        body = json.dumps(payload, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_empty(self, status, headers=None):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    _body = None  # the request body once read; reset per request in route()

    def read_body(self):
        if self._body is not None:
            return self._body
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True  # its unread bytes would be parsed as the next request
            raise ValueError("a non-numeric Content-Length is not a request body") from None
        if length < 0:
            self.close_connection = True  # read(-1) would consume until the client closes
            raise ValueError("a negative Content-Length is not a request body")
        if length > MAX_BODY:
            self.close_connection = True  # its unread bytes would be parsed as the next request
            raise ValueError("request body too large")
        self._body = self.rfile.read(length) if length else b""
        return self._body

    def discard_unread_body(self):
        """Consume a body the handler answered without reading (a 401, 403 or 405).

        Caddy keeps upstream connections alive; bytes left unread would be parsed as the
        start of the next request on the connection, which then fails with 501."""
        if self._body is not None:
            return
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return
        try:
            self.read_body()
        except (ValueError, OSError):
            self.close_connection = True

    def read_json(self):
        raw = self.read_body()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def path_only(self):
        return urllib.parse.urlsplit(self.path).path

    # routing

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        self._body = None
        try:
            self.dispatch(method)
        finally:
            self.discard_unread_body()

    def dispatch(self, method):
        path = self.path_only()
        try:
            if path == "/mcp":
                return self.mcp(method)
            if path == "/ca.crt" and method == "GET":
                return self.ca()
            if path == "/hub/health":
                return self.send_json(200, {"ok": True})
            if path == "/hub/bmc-video-settings" and method == "GET":
                # For kvm-bmc-video on loopback: Caddy proxies only /hub/api/* (and /ca.crt, /mcp).
                settings = self.service.console_settings.load()
                return self.send_json(200, {"view_only_wake": settings["view_only_wake"]})
            if path == "/hub/nbd-auth" and method == "GET":
                header = self.headers.get("Authorization", "")
                token = header[7:].strip() if header[:7].lower() == "bearer " else ""
                caller = self.service.tokens.verify(token)
                if caller is None or caller["access"] not in ("nbd", "control", "full"):
                    return self.send_empty(401, {"WWW-Authenticate": 'Bearer realm="kvm-nbd"'})
                return self.send_empty(200)
            if path.startswith("/hub/api/"):
                return self.console_api(method, path[len("/hub/api/"):])
            self.send_json(404, {"error": "not found"})
        except Exception:  # keep the service up; the traceback in the log has the detail
            import traceback
            traceback.print_exc()
            try:
                # Not str(error): internal messages carry paths, driver state and target internals
                # an authenticated caller has no business reading.
                self.send_json(500, {"error": "internal error; the detail is in the hub log"})
            except OSError:
                pass

    # /ca.crt

    def ca(self):
        # The root that signs the certificate this name is served with, so the disk client and
        # Import-Certificate trust what the browser on this name sees.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].rstrip(".").lower()
        path = self.service.public_ca_path if host.endswith(".ts.net") else self.service.ca_path
        try:
            data = Path(path).read_bytes()
        except OSError:
            return self.send_json(404, {"error": "the hub has no local certificate authority yet (is Caddy running "
                                                 "with tls internal?)"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-x509-ca-cert")
        self.send_header("Content-Disposition", 'attachment; filename="hub-ca.crt"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # /mcp

    def mcp(self, method):
        if method != "POST":
            # No server-initiated stream and no sessions: everything is request/response.
            return self.send_empty(405, {"Allow": "POST"})
        origin = self.headers.get("Origin")
        if origin:
            origin_host = urllib.parse.urlsplit(origin).hostname
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").rsplit(":", 1)[0]
            if origin_host != host.strip("[]"):
                return self.send_json(403, {"error": "cross-origin request refused"})
        header = self.headers.get("Authorization", "")
        token = header[7:].strip() if header[:7].lower() == "bearer " else ""
        caller = self.service.tokens.verify(token)
        if caller is None:
            return self.send_json(401, {"error": "missing or unknown bearer token; create one on the console's "
                                                 "Hub page or with: hub.py token add NAME"},
                                  {"WWW-Authenticate": 'Bearer realm="kvm-hub"'})
        if caller["access"] == "nbd":
            return self.send_json(403, {"error": "NBD tokens cannot access MCP"})
        version = self.headers.get("MCP-Protocol-Version")
        if version and version not in mcp.PROTOCOL_VERSIONS:
            return self.send_json(400, {"error": f"unsupported MCP-Protocol-Version {version}"})
        try:
            message = json.loads(self.read_body() or b"null")
        except ValueError:
            return self.send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        server = mcp.McpServer(self.service.hub, output=None,
                               caller={"name": "token:" + caller["name"], "access": caller["access"]})
        batch = message if isinstance(message, list) else [message]
        responses = [response for response in (server.handle(item) for item in batch) if response is not None]
        if not responses:
            return self.send_empty(202)
        self.send_json(200, responses if isinstance(message, list) else responses[0])

    # /hub/api/routine...: the daily sweep and its approved actions (routine.py)

    def routine_api(self, method, path, user, rank):
        service = self.service
        try:
            answer = routine.handle_api(service.routine, method, path, self.read_json, user,
                                        lambda role: rank >= ROLE_RANK[role], service.hub.audit)
        except routine.RoutineError as error:
            return self.send_json(400, {"error": str(error)})
        if answer is None:
            return self.send_json(404, {"error": "not found"})
        return self.send_json(*answer)

    def serial_api(self, server, user):
        service = self.service
        target = service.hub.targets.get(server)
        if target is None:
            return self.send_json(404, {"error": "Unknown server"})
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"error": "Expected JSON"})
        body = self.read_json()
        if set(body) - {"key", "text", "host", "endpoint"} or body.get("host") != target["host"]:
            return self.send_json(400, {"error": "Check the selected server and input"})
        if body.get("endpoint") != target_config.control_endpoint(target):
            return self.send_json(409, {"error": "Serial endpoint changed. Refresh the server page."})
        args = {"server": server, "seconds": 2}
        key, text = body.get("key"), body.get("text")
        if "key" in body:
            if "text" in body or not isinstance(key, str) or key not in mcp.sol.KEYS or key == "ctrl-alt-del":
                return self.send_json(400, {"error": "Invalid serial key"})
            args["keys"] = [key]
        elif "text" in body:
            if not isinstance(text, str) or not re.fullmatch(r"[ -~]{1,256}", text) or text.startswith("~"):
                return self.send_json(400, {"error": "Use 1–256 printable ASCII characters, without a leading tilde"})
            args["text"] = text
        access = "control" if key or text else "read"
        if access == "control" and ROLE_RANK[user["role"]] < ROLE_RANK["operator"]:
            return self.send_json(403, {"error": "Operator role required"})
        lock = service.serial_locks[server]
        if not lock.acquire(blocking=False):
            return self.send_json(409, {"error": "Serial console busy"})
        try:
            result, _ = service.hub.call("serial_console", args,
                                         caller={"name": "console:" + user["user"], "access": access})
            return self.send_json(200, result)
        except (mcp.ToolError, IpmiError) as error:
            status = {"denied": 403, "unsupported": 409, "busy": 409, "invalid": 400}.get(error.kind, 503)
            message = "Another session owns the serial console" if error.kind == "busy" else str(error)
            return self.send_json(status, {"error": message})
        finally:
            lock.release()

    def vmedia_api(self, method, server, name, need):
        """BMC virtual media from the Servers page: GET reads the drive, POST mounts, ejects, or
        boots one confirmed image (operators; the image must lie under the server's vmedia_sources)."""
        hub = self.service.hub
        if server not in hub.targets:
            return self.send_json(404, {"error": "server not found"})
        boot = None
        if method == "GET":
            tool, args, access = "virtual_media_status", {"server": server}, "read"
        else:
            if not need("operator"):
                return
            body = self.read_json()
            action = body.get("action")
            if action == "mount":
                tool, args = "mount_virtual_media", {"server": server, "image": str(body.get("image") or "")}
            elif action == "unmount":
                tool, args = "unmount_virtual_media", {"server": server}
            elif action == "boot":
                boot = {"image": str(body.get("image") or ""), "efi": body.get("efi", False),
                        "persistent": body.get("persistent", False), "require_power_off": False}
                if not isinstance(boot["efi"], bool) or not isinstance(boot["persistent"], bool):
                    return self.send_json(400, {"error": "efi and persistent must be true or false"})
                tool = args = None
            elif action == "memtest":
                configured = (hub.targets[server].get("memtest_image") or "").strip()
                if not configured:
                    return self.send_json(409, {"error": "no memtest image is configured for this server "
                                                "(set memtest_image under vmedia_sources in bmc-targets.ini)"})
                if "image" in body and body.get("image") != configured:
                    return self.send_json(400, {"error": "memtest uses only the server's configured memtest_image"})
                efi = body.get("efi", False)
                if not isinstance(efi, bool):
                    return self.send_json(400, {"error": "efi must be true or false"})
                if body.get("persistent", False) is not False:
                    return self.send_json(400, {"error": "memtest only supports one-time boot (persistent must be false)"})
                if body.get("confirm") != {"server": server, "image": configured}:
                    return self.send_json(409, {"error": "Check the target server and memtest image and confirm again."})
                boot = {"image": configured, "efi": efi, "persistent": False, "require_power_off": True}
                tool = args = None
            else:
                return self.send_json(400, {"error": "action must be mount, unmount, boot or memtest"})
            access = "control"

        def error_status(error):
            if isinstance(error, mcp.ToolError):
                return {"denied": 403, "unsupported": 409, "busy": 409, "conflict": 409, "unavailable": 503,
                        "unreachable": 503, "failed": 503}.get(error.kind, 400)
            return {"busy": 409, "invalid": 400}.get(getattr(error, "kind", ""), 503)

        actor = "console:" + name
        try:
            if boot is not None:
                result = boot_virtual_media(hub, server, boot["image"], boot["efi"], boot["persistent"], actor,
                                            require_power_off=boot["require_power_off"])
            else:
                result, _ = hub.call(tool, args, caller={"name": actor, "access": access})
        except BootIncomplete as stopped:
            message = f"boot stopped at {stopped.step}: {stopped.error}"
            rollback = stopped.rollback or {}
            actions = rollback.get("actions") or {}
            media_reported = False
            if rollback:
                override = actions.get("boot_override") or {}
                if override.get("ok"):
                    message += "; the CD boot override was cleared"
                elif override:
                    message += "; clearing the CD boot override failed: " + str(override.get("error"))
                media = actions.get("media") or {}
                if media.get("ok"):
                    message += "; the image was ejected again"
                    media_reported = True
                elif media:
                    message += ("; ejecting the image during rollback failed: " + str(media.get("error")) +
                                " (the image may remain inserted)")
                    media_reported = True
                payload = {"rollback": rollback}
            else:
                payload = {}
            mount = stopped.completed.get("mount") or {}
            if not media_reported:
                if rollback.get("media_was_inserted"):
                    message += "; the previously inserted image remains in the virtual CD"
                elif mount:
                    message += ("; the image remains inserted" if mount.get("inserted") is True else
                                "; the BMC accepted the mount but did not confirm insertion")
            if stopped.step == "power_dispatch":
                message += ("; it is uncertain whether the power command reached the BMC; no second reset was sent; "
                            "the media was not speculatively ejected")
            payload.update(stopped.details)
            payload.update(error=message, step=stopped.step, phase=stopped.step)
            if stopped.completed:
                payload["completed"] = stopped.completed
            return self.send_json(error_status(stopped.error), payload)
        except (mcp.ToolError, IpmiError) as error:
            return self.send_json(error_status(error), {"error": str(error)})
        return self.send_json(200, result)

    def screen_api(self, method, server, name, need):
        """Screen readings on the Servers page: POST reads the screen now (operators: it may call the
        model), through the same read_screen tool and audit record as the agent's."""
        hub = self.service.hub
        if server not in hub.targets:
            return self.send_json(404, {"error": "server not found"})
        if not need("operator"):
            return
        source = self.read_json().get("source") or "auto"
        try:
            result, _ = hub.call("read_screen", {"server": server, "source": source},
                                 caller={"name": "console:" + name, "access": "read"})
        except mcp.ToolError as error:
            status = {"denied": 403, "unsupported": 409, "unavailable": 503}.get(error.kind, 400)
            return self.send_json(status, {"error": str(error)})
        except IpmiError as error:
            status = {"busy": 409, "invalid": 400}.get(getattr(error, "kind", ""), 503)
            return self.send_json(status, {"error": str(error)})
        return self.send_json(200, {"server": server, "reading": result})

    def racks_api(self, method, name, rank, need):
        """The rack layout (racks.py, docs/RACK.md): any signed-in role reads it, an admin saves it.
        A save names the version it was edited from (If-Match or "version"); an older one is a 409."""
        service = self.service
        known = sorted(service.hub.targets)  # machines only; the view adds the @console connection
        can_edit = rank >= ROLE_RANK["admin"]
        if method == "GET":
            view = service.racks.view(known, can_edit)
            return self.send_json(200, view, {"ETag": rack_layout.etag(view["version"])})
        if method != "PUT":
            return self.send_json(405, {"error": "use GET or PUT"}, {"Allow": "GET, PUT"})
        if not need("admin"):
            return
        body = self.read_json()
        version = rack_layout.parse_version(self.headers.get("If-Match"))
        if version is None:
            version = rack_layout.parse_version(body.get("version"))
        if version is None:
            return self.send_json(428, {"error": "send the version you edited (If-Match or version)"})
        try:
            record, notes = service.racks.save(body, version, known, name)
        except rack_layout.RackError as error:
            return self.send_json(400, {"error": str(error), "problems": error.problems})
        except rack_layout.RackConflict as error:
            return self.send_json(409, {"error": str(error), "current": service.racks.view(known, can_edit)})
        service.hub.audit({"tool": "rack_layout_save", "actor": name, "ok": True,
                           "arguments": {"version": record["version"], "racks": len(record["racks"]),
                                         "items": sum(len(rack["items"]) for rack in record["racks"]),
                                         "servers": sorted(item["server"] for rack in record["racks"]
                                                           for item in rack["items"] if "server" in item)}})
        view = service.racks.view(known, can_edit)
        view["notes"] = notes
        return self.send_json(200, view, {"ETag": rack_layout.etag(view["version"])})

    # /hub/api

    def console_api(self, method, path):
        try:
            # A revoked operator session must not outlive sign-out in the fleet cache. Reads may use
            # the brief cache, but any mutation must ask the console now: an enumerated list cannot
            # cover every dangerous path — one replayed POST to tokens inside the window mints a
            # bearer token that outlives the session entirely. The fresh check is a loopback call
            # to kvm-web, so the per-write cost is small next to the action itself.
            fresh = method not in ("GET", "HEAD") or path.endswith(("/serial", "/power", "/identify")) \
                    or path in ("agent/decide", "agent/grants")
            user = self.service.console_user(self.headers.get("Cookie", ""), fresh=fresh)
        except ConsoleUnavailable:
            return self.send_json(503, {"error": "the console's sign-in service is not answering; try again shortly"},
                                  {"Retry-After": "5"})
        if user is None:
            return self.send_json(401, {"error": "sign in to the console first"})
        rank = ROLE_RANK[user["role"]]
        name = user.get("user", "console")
        service = self.service

        def need(role):
            if rank < ROLE_RANK[role]:
                self.send_json(403, {"error": f"{role} role required"})
                return False
            return True

        try:
            if path == "bios" or path.startswith("bios/"):  # BIOS optimize mode (bios_optimize.py)
                return self.send_json(*service.bios.route(method, path, self.read_json, name, user["role"]))
            if path == "routine" or path.startswith("routine/"):
                return self.routine_api(method, path, user, rank)
            if path == "thermal" or path.startswith("thermal/"):  # fan tuning (thermal_tuning.py)
                return self.send_json(*service.thermal.route(method, path, self.read_json, name, user["role"]))
            if path == "experiments" or path.startswith("experiments/"):  # measurement experiments
                return self.send_json(*service.experiments.route(method, path, self.read_json, name, user["role"]))
            if path == "ai-status" and method == "GET":
                # The sign-in banner: whether any model provider is usable. Never key material.
                return self.send_json(200, dict(hardware_profile.ai_status(service.agents), role=user["role"],
                                                can_configure=rank >= ROLE_RANK["admin"]))
            if path == "hardware" or path.startswith("hardware/"):  # hardware profiles (hardware_profile.py)
                status, payload = service.hardware.route(method, path, self.read_json, self.headers.get("If-Match"),
                                                         name, user["role"], self.headers.get("Cookie", ""),
                                                         service.auth_url)
                headers = {"ETag": hardware_profile.etag(payload["version"])} \
                    if status == 200 and isinstance(payload.get("version"), int) else None
                return self.send_json(status, payload, headers)
            serial = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/serial", path)
            if serial and method == "POST":
                return self.serial_api(serial.group(1), user)
            if path == "connect" and method == "GET":
                return self.send_json(200, service.connect_info())
            if path == "network" and method == "GET":
                return self.send_json(200, service.hub.network_status())
            if path == "uplink" and method == "GET":
                return self.send_json(200, uplink_status())
            if path == "servers" and method == "GET":
                return self.send_json(200, service.hub.tool_list_servers())
            if path == "fleet" and method == "GET":
                return self.send_json(200, dict(service.fleet.status(), can_control=rank >= ROLE_RANK["operator"]))
            match = re.fullmatch(r"telemetry/([A-Za-z0-9_.-]{1,64})", path)
            if match and method == "GET":
                server = match.group(1)
                if server not in service.hub.targets:
                    return self.send_json(404, {"error": "server not found"})
                return self.send_json(200, service.fleet.telemetry.snapshot(server))
            if path == "racks":
                return self.racks_api(method, name, rank, need)
            if path == "memtest" and method == "POST":
                body = self.read_json()
                result = mcp.memtest.analyze(body.get("machine_id"), body.get("transcript"))
                result["draft"] = None
                if result["locator"]:
                    request = urllib.request.Request(service.auth_url + "/api/component-map/" + result["machine_id"],
                                                     headers={"Cookie": self.headers.get("Cookie", "")})
                    try:
                        with urllib.request.urlopen(request, timeout=5) as response:
                            board = json.loads(response.read(65536))
                    except urllib.error.HTTPError as error:
                        if error.code != 404:
                            return self.send_json(503, {"error": "Could not verify the component map"})
                        board = {}
                    except (OSError, ValueError):
                        return self.send_json(503, {"error": "Could not read the component map"})
                    result["draft"] = mcp.memtest.draft(result, board)
                    result["next_step"] = ("Review the proposed slot and evidence before recording." if result["draft"]
                                           else "No exact reviewed map match. Verify the target and locator.")
                return self.send_json(200, result)
            if path == "diagnostic-run" and method == "GET":
                return self.send_json(200, {"run": service.diagnostic_run.current()})
            if path == "diagnostic-run" and method == "POST":
                if not need("operator"):
                    return
                result = service.diagnostic_run.run(self.read_json().get("server"),
                                                    self.headers.get("Cookie", ""), name)
                service.hub.audit({"tool": "diagnostic_evidence_run", "actor": name, "ok": True,
                                   "arguments": {"server": result["server"],
                                                 "sources": {key: value["status"] for key, value
                                                             in result["sources"].items()}}})
                return self.send_json(200, {"run": result})
            match = re.fullmatch(r"inventory/bmc/([A-Za-z0-9_.-]{1,64})", path)
            if match and method == "GET":
                server = match.group(1)
                if server not in service.hub.targets:
                    return self.send_json(404, {"error": "server not found"})
                try:
                    bmc, _ = service.hub.call("get_inventory", {"server": server},
                                              caller={"name": "console:" + name, "access": "read"})
                except (IpmiError, mcp.ToolError):
                    return self.send_json(503, {"error": "BMC inventory read failed"})
                return self.send_json(200, bmc)
            match = re.fullmatch(r"inventory/merged/([A-Za-z0-9_.-]{1,64})", path)
            if match and method == "GET":
                server = match.group(1)
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                machine_id = target.get("inventory_id")
                if not machine_id:
                    return self.send_json(409, {"error": "set inventory_id for this BMC target first"})
                request = urllib.request.Request(service.auth_url + "/api/inventory/" + machine_id,
                                                 headers={"Cookie": self.headers.get("Cookie", "")})
                try:
                    with urllib.request.urlopen(request, timeout=8) as response:
                        dmi = json.loads(response.read(1 << 20))
                except urllib.error.HTTPError as error:
                    if error.code != 404:
                        return self.send_json(503, {"error": "rescue inventory read failed"})
                    dmi = None
                except (OSError, ValueError):
                    return self.send_json(503, {"error": "rescue inventory read failed"})
                try:
                    bmc, _ = service.hub.call("get_inventory", {"server": server},
                                              caller={"name": "console:" + name, "access": "read"})
                except (IpmiError, mcp.ToolError):
                    return self.send_json(503, {"error": "BMC inventory read failed"})
                return self.send_json(200, merge_inventory(server, machine_id, dmi, bmc))
            match = re.fullmatch(r"inventory/candidates/([A-Za-z0-9_.-]{1,64})", path)
            if match and method == "GET":
                server = match.group(1)
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                request = urllib.request.Request(service.auth_url + "/api/inventory",
                                                 headers={"Cookie": self.headers.get("Cookie", "")})
                try:
                    with urllib.request.urlopen(request, timeout=8) as response:
                        inventory = json.loads(response.read(1 << 20))
                    machines = inventory["machines"]
                    if not isinstance(machines, list):
                        raise ValueError("invalid inventory list")
                except (OSError, ValueError, KeyError, TypeError):
                    return self.send_json(503, {"error": "rescue inventory read failed"})
                try:
                    bmc, _ = service.hub.call("get_inventory", {"server": server},
                                              caller={"name": "console:" + name, "access": "read"})
                except (IpmiError, mcp.ToolError):
                    return self.send_json(503, {"error": "BMC inventory read failed"})
                return self.send_json(200, {"server": server,
                                            "linked_inventory_id": target.get("inventory_id") or None,
                                            "candidates": inventory_candidates(server, machines, bmc)})
            if path == "vmedia" and method == "GET":
                return self.send_json(200, {"servers": [
                    {"server": server, "sources": list(target.get("vmedia_sources") or [])}
                    for server, target in sorted(service.hub.targets.items())],
                    "can_mount": rank >= ROLE_RANK["operator"]})
            if path == "screen" and method == "GET":
                return self.send_json(200, dict(service.screen.overview(),
                                                can_read=rank >= ROLE_RANK["operator"]))
            match = re.fullmatch(r"screen/([A-Za-z0-9_.-]{1,64})", path)
            if match and method == "POST":
                return self.screen_api(method, match.group(1), name, need)
            match = re.fullmatch(r"screen/([A-Za-z0-9_.-]{1,64})/frame", path)
            if match and method == "GET":
                frame = service.screen.frame(match.group(1)) if match.group(1) in service.hub.targets else None
                if frame is None:
                    return self.send_json(404, {"error": "no screen frame kept for this server"})
                return self.send_bytes(200, *frame)
            if path == "snapshots" and method == "GET":
                return self.send_json(200, service.snapshots.overview())
            match = re.fullmatch(r"snapshots/([A-Za-z0-9_.-]{1,64})(/image)?", path)
            if match and method == "GET":
                # Any signed-in role: a picture of the screen, as GET screen/<server>/frame gives.
                server = match.group(1)
                if server not in service.hub.targets:
                    return self.send_json(404, {"error": "server not found"})
                if not match.group(2):
                    return self.send_json(200, service.snapshots.snapshot(server))
                frame = service.snapshots.image(server)
                if frame is None:
                    return self.send_json(404, {"error": "no snapshot of this server's screen yet"})
                return self.send_bytes(200, *frame)
            match = re.fullmatch(r"vmedia/([A-Za-z0-9_.-]{1,64})", path)
            if match and method in ("GET", "POST"):
                return self.vmedia_api(method, match.group(1), name, need)
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/power", path)
            if match and method == "POST":
                if not need("operator"):
                    return
                server = match.group(1)
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "expected application/json"})
                body = self.read_json()
                action = body.get("action")
                if action not in ("on", "soft", "reset", "cycle", "off"):
                    return self.send_json(400, {"error": "unknown power action"})
                # Bind the confirmation to the address the operator saw, even after a config change.
                expected = {"server": server, "host": target["host"], "action": action,
                            "endpoint": target_config.control_endpoint(target)}
                if body.get("confirm") != expected:
                    return self.send_json(409, {"error": "Check the server address and confirm the power action again."})
                try:
                    result, _ = service.hub.call("power", {"server": server, "action": action},
                                                 caller={"name": "console:" + name, "access": "control"})
                except mcp.ToolError as error:
                    return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                          {"error": str(error)})
                except IpmiError as error:
                    return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                return self.send_json(200, result)
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/boot-device", path)
            if match and method == "POST":
                # Controlled boot-device editing (PAR12). The operator must echo the current
                # override exactly as reviewed; the hub then re-reads it under the shared boot
                # lock and refuses when the live state has moved on. The change is applied once
                # and read back through the same driver. Nothing here ever calls power.
                if not need("operator"):
                    return
                server = match.group(1)
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "expected application/json"})
                body = self.read_json()
                device = body.get("device")
                if device not in BOOT_DEVICES:
                    return self.send_json(400, {"error": "unknown boot device"})
                persistent = body.get("persistent")
                efi = body.get("efi")
                if not isinstance(persistent, bool) or not isinstance(efi, bool):
                    return self.send_json(400, {"error": "persistent and efi must be booleans"})
                expected = {"server": server, "host": target["host"], "device": device,
                            "persistent": persistent, "efi": efi,
                            "endpoint": target_config.control_endpoint(target)}
                if body.get("confirm") != expected:
                    return self.send_json(409, {"error": "Check the server address and confirm the boot override again."})
                reviewed = body.get("reviewed")
                if not isinstance(reviewed, dict) or "device" not in reviewed:
                    return self.send_json(409, {"error": "Review the current boot override first."})
                lock = boot_lock(service.hub, server)
                if not lock.acquire(blocking=False):
                    return self.send_json(409, {"error": "a boot operation is already running for this server"})
                try:
                    caller = {"name": "console:" + name, "access": "control"}
                    try:
                        before, _ = service.hub.call("get_boot_device", {"server": server}, caller=caller)
                    except mcp.ToolError as error:
                        return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                              {"error": str(error)})
                    except IpmiError as error:
                        return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                    # Compare the keys the operator reviewed; device/persistent/efi are mandatory.
                    keys = ("device", "device_label", "persistent", "efi", "valid")
                    current = {key: before.get(key) for key in keys if key in before}
                    # valid matters as much as the tuple: a consumed or expired one-time
                    # override is a different state even when device and mode are unchanged.
                    stale = any(key in current and current[key] != reviewed.get(key)
                                for key in ("device", "persistent", "efi", "valid"))
                    if stale:
                        return self.send_json(409, {"error": "The current boot override changed since review; review it again.",
                                                    "current": current})
                    arguments = {"server": server, "device": device, "persistent": persistent, "efi": efi}
                    try:
                        applied, _ = service.hub.call("set_boot_device", arguments, caller=caller)
                    except mcp.ToolError as error:
                        return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                              {"error": str(error)})
                    except IpmiError as error:
                        return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                    # The BMC accepted the write: a failed readback leaves it unconfirmed, not failed.
                    unconfirmed = {}
                    try:
                        readback, _ = service.hub.call("get_boot_device", {"server": server}, caller=caller)
                        back = {key: readback.get(key) for key in keys if key in readback}
                    except Exception as error:
                        unconfirmed = {"unconfirmed": True}
                        back = {"error": str(error) or type(error).__name__}
                    return self.send_json(200, {"server": server, "before": current,
                                                "applied": {key: applied.get(key) for key in ("bmc_reply",) if key in applied},
                                                "readback": back, **unconfirmed,
                                                "note": "no power action was sent; the override arms the next boot the operating system or operator starts"})
                finally:
                    lock.release()
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/identify", path)
            if match and method == "POST":
                # Bounded chassis identify (PAR13): a timed blink request, never the forced
                # continuous mode. Same target-bound confirmation as power, so a stale page
                # cannot blink a re-aimed machine.
                if not need("operator"):
                    return
                server = match.group(1)
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "expected application/json"})
                body = self.read_json()
                seconds = body.get("seconds")
                if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= 255:
                    return self.send_json(400, {"error": "seconds must be an integer from 0 (off) to 255"})
                expected = {"server": server, "host": target["host"], "seconds": seconds,
                            "endpoint": target_config.control_endpoint(target)}
                if body.get("confirm") != expected:
                    return self.send_json(409, {"error": "Check the server address and confirm the identify request again."})
                try:
                    result, _ = service.hub.call("identify_led", {"server": server, "seconds": seconds, "force": False},
                                                 caller={"name": "console:" + name, "access": "control"})
                except mcp.ToolError as error:
                    return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                          {"error": str(error)})
                except IpmiError as error:
                    return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                return self.send_json(200, result)
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/fan-(mode|duty)", path)
            if match and method == "POST":
                # Guarded per-target fan writes (PAR14). Same shape as controlled boot editing:
                # exact target-bound confirmation, a reviewed-state echo re-checked against a
                # fresh read under the per-server fan lock, then one write and a readback.
                # On top of that, fan writes answer to ownership and evidence: an unreachable
                # sidecar means unknown ownership and unknown ownership means no write; an
                # engaged controller on this target means the automatic writer owns the zone;
                # and without fresh fan telemetry a duty change is flying blind.
                if not need("operator"):
                    return
                server, kind = match.groups()
                target = service.hub.targets.get(server)
                if not target:
                    return self.send_json(404, {"error": "server not found"})
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(415, {"error": "expected application/json"})
                body = self.read_json()
                if kind == "mode":
                    mode = body.get("mode")
                    if not isinstance(mode, str) or not re.fullmatch(r"[a-z0-9_]{1,32}", mode or ""):
                        return self.send_json(400, {"error": "unknown fan mode"})
                    confirm_part = {"mode": mode}
                else:
                    zone = body.get("zone")
                    percent = body.get("percent")
                    force_low = body.get("force_low", False)
                    if not isinstance(zone, int) or isinstance(zone, bool) or zone not in (0, 1):
                        return self.send_json(400, {"error": "zone must be 0 or 1"})
                    if not isinstance(percent, int) or isinstance(percent, bool) or not 0 <= percent <= 100:
                        return self.send_json(400, {"error": "percent must be an integer from 0 to 100"})
                    if not isinstance(force_low, bool):
                        return self.send_json(400, {"error": "force_low must be a boolean"})
                    confirm_part = {"zone": zone, "percent": percent}
                expected = {"server": server, "host": target["host"],
                            "endpoint": target_config.control_endpoint(target), **confirm_part}
                if body.get("confirm") != expected:
                    return self.send_json(409, {"error": "Check the server address and confirm the fan change again."})
                reviewed = body.get("reviewed")
                if not isinstance(reviewed, dict) or "mode" not in reviewed:
                    return self.send_json(409, {"error": "Review the current fan state first."})
                ownership = fan_ownership(target, fan_sidecar_state())
                if ownership.get("controlled") is None:
                    return self.send_json(409, {"error": "The fan controller's ownership is unknown; fan writes stay blocked "
                                                         "until its sidecar answers."})
                if ownership.get("controlled"):
                    return self.send_json(409, {"error": "The automatic fan controller owns this target; a manual write would "
                                                         "compete with it. Hand control back first."})
                if ownership.get("ownership_blocked"):
                    return self.send_json(409, {"error": "The fan controller's ownership evidence is damaged; fan writes stay blocked."})
                lock = fan_lock(service.hub, server)
                if not lock.acquire(blocking=False):
                    return self.send_json(409, {"error": "a fan write is already running for this server"})
                try:
                    caller = {"name": "console:" + name, "access": "control"}
                    # max_age 0: the write gate must not rest on sensor samples cached up to
                    # 30 seconds for panel display — the evidence is read now, under the lock.
                    try:
                        before, _ = service.hub.call("get_fan_status", {"server": server, "max_age": 0}, caller=caller)
                    except mcp.ToolError as error:
                        return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                              {"error": str(error)})
                    except IpmiError as error:
                        return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                    fans = before.get("fans") if isinstance(before, dict) else None
                    if not isinstance(fans, list) or not any(isinstance(sensor, dict)
                                                             and isinstance(sensor.get("value"), (int, float)) for sensor in fans):
                        return self.send_json(409, {"error": "No fresh fan telemetry from this target; fan writes stay blocked "
                                                             "while thermal evidence is missing."})
                    before_mode = before.get("mode")
                    if before_mode is None or (isinstance(before_mode, str) and before_mode.startswith("unknown")):
                        return self.send_json(409, {"error": "The current fan mode could not be read; fan writes stay blocked."})
                    if before.get("note"):
                        return self.send_json(409, {"error": "This BMC cannot report its fan mode, so a write here could not be "
                                                             "verified against the current setting; fan writes stay blocked."})
                    # Re-probe ownership under the lock, immediately before writing: the sidecar's
                    # automatic loop shares no lock with this gateway, so the probe that admitted
                    # the request can be seconds old. This is the narrowest check available.
                    fresh_ownership = fan_ownership(target, fan_sidecar_state())
                    if fresh_ownership.get("controlled") is not False or fresh_ownership.get("ownership_blocked"):
                        return self.send_json(409, {"error": "Fan ownership changed while the request was checked; review it again."})
                    current = {"mode": before.get("mode"),
                               "zones": [{"zone": z.get("zone"), "percent": z.get("percent")}
                                         for z in before.get("zones") or [] if isinstance(z, dict)]}
                    if reviewed.get("mode") != current["mode"]:
                        return self.send_json(409, {"error": "The current fan mode changed since review; review it again.",
                                                    "current": current})
                    reviewed_zones = reviewed.get("zones")
                    if isinstance(reviewed_zones, list):
                        current_zones = {z["zone"]: z["percent"] for z in current["zones"]}
                        for z in reviewed_zones:
                            if isinstance(z, dict) and z.get("zone") in current_zones \
                                    and current_zones[z.get("zone")] != z.get("percent"):
                                return self.send_json(409, {"error": "A zone duty changed since review; review it again.",
                                                            "current": current})
                    if kind == "mode":
                        arguments = {"server": server, "mode": mode}
                        tool = "set_fan_mode"
                    else:
                        arguments = {"server": server, "zone": zone, "percent": percent, "force_low": force_low}
                        tool = "set_fan_duty"
                    try:
                        applied, _ = service.hub.call(tool, arguments, caller=caller)
                    except mcp.ToolError as error:
                        return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 400),
                                              {"error": str(error)})
                    except IpmiError as error:
                        return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                    service.hub.audit({"tool": "fan_" + kind, "actor": "console:" + name, "ok": True,
                                       "server": server, **confirm_part})
                    # As for the boot override: the write is accepted whether or not it reads back.
                    unconfirmed = {}
                    try:
                        readback, _ = service.hub.call("get_fan_status", {"server": server}, caller=caller)
                        zones = [z for z in readback.get("zones") or [] if isinstance(z, dict)]
                        back = {"mode": readback.get("mode"),
                                "zones": [{"zone": z.get("zone"), "percent": z.get("percent")} for z in zones]}
                        # get_fan_status reports a zone it could not read in place, without raising.
                        lost = [z["error"] for z in zones if kind == "duty" and z.get("zone") == zone and z.get("error")]
                        if lost:
                            unconfirmed, back["error"] = {"unconfirmed": True}, lost[0]
                    except Exception as error:
                        unconfirmed = {"unconfirmed": True}
                        back = {"error": str(error) or type(error).__name__}
                    return self.send_json(200, {"server": server, "before": current,
                                                "applied": {key: applied.get(key) for key in
                                                            ("mode", "zone", "percent", "bmc_reply", "register") if key in applied},
                                                "readback": back, **unconfirmed,
                                                "note": "a duty write is only an acknowledged command; the readback is what the "
                                                        "BMC reports, and on some boards only the last value this hub requested"})
                finally:
                    lock.release()
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/(sensors|events)", path)
            if match and method == "GET":
                server, kind = match.groups()
                if server not in service.hub.targets:
                    return self.send_json(404, {"error": "server not found"})
                tool = "get_sensors" if kind == "sensors" else "get_event_log"
                try:
                    result, _ = service.hub.call(tool, {"server": server},
                                                 caller={"name": "console:" + name, "access": "read"})
                except (IpmiError, mcp.ToolError) as error:
                    return self.send_json(503, {"error": str(error)})
                return self.send_json(200, result)
            match = re.fullmatch(r"bmc/([A-Za-z0-9_.-]{1,64})/(boot-device|users|network|fan-status)", path)
            if match and method == "GET":
                # PAR10 named reads: fixed route -> fixed tool -> reviewed top-level fields only.
                # Role is enforced before any target resolution or driver invocation: account
                # details are admin-only, network configuration operator-only, the boot device
                # is as harmless as the sensor readings any signed-in role already sees.
                server, kind = match.groups()
                tool, minimum, fields = {
                    "boot-device": ("get_boot_device", None,
                                    ("server", "device", "device_label", "persistent", "efi", "valid")),
                    "users": ("get_bmc_users", hosted.TOOL_ROLES["get_bmc_users"],
                              ("server", "channel", "count", "users")),
                    "network": ("get_bmc_network", hosted.TOOL_ROLES["get_bmc_network"],
                                ("server", "lan", "interface_mode")),
                    # Per-target fan visibility (PAR14). The driver read is augmented with sidecar
                    # ownership evidence and the gateway's write-eligibility verdict below, so the
                    # panel's read-only rows and its dead-control reasons come from one answer.
                    "fan-status": ("get_fan_status", None,
                                   ("server", "mode", "code", "modes", "zones", "fans")),
                }[kind]
                if minimum and not need(minimum):
                    return
                if server not in service.hub.targets:
                    return self.send_json(404, {"error": "server not found"})
                arguments = {"server": server}
                if kind == "users":
                    arguments["channel"] = 1
                try:
                    result, _ = service.hub.call(tool, arguments,
                                                 caller={"name": "console:" + name, "access": "read"})
                except mcp.ToolError as error:
                    # unsupported is permanent for this driver (a Redfish-only target cannot
                    # answer an IPMI LAN read); retrying cannot recover it, unlike a timeout.
                    return self.send_json({"denied": 403, "unsupported": 409}.get(error.kind, 503),
                                          {"error": str(error)})
                except IpmiError as error:
                    return self.send_json(409 if error.kind in ("busy", "unsupported") else 503, {"error": str(error)})
                if not isinstance(result, dict) or result.get("server") != server:
                    # Never deliver a payload belonging to another target, whatever the driver did.
                    return self.send_json(503, {"error": "read result does not match the requested server"})
                reply = {key: result[key] for key in fields if key in result}
                if kind == "fan-status":
                    ownership = fan_ownership(service.hub.targets.get(server), fan_sidecar_state())
                    reply["ownership"] = ownership
                    reply["writes"] = fan_write_eligibility(result, ownership)
                return self.send_json(200, reply)
            if path == "fleet/refresh" and method == "POST":
                # Any signed-in role: it only repeats the read-only BMC checks a viewer already sees
                # (as GET bmc/<server>/sensors does), and a server already being checked is skipped.
                body = self.read_json()
                names = [body["server"]] if body.get("server") else None
                return self.send_json(202, {"checking": service.fleet.refresh(names, wait=False)})
            if path == "fleet/summary" and method == "POST":
                if not need("operator"):
                    return
                started = service.fleet.start_summary(requested_by=name)
                return self.send_json(202, {"started": started, "running": True})
            if path == "tokens":
                if not need("admin"):
                    return
                if method == "GET":
                    return self.send_json(200, {"tokens": service.tokens.list()})
                if method == "POST":
                    body = self.read_json()
                    token = service.tokens.add(body.get("name", ""), body.get("access", "control"))
                    host = body.get("host") or service.connect_info()["primary"]
                    service.hub.audit({"tool": "hub_token_add", "actor": name, "ok": True,
                                       "arguments": {"name": body.get("name"), "access": body.get("access", "control")}})
                    return self.send_json(201, {"token": token, "name": body.get("name"),
                                                "snippets": snippets(host, token)})
            match = re.fullmatch(r"tokens/([A-Za-z0-9_.-]+)", path)
            if match and method == "DELETE":
                if not need("admin"):
                    return
                removed = service.tokens.remove(match.group(1))
                service.hub.audit({"tool": "hub_token_remove", "actor": name, "ok": removed,
                                   "arguments": {"name": match.group(1)}})
                return self.send_json(200 if removed else 404, {"removed": removed})
            if path == "fan-labels":
                # Any signed-in role reads custom fan labels; operators and admins edit or clear them.
                if method == "GET":
                    params = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                    if set(params) - {"server"}:
                        return self.send_json(400, {"error": "only the server query parameter is accepted"})
                    names = params.get("server")
                    if names is not None and (len(names) != 1 or not names[0]):
                        return self.send_json(400, {"error": "name one server for fan labels"})
                    server = fan_label_store.normalize_server(names[0] if names else fan_label_store.SIDECAR_ID)
                    if server != fan_label_store.SIDECAR_ID and server not in service.hub.targets \
                            and not service.fan_labels.has_server(server):
                        return self.send_json(404, {"error": "server not found"})
                    return self.send_json(200, dict(service.fan_labels.get(server),
                                                    can_edit=rank >= ROLE_RANK["operator"]))
                if method != "PUT":
                    return self.send_json(405, {"error": "use GET or PUT"}, {"Allow": "GET, PUT"})
                if not need("operator"):
                    return
                body = self.read_json()
                if set(body) - {"server", "fan", "label"} or "fan" not in body or "label" not in body:
                    return self.send_json(400, {"error": "send fan, label, and optional server"})
                server = fan_label_store.normalize_server(body.get("server", fan_label_store.SIDECAR_ID))
                fan_key = fan_label_store.normalize_fan_key(body.get("fan"))
                clean = fan_label_store.normalize_label(body.get("label"))
                if server != fan_label_store.SIDECAR_ID and server not in service.hub.targets \
                        and not (clean == "" and service.fan_labels.has_label(server, fan_key)):
                    return self.send_json(404, {"error": "server not found"})
                try:
                    view, saved_fan, saved_label = service.fan_labels.set_label(server, fan_key, clean, name)
                except fan_label_store.LabelStoreError as error:
                    return self.send_json(503, {"error": str(error)})
                service.hub.audit({"tool": "fan_labels", "actor": name, "ok": True,
                                   "arguments": {"server": server, "fan": saved_fan, "label": saved_label}})
                return self.send_json(200, dict(view, can_edit=True))
            if path == "console/settings":
                # Any signed-in role reads them (the Settings menu shows them); an admin changes them.
                if method == "GET":
                    return self.send_json(200, dict(service.console_settings.load(),
                                                    can_change=rank >= ROLE_RANK["admin"]))
                if method != "PUT":
                    return self.send_json(405, {"error": "use GET or PUT"}, {"Allow": "GET, PUT"})
                if not need("admin"):
                    return
                body = self.read_json()
                record = service.console_settings.save(body, name)
                service.hub.audit({"tool": "console_settings", "actor": name, "ok": True, "arguments": body})
                return self.send_json(200, dict(record, can_change=True))
            if path == "console/frame" and method == "POST":
                # Agents and MCP tokens take this frame as the X9 screen, so only someone who could
                # operate the server may supply it; a viewer could otherwise show them a fake screen.
                if not need("operator"):
                    return
                # A blank or repeated server is refused, never read as "no name" (the one X9).
                names = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                              keep_blank_values=True).get("server")
                if names is not None and len(names) != 1:
                    return self.send_json(400, {"error": "name one server for the browser console frame"})
                return self.send_json(200, service.store_console_frame(self.read_body(),
                                                                       server=names[0] if names else None))
            if path == "agent" and method == "GET":
                return self.send_json(200, {"config": service.agents.config.public(),
                                            "providers": hosted.PROVIDERS, "access_levels": ACCESS_LEVELS,
                                            "confirm_policies": hosted.CONFIRM_POLICIES, "efforts": hosted.EFFORTS,
                                            "sdk_available": hosted.sdk_available(),
                                            "conversations": service.agents.list(user["role"]),
                                            "watch": service.agents.watch_state,
                                            "alerts": service.agents.alerts(), "role": user["role"],
                                            "scopes": hosted.effective_scopes(service.agents.config.load(),
                                                                              service.agent_grants()),
                                            "memory": service.agents.memory.list()})
            if path == "agent/grants" and method in ("GET", "POST"):
                if not user.get("user"):
                    return self.send_json(403, {"error": "named owner required"})
                if method == "POST" and not need("operator"):
                    return
                body = self.read_json() if method == "POST" else None
                session = service.playbook.current() or {}
                taken = (session.get("target") or {}).get("server") if session.get("taken_over_by") else None
                status, view = service.delegation.request(name, user["role"], service.hub.targets, taken, body)
                if body and status == 200:
                    service.hub.audit({"tool": "grant_" + body["action"], "actor": name, "ok": True,
                                       "arguments": {"server": body["server"], "revision": body["revision"] + 1}})
                return self.send_json(status, view)
            if path == "agent/catalog" and method == "GET":
                if not need("admin"):
                    return
                return self.send_json(200, service.agents.catalog())
            if path == "agent/keys" and method == "POST":
                # The new key is checked by listing its models, then saved; it is never sent back.
                if not need("admin"):
                    return
                body = self.read_json()
                added = service.agents.add_key(str(body.get("provider", "")), body.get("secret", ""),
                                               body.get("label", ""), body.get("base_url", ""))
                service.hub.audit({"tool": "hub_agent_key", "actor": name, "ok": True,
                                   "arguments": {"add": added["key"]["id"], "provider": added["key"]["provider"]}})
                return self.send_json(201, added)
            match = re.fullmatch(r"agent/keys/(k[0-9a-f]{8})", path)
            if match and method == "DELETE":
                if not need("admin"):
                    return
                removed = service.agents.remove_key(match.group(1))
                service.hub.audit({"tool": "hub_agent_key", "actor": name, "ok": True,
                                   "arguments": {"remove": match.group(1),
                                                 **({"PROVIDER": "off"} if removed.get("turned_off") else {})}})
                return self.send_json(200, removed)
            if path == "agent/memory" and method == "GET":
                return self.send_json(200, {"notes": service.agents.memory.list()})
            if path == "agent/memory" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                note = service.agents.memory.add(body.get("note"), body.get("server", ""), by=name)
                return self.send_json(201, {"note": note})
            match = re.fullmatch(r"agent/memory/(m[0-9a-f]{6})", path)
            if match and method == "DELETE":
                if not need("operator"):
                    return
                service.agents.memory.forget(match.group(1))
                return self.send_json(200, {"forgot": match.group(1)})
            if path == "agent" and method == "PUT":
                if not need("admin"):
                    return
                # A save from the Hub page names the revision its form was loaded from (REVISION); if
                # the settings changed since, it is refused (409) instead of undoing that change.
                body = self.read_json()
                revision = body.pop("REVISION", None)
                values = service.agents.config.update(body, revision=revision)
                service.hub.audit({"tool": "hub_agent_settings", "actor": name, "ok": True,
                                   "arguments": {k: v for k, v in values.items() if k != "API_KEY"}})
                return self.send_json(200, {"config": service.agents.config.public(values)})
            if path == "agent/test" and method == "POST":
                if not need("admin"):
                    return
                return self.send_json(200, service.agents.test())
            if path == "agent/models" and method == "POST":
                # Lists the provider's models for the key typed on the Hub page, before it is saved.
                if not need("admin"):
                    return
                return self.send_json(200, service.agents.models(self.read_json()))
            if path == "agent/watch" and method == "POST":
                if not need("operator"):
                    return
                try:
                    started = service.agents.watch_once(background=True)
                except hosted.AgentError as error:  # one is already running
                    return self.send_json(409, {"error": str(error)})
                if started is None:
                    return self.send_json(409, {"error": "the hub agent is off; pick a model provider first"})
                return self.send_json(202, {"started": True, "conversation": started})
            if path == "agent/playbook" and method == "GET":
                return self.send_json(200, {"session": service.playbook.current()})
            if path == "agent/playbook/preview" and method == "GET":
                names = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                              keep_blank_values=True).get("server")
                if names is not None and (len(names) != 1 or not names[0].strip()):
                    return self.send_json(400, {"error": "name one server for playbook preview"})
                preview_args = {"server": names[0]} if names else {}
                return self.send_json(200, service.playbook.preview(self.headers.get("Cookie", ""), name,
                                                                    **preview_args))
            if path == "agent/playbook/cmos-proposal" and method == "GET":
                # Read-only and inert: evidence for a decision a person takes in the admin flow.
                if not need("operator"):
                    return
                names = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                              keep_blank_values=True).get("server")
                if names is not None and (len(names) != 1 or not names[0].strip()):
                    return self.send_json(400, {"error": "name one server for the CMOS proposal"})
                proposal_args = {"server": names[0]} if names else {}
                return self.send_json(200, service.playbook.cmos_proposal(self.headers.get("Cookie", ""), name,
                                                                          **proposal_args))
            if path == "agent/playbook" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                target_args = {key: body[key] for key in ("server", "endpoint_revision")
                               if key in body and body[key] is not None}
                session = service.playbook.start(self.headers.get("Cookie", ""), name,
                                                 body.get("expected_test"), **target_args)
                audit_args = {"test": session["test"]["id"], "state": session["state"]}
                if isinstance(session.get("target"), dict) and session["target"].get("server"):
                    audit_args["server"] = session["target"]["server"]
                service.hub.audit({"tool": "playbook_first_test", "actor": name, "ok": True,
                                   "arguments": audit_args})
                return self.send_json(200, {"session": session})
            if path == "agent/playbook/continue" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                target_args = {key: body[key] for key in ("server", "endpoint_revision")
                               if key in body and body[key] is not None}
                session = service.playbook.continue_test(body.get("id"), body.get("expected_test"),
                                                        self.headers.get("Cookie", ""), name,
                                                        **target_args)
                audit_args = {"test": session["test"]["id"], "state": session["state"]}
                if isinstance(session.get("target"), dict) and session["target"].get("server"):
                    audit_args["server"] = session["target"]["server"]
                service.hub.audit({"tool": "playbook_followup_test", "actor": name, "ok": True,
                                   "arguments": audit_args})
                return self.send_json(200, {"session": session})
            if path == "agent/playbook/verify" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                target_args = {key: body[key] for key in ("server", "endpoint_revision")
                               if key in body and body[key] is not None}
                session = service.playbook.verify_outcome(body.get("id"),
                                                          self.headers.get("Cookie", ""), name,
                                                          **target_args)
                audit_args = {"session": session["id"], "status": session["outcome"]["status"]}
                if isinstance(session.get("target"), dict) and session["target"].get("server"):
                    audit_args["server"] = session["target"]["server"]
                service.hub.audit({"tool": "playbook_outcome_check", "actor": name, "ok": True,
                                   "arguments": audit_args})
                return self.send_json(200, {"session": session})
            if path == "agent/playbook/inspect-image" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                target_args = {key: body[key] for key in ("server", "endpoint_revision")
                               if key in body and body[key] is not None}
                session = service.playbook.inspect_image(body.get("id"),
                                                          self.headers.get("Cookie", ""), name,
                                                          **target_args)
                audit_args = {"session": session["id"], "status": session["image_inspection"]["status"]}
                if isinstance(session.get("target"), dict) and session["target"].get("server"):
                    audit_args["server"] = session["target"]["server"]
                service.hub.audit({"tool": "playbook_image_inspection", "actor": name, "ok": True,
                                   "arguments": audit_args})
                return self.send_json(200, {"session": session})
            if path == "agent/playbook/takeover" and method == "POST":
                if not need("operator"):
                    return
                session = service.playbook.takeover(self.read_json().get("id"), name)
                service.delegation.takeover((session.get("target") or {}).get("server"))
                service.hub.audit({"tool": "playbook_takeover", "actor": name, "ok": True,
                                   "arguments": {"session": session["id"]}})
                return self.send_json(200, {"session": session})
            if path == "agent/playbook/action" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                session = service.playbook.record_action(body.get("id"), body.get("note"), name)
                service.hub.audit({"tool": "playbook_manual_work_record", "actor": name, "ok": True,
                                   "arguments": {"session": session["id"],
                                                 "count": len(session["manual_actions"])}})
                return self.send_json(200, {"session": session})
            if path == "agent/recovery" and method == "GET":
                return self.send_json(200, service.recovery.status())
            if path == "agent/recovery/runs" and method == "GET":
                # Read-only: the playbook's proposals as evaluation/score.py fault-run records.
                return self.send_json(200, service.recovery.evaluation())
            if path == "agent/recovery/plan" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                result = service.recovery.plan(str(body.get("server", "")), body.get("expected_first_tests"),
                                               body.get("fault_injected_at"), actor=name)
                service.hub.audit({"tool": "recovery_plan", "actor": name, "ok": True,
                                   "arguments": {"server": body.get("server"), "session": result["session"],
                                                 "expected_first_tests": body.get("expected_first_tests"),
                                                 "fault_injected_at": body.get("fault_injected_at")}})
                return self.send_json(200, result)
            if path == "agent/recovery/check" and method == "POST":
                if not need("operator"):
                    return
                server = str(self.read_json().get("server", ""))
                decision = service.recovery.check_now(server)
                return self.send_json(200, {"server": server, "decision": decision,
                                            **service.recovery.status()})
            if path == "agent/chat" and method == "POST":
                if not need("operator"):
                    return
                body = self.read_json()
                actor = service.actor(self.headers.get("Cookie", ""), name)
                return self.send_json(200, service.agents.chat(body.get("message"), body.get("conversation"),
                                                               user=name, role=user["role"], actor=actor))
            if path == "agent/decide" and method == "POST":
                if not need("operator"):
                    return
                # The decision names the card the person saw (its proposal id and digest), and approve
                # is a literal true or false: anything else is refused, never guessed.
                body = self.read_json()
                if not isinstance(body.get("approve"), bool):
                    return self.send_json(400, {"error": "approve must be true or false"})
                if not isinstance(body.get("conversation"), str) or not body["conversation"]:
                    return self.send_json(400, {"error": "name the conversation you decide in"})
                if not all(isinstance(body.get(key), str) and body[key] for key in ("proposal", "digest")):
                    return self.send_json(400, {"error": "name the proposal you decide (proposal and digest)"})
                return self.send_json(200, service.agents.decide(body["conversation"], body["approve"],
                                                                 user=name, role=user["role"],
                                                                 proposal=body["proposal"], digest=body["digest"]))
            match = re.fullmatch(r"agent/conversations/([0-9a-f]{12})", path)
            if match and method == "GET":
                return self.send_json(200, service.agents.get(match.group(1)).public(user["role"]))
            return self.send_json(404, {"error": "not found"})
        except PlaybookError as error:
            return self.send_json(error.status, {"error": error.code, "detail": error.detail})
        except hosted.AgentForbidden as error:
            return self.send_json(403, {"error": str(error)})
        except hosted.AgentConflict as error:
            return self.send_json(409, {"error": str(error)})
        except (TokenError, hosted.AgentError, NoteError, KeyStoreError, ValueError) as error:
            return self.send_json(400, {"error": str(error)})


class HubHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, service):
        super().__init__(address, Handler)
        self.service = service


def build_service(config_path=None, tokens_path=None, agent_conf=None, state_dir=None, provider_factory=None):
    config = target_config.load(config_path)
    hub = mcp.Hub(config)
    agents = hosted.AgentHost(hub, hosted.AgentConfig(agent_conf), state_dir=state_dir,
                              provider_factory=provider_factory)
    return HubService(hub, TokenStore(tokens_path), agents, fleet=Fleet(hub, agents, state_dir=state_dir))


def parse_listen(value):
    host, _, port = value.rpartition(":")
    return host or "127.0.0.1", int(port)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", help="BMC targets file (default as for kvm-mcp)")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--listen", default=os.environ.get("KVM_HUB_LISTEN", DEFAULT_LISTEN))
    token = sub.add_parser("token")
    token_sub = token.add_subparsers(dest="action", required=True)
    add = token_sub.add_parser("add")
    add.add_argument("name")
    add.add_argument("--access", choices=ACCESS_LEVELS, default="control")
    add.add_argument("--host", help="name or address the PC will use (default: the hub's primary name)")
    token_sub.add_parser("list")
    remove = token_sub.add_parser("rm")
    remove.add_argument("name")
    connect = sub.add_parser("connect")
    connect.add_argument("--host")
    runs = sub.add_parser("recovery-runs")
    runs.add_argument("--state", default=str(Path(os.environ.get("KVM_AGENT_STATE") or hosted.STATE_DIR)
                                             / "recovery.json"))
    sweep = sub.add_parser("routine-sweep")
    sweep.add_argument("--trigger", default="timer", help="who started it: timer (skipped with ENABLED=0) or a name")
    routine_runs = sub.add_parser("routine-runs")
    routine_runs.add_argument("--state", default=str(Path(os.environ.get("KVM_AGENT_STATE") or hosted.STATE_DIR)
                                                     / routine.ACTIONS_FILE))
    options = parser.parse_args(argv)

    if options.command in ("routine-sweep", "routine-runs"):
        return routine.cli(options, os.environ.get("KVM_AGENT_STATE") or hosted.STATE_DIR)

    if options.command == "recovery-runs":
        try:
            report = evaluation_from_file(options.state)
        except (OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    if options.command == "token":
        store = TokenStore()
        if options.action == "list":
            for entry in store.list():
                created = time.strftime("%Y-%m-%d", time.localtime(entry["created"])) if entry["created"] else "?"
                print(f"{entry['name']:24} {entry['access']:8} {created}")
            return 0
        try:
            if options.action == "rm":
                return 0 if store.remove(options.name) else 1
            value = store.add(options.name, options.access)
        except TokenError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        host = options.host or hub_host()
        print(f"Token for {options.name} (access={options.access}); shown once:\n\n  {value}\n")
        print_setup(snippets(host, value), ca_info(os.environ.get("KVM_CADDY_CA") or CADDY_CA))
        return 0
    if options.command == "connect":
        config = hub_network.load()
        hosts = hub_network.sites(options.host or hub_host(), config, hub_network.status(config))
        print("The hub answers on:", ", ".join(f"https://{host}/" for host in hosts))
        print_setup(snippets(hosts[0]), ca_info(os.environ.get("KVM_CADDY_CA") or CADDY_CA))
        return 0

    service = build_service(options.config)
    host, port = parse_listen(options.listen)
    httpd = HubHTTPServer((host, port), service)
    threading.Thread(target=service.agents.watch_forever, daemon=True).start()
    threading.Thread(target=service.fleet.poll_forever, daemon=True).start()
    threading.Thread(target=service.recovery.poll_forever, daemon=True).start()
    threading.Thread(target=service.routine.poll_forever, daemon=True).start()
    threading.Thread(target=service.thermal.poll_forever, daemon=True).start()
    threading.Thread(target=service.experiments.poll_forever, daemon=True).start()
    print(f"kvm-hub listening on {host}:{port}", file=sys.stderr, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def print_setup(snips, ca):
    if ca.get("available"):
        print(f"Hub certificate SHA-256 (check it matches after downloading):\n  {ca['sha256']}\n")
    for label, key in (("Windows (PowerShell)", "windows"), ("macOS", "macos"), ("Linux", "linux")):
        print(f"{label}:\n" + "\n".join("  " + line for line in snips[key].splitlines()) + "\n")
    print("Other MCP clients (.mcp.json):\n" + snips["mcp_json"])


if __name__ == "__main__":
    sys.exit(main())
