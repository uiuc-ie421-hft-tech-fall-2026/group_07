"""Read-only KCS-control and SSDP inventory models.

KCS control is read through the standard IPMI Get Channel Info (App/42h) and
Get Channel Access (App/41h) commands for the fixed system-interface channel
0x0f. Volatile and non-volatile access generations stay independent; neither
one is copied over the other. Supermicro's ``Disable KCS`` state is represented
as privilege-limit code 15 with explicit vendor-extension qualification rather
than silently treated as a standard IPMI privilege.

SSDP state uses the standard Redfish ManagerNetworkProtocol.SSDP object, which
matches the enable/port/multicast-interval/TTL/IPv6-scope surface documented on
ATEN-based Supermicro BMCs. Numeric zero and boolean false are real published
values here: they are never converted to null. Missing or unknown values remain
null and never mean disabled.

This module is read-only. It contains no write command, no generic request
forwarder and no permission inference beyond the PAR02 caller's policy gate.
"""

import time

from ipmi import IpmiError
import read_adapter


SYSTEM_INTERFACE_CHANNEL = 0x0F
IPMI_NETFN_APP = 0x06
IPMI_GET_CHANNEL_ACCESS = 0x41
IPMI_GET_CHANNEL_INFO = 0x42
CHANNEL_ACCESS_NONVOLATILE = 0x40
CHANNEL_ACCESS_VOLATILE = 0x80

_MEDIUMS = {
    0x01: "ipmb",
    0x04: "lan",
    0x05: "serial_modem",
    0x06: "other_lan",
    0x0C: "system_interface",
}
_PROTOCOLS = {
    0x01: "ipmb_1_0",
    0x04: "ipmi_smbus",
    0x05: "kcs",
    0x06: "smic",
    0x07: "bt_1_0",
    0x08: "bt_1_5",
    0x09: "terminal_mode",
}
_SESSION_SUPPORT = {
    0: "session-less",
    1: "single-session",
    2: "multi-session",
    3: "session-based",
}
_ACCESS_MODES = {
    0: "disabled",
    1: "pre_boot_only",
    2: "always_available",
    3: "shared",
}
_PRIVILEGES = {
    1: "callback",
    2: "user",
    3: "operator",
    4: "administrator",
    5: "oem",
}
_IPV6_SCOPES = frozenset(("link", "site", "organization"))


def _enum(value, allowed):
    if value in allowed:
        return value, "recognized"
    return None, "unknown_enum"


def parse_channel_info(data):
    """Normalize the nine data bytes of IPMI Get Channel Info (App/42h).

    `data` is the successful response payload as returned by ipmitool raw; it
    does not include the completion code. A short or long reply is malformed,
    never padded or truncated into a plausible channel.
    """
    if not isinstance(data, (list, tuple)) or len(data) != 9:
        raise ValueError("Get Channel Info response must contain exactly nine data bytes")
    if any(not isinstance(byte, int) or isinstance(byte, bool) or not 0 <= byte <= 0xFF for byte in data):
        raise ValueError("Get Channel Info response contains a non-byte value")
    medium_code = data[1] & 0x7F
    protocol_code = data[2] & 0x1F
    session_code = (data[3] & 0xC0) >> 6
    return {
        "channel": data[0] & 0x0F,
        "medium": _MEDIUMS.get(medium_code),
        "medium_code": medium_code,
        "medium_qualification": "recognized" if medium_code in _MEDIUMS else "unknown_enum",
        "protocol": _PROTOCOLS.get(protocol_code),
        "protocol_code": protocol_code,
        "protocol_qualification": "recognized" if protocol_code in _PROTOCOLS else "unknown_enum",
        "session_support": _SESSION_SUPPORT.get(session_code),
        "session_support_code": session_code,
        "active_session_count": data[3] & 0x3F,
        "protocol_vendor_id": data[4] | (data[5] << 8) | (data[6] << 16),
        "source": "ipmi-get-channel-info",
    }


def empty_channel_access(source):
    """A typed missing access generation. Null fields stay missing evidence."""
    return {
        "present": False,
        "access_mode": None,
        "access_mode_code": None,
        "access_mode_qualification": "absent",
        "alerting_disabled": None,
        "per_message_authentication_disabled": None,
        "user_level_authentication_disabled": None,
        "privilege_limit": None,
        "privilege_limit_code": None,
        "privilege_limit_qualification": "absent",
        "source": source,
    }


