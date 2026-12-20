"""Read-only BMC service availability and session-policy inventory.

Every service keeps its own supported/enabled/port triple and provenance; a
disabled service keeps its configured port, and an absent source never erases
a known setting. Console mouse and media attach modes are modeled as
independent fields: an unknown enumeration never grants input, attach or
viewer permission. No connection secrets (SNMP communities, bind credentials)
are part of the model.
"""

import time

from ipmi import IpmiError
import read_adapter


# Map our independent service keys to Redfish ManagerNetworkProtocol members.
_SERVICES = {
    "http": "HTTP",
    "https": "HTTPS",
    "ssh": "SSH",
    "ikvm": "KVMIP",
    "remote_storage": "VirtualMedia",
    "wsman": "WSMAN",
    "snmp": "SNMP",
}

_MOUSE_MODES = frozenset(("absolute", "relative", "single", "double", "unknown"))
_ATTACH_MODES = frozenset(("attach", "auto_attach", "detach", "unknown"))


def _obj(value):
    return value if isinstance(value, dict) else {}


def _bool(value):
    return value if isinstance(value, bool) else None


def _port(value):
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and value.isdigit():
        number = int(value)
        return number if 1 <= number <= 65535 else None
    return None


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def normalize_service(member, present):
    """One service: enabled state independent of its retained configured port."""
    member = _obj(member)
    return {
        "present": present,
        "enabled": _bool(member.get("ProtocolEnabled")),
        "port": _port(member.get("Port")),
    }


def normalize_network_protocol(network_protocol):
    network_protocol = _obj(network_protocol)
    services = {}
    for key, member_name in _SERVICES.items():
        member = network_protocol.get(member_name)
        services[key] = normalize_service(member, isinstance(member, dict))
    return services


def _enum(value, allowed):
    text = _text(value)
    if text is None:
        return None, "absent"
    lowered = text.strip().lower()
    if lowered in allowed and lowered != "unknown":
        return lowered, "recognized"
    return None, "unknown_enum"


def normalize_console(console):
    """Mouse/attach modes are observational only; unknown never grants permission."""
    console = _obj(console)
    mouse, mouse_state = _enum(console.get("MouseMode"), _MOUSE_MODES)
    attach, attach_state = _enum(console.get("AttachMode"), _ATTACH_MODES)
    return {
        "present": isinstance(console, dict) and bool(console),
        "mouse_mode": mouse,
        "mouse_mode_qualification": mouse_state,
        "attach_mode": attach,
        "attach_mode_qualification": attach_state,
        # Input/media/viewer permission is never derived from these reads.
        "permits_input": False,
        "permits_media_attach": False,
    }


def normalize_session_policy(network_protocol, manager=None):
    """Web session timeout, kept independent of service availability."""
    network_protocol = _obj(network_protocol)
    timeout = None
    source = "absent"
    for candidate, name in ((network_protocol.get("SessionTimeout"), "NetworkProtocol.SessionTimeout"),
                            (_obj(manager).get("WebSessionTimeout"), "Manager.WebSessionTimeout")):
        if isinstance(candidate, (int, float)) and not isinstance(candidate, bool) and candidate >= 0:
            timeout = candidate
            source = name
            break
    return {
        "present": timeout is not None,
        "web_timeout_seconds": timeout,
        "source": source,
    }


def normalize(network_protocol, manager=None, console=None):
    return {
        "services": normalize_network_protocol(network_protocol),
        "session": normalize_session_policy(network_protocol, manager),
        "console": normalize_console(console),
    }


def _optional_get(client, path, max_age=0):
    try:
        return client.get(path, max_age)
    except IpmiError as error:
        if error.kind == "unsupported":
            return None
        raise


def collect_redfish(client, *, max_age=0):
    """Collect standard Redfish service availability; console/session absent stays absent."""
    managers = client.managers(max_age)
    if not managers:
        raise IpmiError("Redfish lists no manager", "unsupported")
    manager = managers[0]
    network_protocol = None
    manager_path = manager.get("@odata.id")
    if isinstance(manager_path, str) and manager_path.startswith("/"):
        network_protocol = _optional_get(client, manager_path.rstrip("/") + "/NetworkProtocol", max_age)
    if network_protocol is None:
        raise IpmiError("Redfish publishes no network protocol inventory", "unsupported")
    console = manager.get("Console") if isinstance(manager.get("Console"), dict) else None
    return normalize(network_protocol, manager, console)


SERVICE_ALLOWLIST = {
    "services": {key: {"present": True, "enabled": True, "port": True} for key in _SERVICES},
    "session": {"present": True, "web_timeout_seconds": True, "source": True},
    "console": {
        "present": True,
        "mouse_mode": True,
        "mouse_mode_qualification": True,
        "attach_mode": True,
        "attach_mode_qualification": True,
        "permits_input": True,
        "permits_media_attach": True,
    },
}


def read_service_inventory(driver, *, server, driver_family, permitted=True,
                           supported=None, clock=time.time):
    """Run the service/session inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "service_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("service_inventory"))
    return read_adapter.adapt_read(
        "service_session_policy",
        lambda: driver.service_inventory(),
        server=server,
        driver=driver_family,
        source="driver.service_inventory",
        allowlist=SERVICE_ALLOWLIST,
        required=("services.https.present",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
