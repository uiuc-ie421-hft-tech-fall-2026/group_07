"""Focused network-inventory model for BMC LAN reads.

The model combines the IPv4-oriented `lan print` parser in ipmi.py, standard
`lan6 print` output when a BMC offers it, and the read-only ATEN network form
used by Supermicro X9/X10 firmware. Every source stays optional: unsupported or
truncated input leaves the affected values null instead of inventing them.
"""

from copy import deepcopy
import xml.etree.ElementTree as ET

import ipmi
import read_adapter


OPERATION = "network_inventory"
LAN_MODES = {0: "dedicated", 1: "shared (onboard LAN1)", 2: "failover"}


def _int(text, base=10):
    try:
        return int(str(text).strip(), base)
    except (TypeError, ValueError):
        return None


def _port(text, base=10):
    value = _int(text, base)
    return value if value is not None and 1 <= value <= 65535 else None


def _bool01(text):
    value = _int(text)
    if value in (0, 1):
        return bool(value)
    return None


def _text(value):
    value = str(value or "").strip()
    return value or None


def _elements(root, tag):
    if root.tag == tag:
        return [root]
    return root.findall(".//" + tag)


def _first(root, tag):
    items = _elements(root, tag)
    return items[0] if items else None


def _xml(text, name):
    try:
        return ET.fromstring(text or "")
    except (ET.ParseError, TypeError, ValueError) as error:
        raise ValueError(f"malformed {name} XML") from error


def _mode(code):
    return {"mode": LAN_MODES.get(code, f"unknown ({code})"), "code": code} if code is not None else {"mode": None, "code": None}


def _vlan(raw):
    text = _text(raw)
    if text is None or len(text) < 4:
        return {"enabled": None, "id": None, "priority": None}
    try:
        msb = int(text[:2], 16)
        lsb = int(text[2:4], 16)
    except ValueError:
        return {"enabled": None, "id": None, "priority": None}
    enabled = bool(msb & 0x80)
    vlan_id = ((msb & 0x0F) << 8) | lsb
    return {"enabled": enabled, "id": vlan_id if enabled else None, "priority": None}


def _speed_duplex(kind, connected, speed_code, duplex_code):
    if not connected:
        return None, None
    if kind == "mii":
        speed = {0: "10M", 1: "100M"}.get(speed_code)
        duplex = {0: "half", 1: "full"}.get(duplex_code)
    else:
        speed = {0: "10M", 2: "10M", 3: "100M", 4: "100M", 5: "100M",
                 6: "1G", 7: "1G", 8: "10G"}.get(speed_code)
        duplex = {2: "full", 4: "full", 5: "full", 7: "full", 8: "full"}.get(speed_code)
    return speed, duplex


def _link_endpoint(kind, present_in_mode, operstate, speed_code, duplex_code=None):
    operstate = _int(operstate)
    if present_in_mode is False:
        return {"status": "disabled", "speed": None, "duplex": None}
    if operstate == 1:
        speed, duplex = _speed_duplex(kind, True, _int(speed_code), _int(duplex_code))
        return {"status": "connected", "speed": speed, "duplex": duplex}
    if operstate == 0:
        return {"status": "disconnected", "speed": None, "duplex": None}
    return {"status": "unknown", "speed": None, "duplex": None}


def parse_aten_ipv6_config(text):
    """The read-only `CONFIG_IPV6.XML` ATEN reply as normalized IPv6 details."""
    root = _xml(text, "CONFIG_IPV6")
    autoconf = _first(root, "AUTOCONF")
    dhcpv6 = _first(root, "DHCPV6")
    dns = _first(root, "DNS_SERVER")
    mode = _int(dhcpv6.get("MODE")) if dhcpv6 is not None else None
    addresses = []
    for item in _elements(root, "BMC_IPV6"):
        address = _text(item.get("ADDR"))
        if address and not address.startswith("::/"):
            addresses.append(address)
    return {
        "autoconf": _bool01(autoconf.get("VALUE")) if autoconf is not None else None,
        "dhcpv6_mode": {0: "stateless", 1: "stateful"}.get(mode, f"unknown ({mode})" if mode is not None else None),
        "addresses": addresses,
        "dns_server": _text(dns.get("IP")) if dns is not None else None,
    }