def parse_channel_access(data, *, source):
    """Normalize the two data bytes of IPMI Get Channel Access (App/41h).

    The bit fields are published as disable bits in the IPMI command. They are
    kept with explicit ``*_disabled`` names so no inversion is hidden. Privilege
    code 15 is Supermicro's documented KCS-disable extension and is qualified as
    such; other unknown codes stay null rather than being guessed.
    """
    if not isinstance(data, (list, tuple)) or len(data) != 2:
        raise ValueError("Get Channel Access response must contain exactly two data bytes")
    if any(not isinstance(byte, int) or isinstance(byte, bool) or not 0 <= byte <= 0xFF for byte in data):
        raise ValueError("Get Channel Access response contains a non-byte value")
    access_mode_code = data[0] & 0x07
    privilege_code = data[1] & 0x0F
    if privilege_code in _PRIVILEGES:
        privilege = _PRIVILEGES[privilege_code]
        privilege_qualification = "standard"
    elif privilege_code == 0x0F:
        privilege = "no_access"
        privilege_qualification = "vendor_extension"
    else:
        privilege = None
        privilege_qualification = "unknown_enum"
    return {
        "present": True,
        "access_mode": _ACCESS_MODES.get(access_mode_code),
        "access_mode_code": access_mode_code,
        "access_mode_qualification": "recognized" if access_mode_code in _ACCESS_MODES else "unknown_enum",
        # These are the disable bits exactly as the standard command defines them.
        "alerting_disabled": bool(data[0] & 0x20),
        "per_message_authentication_disabled": bool(data[0] & 0x10),
        "user_level_authentication_disabled": bool(data[0] & 0x08),
        "privilege_limit": privilege,
        "privilege_limit_code": privilege_code,
        "privilege_limit_qualification": privilege_qualification,
        "source": source,
    }


def _source_error_kind(error):
    if isinstance(error, ValueError):
        return "malformed_response"
    kind = getattr(error, "kind", None)
    return kind if isinstance(kind, str) and kind else "transport_error"


def collect_kcs_ipmi(raw, *, channel=SYSTEM_INTERFACE_CHANNEL):
    """Collect KCS state through three read-only standard IPMI raw commands.

    `raw` has the same shape as `Ipmitool.raw`. The collector verifies that the
    fixed system-interface channel really reports the KCS protocol before it
    interprets channel access; a LAN channel is never mislabeled as KCS.
    """
    if not isinstance(channel, int) or isinstance(channel, bool) or not 0 <= channel <= 0x0F:
        raise ValueError("IPMI channel must be an integer from 0 through 15")
    info = parse_channel_info(raw(IPMI_NETFN_APP, IPMI_GET_CHANNEL_INFO, channel))
    if info["channel"] != channel:
        raise ValueError("Get Channel Info answered for a different channel")
    if info["medium"] != "system_interface" or info["protocol"] != "kcs":
        raise IpmiError("the fixed system-interface channel does not report the KCS protocol", "unsupported")

    result = dict(info)
    errors = {}
    for key, selector, source in (
            ("volatile", CHANNEL_ACCESS_VOLATILE, "ipmi-get-channel-access-volatile"),
            ("nonvolatile", CHANNEL_ACCESS_NONVOLATILE, "ipmi-get-channel-access-nonvolatile")):
        try:
            result[key] = parse_channel_access(
                raw(IPMI_NETFN_APP, IPMI_GET_CHANNEL_ACCESS, channel, selector), source=source)
        except (IpmiError, ValueError) as error:
            errors[key] = _source_error_kind(error)
            result[key] = empty_channel_access(source)
    result["source_errors"] = errors
    result["sources"] = ["ipmi-get-channel-info"]
    for key in ("volatile", "nonvolatile"):
        if result[key]["present"]:
            result["sources"].append(result[key]["source"])
    if not result["volatile"]["present"] and not result["nonvolatile"]["present"]:
        if set(errors.values()) == {"unsupported"}:
            raise IpmiError("the BMC does not expose channel access on the KCS channel", "unsupported")
        raise IpmiError("neither KCS channel-access generation could be read", "failed")
    return result


def _bool(value):
    return value if isinstance(value, bool) else None


def _integer(value, minimum=None, maximum=None):
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    if minimum is not None and value < minimum:
        return None
    if maximum is not None and value > maximum:
        return None
    return value


