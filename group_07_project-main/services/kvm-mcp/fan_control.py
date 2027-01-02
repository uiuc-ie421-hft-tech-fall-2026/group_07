"""Fan-controller ownership evidence, shared by every fan write path.

The kvm-bmc sidecar (services/kvm-bmc) answers on loopback with what its
automatic fan controller owns. Both write gateways — the console's fan write
routes in kvm-hub and the set_fan_mode/set_fan_duty tools here in kvm-mcp —
must agree on the reading of that evidence, so it lives here exactly once:

  controlled is True   the controller is engaged on this target, so a manual
                       duty write would compete with it
  controlled is False  the evidence says no controller owns this target
  controlled is None   ownership is ambiguous (no probe answer, or the match
                       cannot be proven), and ambiguity must block writes

None means unreachable — and unreachable means ownership is unknown, never
that the controller is absent. Only a reached sidecar's own state can say
what it owns.
"""

import json
import os
import socket
import urllib.request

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