def parse_aten_network_config(config_text, ipv6_text=None):
    """Parse the ATEN `CONFIG_INFO.XML` network form without copying unknown XML data.

    Only attributes the web page itself treats as public network inventory are selected.
    Unexpected XML content, including credential-shaped attributes, is ignored."""
    root = _xml(config_text, "CONFIG_INFO")
    config = _first(root, "CONFIG_INFO")
    if config is None:
        raise ValueError("CONFIG_INFO XML has no CONFIG_INFO element")
    lan = _first(config, "LAN")
    lan_if = _first(config, "LAN_IF")
    dns = _first(config, "DNS")
    hostname = _first(config, "HOSTNAME")
    duid = _first(config, "DHCP6C")
    link_info = _first(config, "LINK_INFO")

    dhcp = _bool01(lan.get("DHCP_EN")) if lan is not None else None
    mode_code = _int(lan_if.get("INTERFACE")) if lan_if is not None else None
    link = {"active_interface": None, "dedicated": None, "shared": None}
    if link_info is not None:
        active = _int(link_info.get("BOND0_PORT"))
        link["active_interface"] = {0: "dedicated", 1: "shared"}.get(
            active, f"unknown ({active})" if active is not None else None)
        known_mode = mode_code in (0, 1, 2)
        dedicated_present = mode_code in (0, 2) if known_mode else None
        shared_present = mode_code in (1, 2) if known_mode else None
        link["dedicated"] = _link_endpoint("mii", dedicated_present, link_info.get("MII_OPERSTATE"),
                                           link_info.get("MII_SPEED"), link_info.get("MII_DUPLEX"))
        link["shared"] = _link_endpoint("ncsi", shared_present, link_info.get("NCSI_OPERSTATE"),
                                        link_info.get("NCSI_SPEED_AND_DUPLEX"))

    ipv6 = parse_aten_ipv6_config(ipv6_text) if ipv6_text else {
        "autoconf": None, "dhcpv6_mode": None, "addresses": [], "dns_server": None,
    }
    ipv6["duid"] = _text(duid.get("DUID")) if duid is not None else None

    return {
        "hostname": _text(hostname.get("NAME")) if hostname is not None else None,
        "ipv4": {
            "address_source": {True: "DHCP Address", False: "Static Address"}.get(dhcp),
            "address": _text(lan.get("BMC_IP")) if lan is not None else None,
            "subnet_mask": _text(lan.get("BMC_NETMASK")) if lan is not None else None,
            "mac_address": _text(lan.get("BMC_MAC")) if lan is not None else None,
        },
        "gateways": {
            "default_ip": _text(lan.get("GATEWAY_IP")) if lan is not None else None,
            "default_mac": None,
            "backup_ip": None,
            "backup_mac": None,
        },
        "dns": {
            "ipv4_server": _text(dns.get("DNS_SERVER")) if dns is not None else None,
            "ipv6_server": ipv6.get("dns_server"),
            "domain_name": None,
        },
        "ipv6": ipv6,
        "vlan": _vlan(lan.get("VLAN_ID")) if lan is not None else {"enabled": None, "id": None, "priority": None},
        "lan_mode": _mode(mode_code),
        "link": link,
        "management_ports": {"rmcp": _port(lan.get("RMCP_PORT"), 16) if lan is not None else None},
        "sources": ["aten-web-config"],
    }


def _fill_missing(target, source, keys):
    for key in keys:
        if target.get(key) is None and source.get(key) is not None:
            target[key] = source[key]


def merge_network_inventory(base, *, ipv6=None, web=None, interface_mode=None):
    """Merge optional inventory sources without overwriting known values with unknowns."""
    result = deepcopy(base)
    if ipv6:
        result["ipv6"] = deepcopy(ipv6)
        if "ipmi-lan6-print" not in result.setdefault("sources", []):
            result["sources"].append("ipmi-lan6-print")
    if web:
        if result.get("hostname") is None:
            result["hostname"] = web.get("hostname")
        _fill_missing(result.setdefault("ipv4", {}), web.get("ipv4", {}),
                      ("address_source", "address", "subnet_mask", "mac_address"))
        _fill_missing(result.setdefault("gateways", {}), web.get("gateways", {}),
                      ("default_ip", "default_mac", "backup_ip", "backup_mac"))
        _fill_missing(result.setdefault("dns", {}), web.get("dns", {}),
                      ("ipv4_server", "ipv6_server", "domain_name"))
        if result.get("vlan", {}).get("enabled") is None:
            result["vlan"].update({key: value for key, value in web.get("vlan", {}).items() if value is not None})
        if result.get("management_ports", {}).get("rmcp") is None:
            result.setdefault("management_ports", {})["rmcp"] = web.get("management_ports", {}).get("rmcp")
        if result.get("lan_mode", {}).get("mode") is None:
            result["lan_mode"] = deepcopy(web.get("lan_mode", {"mode": None, "code": None}))
        for interface in ("dedicated", "shared"):
            current = result.setdefault("link", {}).get(interface)
            replacement = web.get("link", {}).get(interface)
            if replacement and (current is None or current.get("status") in (None, "unknown")):
                result["link"][interface] = deepcopy(replacement)
        if result.setdefault("link", {}).get("active_interface") is None:
            result["link"]["active_interface"] = web.get("link", {}).get("active_interface")
        if web.get("ipv6"):
            current = result.get("ipv6")
            if current is None:
                result["ipv6"] = deepcopy(web["ipv6"])
            else:
                for key, value in web["ipv6"].items():
                    if key == "addresses":
                        if not current.get("addresses") and value:
                            current["addresses"] = list(value)
                    elif current.get(key) is None and value is not None:
                        current[key] = deepcopy(value)
        for source in web.get("sources", []):
            if source not in result.setdefault("sources", []):
                result["sources"].append(source)
    if interface_mode and ("mode" in interface_mode or "code" in interface_mode):
        existing = result.get("lan_mode") or {}
        if existing.get("mode") and existing.get("mode") != interface_mode.get("mode"):
            result["lan_mode"] = {**interface_mode, "web_mode": existing.get("mode"), "web_code": existing.get("code")}
        else:
            result["lan_mode"] = dict(interface_mode)
    # The original get_bmc_network reply exposed a small flat IPv4 subset. When a
    # web-only or mixed source fills those values, preserve that compatibility shape
    # without replacing fields a client already received from ipmitool.
    for legacy_key, section, structured_key in (
            ("IP Address Source", "ipv4", "address_source"),
            ("IP Address", "ipv4", "address"),
            ("Subnet Mask", "ipv4", "subnet_mask"),
            ("MAC Address", "ipv4", "mac_address"),
            ("Default Gateway IP", "gateways", "default_ip")):
        value = result.get(section, {}).get(structured_key)
        if legacy_key not in result and isinstance(value, str) and value:
            result[legacy_key] = value
    return result