def normalize_ssdp(member, *, source):
    """Normalize one Redfish/ATEN-shaped SSDP object.

    ATEN's documented page and the standard Redfish SSDP object expose the same
    five semantic settings. All validation is local type/range checking; absent
    values stay null. In particular, port 0 and multicast interval 0 remain
    numeric zero because firmware documentation presents numeric input ranges
    and Redfish defines interval zero as disabling NOTIFY transmissions.
    """
    member = member if isinstance(member, dict) else {}
    scope_text = member.get("NotifyIPv6Scope")
    if isinstance(scope_text, str) and scope_text.strip():
        scope, scope_qualification = _enum(scope_text.strip().lower(), _IPV6_SCOPES)
    else:
        scope, scope_qualification = None, "absent"
    return {
        "present": bool(member),
        "enabled": _bool(member.get("ProtocolEnabled")),
        "port": _integer(member.get("Port"), 0, 65535),
        "notify_ttl": _integer(member.get("NotifyTTL"), 0, 255),
        "notify_multicast_interval_seconds": _integer(member.get("NotifyMulticastIntervalSeconds"), 0),
        "notify_ipv6_scope": scope,
        "notify_ipv6_scope_qualification": scope_qualification,
        "source": source,
    }


def collect_ssdp_redfish(client, *, max_age=0):
    """Collect SSDP state from the manager's local standard NetworkProtocol resource."""
    managers = client.managers(max_age)
    if not managers:
        raise IpmiError("Redfish lists no manager", "unsupported")
    manager = managers[0] if isinstance(managers[0], dict) else {}
    network_link = manager.get("NetworkProtocol")
    path = network_link.get("@odata.id") if isinstance(network_link, dict) else None
    if not (isinstance(path, str) and path.startswith("/")):
        raise IpmiError("Redfish publishes no manager network protocol inventory", "unsupported")
    network_protocol = client.get(path, max_age)
    member = network_protocol.get("SSDP") if isinstance(network_protocol, dict) else None
    if not isinstance(member, dict):
        raise IpmiError("Redfish publishes no SSDP settings member", "unsupported")
    return normalize_ssdp(member, source="redfish-manager-network-protocol")


KCS_ACCESS_ALLOWLIST = {
    "present": True,
    "access_mode": True,
    "access_mode_code": True,
    "access_mode_qualification": True,
    "alerting_disabled": True,
    "per_message_authentication_disabled": True,
    "user_level_authentication_disabled": True,
    "privilege_limit": True,
    "privilege_limit_code": True,
    "privilege_limit_qualification": True,
    "source": True,
}

KCS_ALLOWLIST = {
    "channel": True,
    "medium": True,
    "medium_code": True,
    "medium_qualification": True,
    "protocol": True,
    "protocol_code": True,
    "protocol_qualification": True,
    "session_support": True,
    "session_support_code": True,
    "active_session_count": True,
    "protocol_vendor_id": True,
    "source": True,
    "volatile": dict(KCS_ACCESS_ALLOWLIST),
    "nonvolatile": dict(KCS_ACCESS_ALLOWLIST),
    "source_errors": {"volatile": True, "nonvolatile": True, "channel_info": True},
    "sources": [True],
}

SSDP_ALLOWLIST = {
    "present": True,
    "enabled": True,
    "port": True,
    "notify_ttl": True,
    "notify_multicast_interval_seconds": True,
    "notify_ipv6_scope": True,
    "notify_ipv6_scope_qualification": True,
    "source": True,
}


def read_kcs_control(driver, *, server, driver_family, permitted=True,
                     supported=None, clock=time.time):
    """Run the KCS-control inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "kcs_control", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("kcs_control"))
    return read_adapter.adapt_read(
        "kcs_control",
        lambda: driver.kcs_control(),
        server=server,
        driver=driver_family,
        source="driver.kcs_control",
        allowlist=KCS_ALLOWLIST,
        required=("channel", "volatile.privilege_limit", "nonvolatile.privilege_limit"),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )


def read_ssdp_state(driver, *, server, driver_family, permitted=True,
                    supported=None, clock=time.time):
    """Run the SSDP-state inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "ssdp_state", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("ssdp_state"))
    return read_adapter.adapt_read(
        "ssdp_state",
        lambda: driver.ssdp_state(),
        server=server,
        driver=driver_family,
        source="driver.ssdp_state",
        allowlist=SSDP_ALLOWLIST,
        required=("present", "enabled"),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