AUTH_ENABLE_ROLES = ("callback", "user", "operator", "admin", "oem")
LIST_FIELDS = {"Auth Type Enable", "Cipher Suite Priv Max"}
FIELD_ALLOWLIST = {key: ([True] if key in LIST_FIELDS else True) for key in ipmi.LAN_FIELDS}

NETWORK_ALLOWLIST = {
    "channel": True,
    "set_in_progress": True,
    "hostname": True,
    "ipv4": {"address_source": True, "address": True, "subnet_mask": True, "mac_address": True},
    "gateways": {"default_ip": True, "default_mac": True, "backup_ip": True, "backup_mac": True},
    "vlan": {"enabled": True, "id": True, "priority": True},
    "authentication": {
        "support": [True],
        "enable": {role: [True] for role in AUTH_ENABLE_ROLES},
    },
    "ipmi": {"rmcp_plus_cipher_suites": [True], "cipher_suite_privilege_max": True},
    "arp": {"control": True, "gratuitous_interval": True},
    "ip_header": True,
    "password_lockout": {"bad_password_threshold": True, "invalid_password_disable": True,
                          "attempt_count_reset_interval": True, "user_lockout_time": True},
    "dns": {"ipv4_server": True, "ipv6_server": True, "domain_name": True},
    "ipv6": {
        "support": {"ipv6_only": True, "ipv4_and_ipv6": True,
                    "ipv6_destination_addresses_for_lan_alerting": True},
        "addressing_enables": True,
        "status": {"static_address_max": True, "dynamic_address_max": True,
                   "dhcpv6_support": True, "slaac_support": True},
        "static_addresses": [{"index": True, "enabled": True, "address": True, "status": True}],
        "dynamic_addresses": [{"index": True, "source_type": True, "address": True, "status": True}],
        "static_routers": [{"index": True, "address": True, "prefix": True}],
        "dynamic_routers": [{"index": True, "address": True, "mac": True, "prefix": True}],
        "router_configuration": {"enable_static_router_address": True, "enable_dynamic_router_address": True},
        "autoconf": True,
        "dhcpv6_mode": True,
        "addresses": [True],
        "dns_server": True,
        "duid": True,
    },
    "lan_mode": {"mode": True, "code": True, "web_mode": True, "web_code": True},
    "link": {
        "active_interface": True,
        "dedicated": {"status": True, "speed": True, "duplex": True},
        "shared": {"status": True, "speed": True, "duplex": True},
    },
    "management_ports": {"rmcp": True},
    "sources": [True],
    "source_errors": {"aten_web_config": True},
    "fields": FIELD_ALLOWLIST,
}
REQUIRED = ("ipv4.address_source", "ipv4.address", "vlan.enabled")


def adapt_network_inventory(read, *, server, driver, source, permitted=True, supported=True, clock=None):
    """Run one network inventory read through the PAR02 redacting result boundary."""
    import time
    return read_adapter.adapt_read(
        OPERATION,
        read,
        server=server,
        driver=driver,
        source=source,
        allowlist=NETWORK_ALLOWLIST,
        required=REQUIRED,
        permitted=permitted,
        supported=supported,
        clock=clock or time.time,
    )
