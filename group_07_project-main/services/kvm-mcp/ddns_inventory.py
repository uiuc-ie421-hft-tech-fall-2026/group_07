"""Read-only BMC Dynamic DNS inventory.

Two Supermicro/ATEN read surfaces publish the same four public facts: whether
dynamic DNS updates are enabled, the dynamic DNS server address, the BMC
hostname used in the update, and whether TSIG authentication is enabled. The
ATEN form can upload TSIG key files when configured through the BMC web UI, but
its read surface never publishes those files or their contents. This module
therefore models enablement only and never treats key material as inventory.

There is no write path here. Missing values stay null; conflicting sources are
reported as conflicts instead of being arbitrated by source order.
"""

import time
import xml.etree.ElementTree as ET

import read_adapter


OPERATION = "ddns_inventory"
ATEN_SOURCE = "aten-web-ddns-info"
SMC_SOURCE = "smcipmitool-x10cfg-ddns-list"


def _text(value):
    text = str(value or "").strip()
    if not text or text.lower() == "null":
        return None
    return text


def _bool_text(value):
    text = str(value or "").strip().lower()
    if text in ("1", "true", "yes", "on", "enable", "enabled"):
        return True
    if text in ("0", "false", "no", "off", "disable", "disabled"):
        return False
    return None


def parse_aten_ddns_info(text):
    """Parse the read-only ATEN `DDNS_INFO.XML` reply.

    The firmware page reads lowercase `enable`, `dns_server`, `hostname` and
    `enable_auth` attributes. Attribute names are folded to lowercase here only
    to tolerate firmware casing variation; no other XML content is copied. In
    particular, TSIG file names, key material and unknown vendor attributes are
    ignored even when a malicious or malformed reply contains them.
    """
    try:
        root = ET.fromstring(text or "")
    except (ET.ParseError, TypeError, ValueError) as error:
        raise ValueError("malformed DDNS_INFO XML") from error
    element = root if root.tag == "DDNS" else root.find(".//DDNS")
    if element is None:
        raise ValueError("DDNS_INFO XML has no DDNS element")
    attributes = {key.lower(): value for key, value in element.attrib.items()}
    return {
        "enabled": _bool_text(attributes.get("enable")),
        "server_ip": _text(attributes.get("dns_server")),
        "hostname": _text(attributes.get("hostname")),
        "tsig_authentication": _bool_text(attributes.get("enable_auth")),
        "source": ATEN_SOURCE,
    }


def parse_smc_ddns_list(text):
    """Parse Supermicro's read-only `ipmi oem x10cfg ddns list` output.

    The command is vendor-specific rather than a generic IPMI LAN parameter
    read. Its four lines are normalized without inferring absent trailing
    fields: truncated output leaves those values null. `0.0.0.0` is preserved
    as a reported address because firmware uses it as a real configured value,
    not as a missing-value marker.
    """
    result = {
        "enabled": None,
        "server_ip": None,
        "hostname": None,
        "tsig_authentication": None,
        "source": SMC_SOURCE,
    }
    seen = False
    labels = {
        "dynamic update state": "enabled",
        "dynamic dns server ip": "server_ip",
        "bmc host name": "hostname",
        "tsig authentication": "tsig_authentication",
    }
    for raw_line in (text or "").splitlines():
        key, separator, value = raw_line.partition(":")
        if not separator:
            continue
        field = labels.get(" ".join(key.strip().lower().split()))
        if field is None:
            continue
        seen = True
        if field in ("enabled", "tsig_authentication"):
            result[field] = _bool_text(value)
        else:
            result[field] = _text(value)
    if not seen:
        raise ValueError("output has no Dynamic DNS fields")
    return result


def _source(report):
    source = report.get("source")
    return source if isinstance(source, str) and source else "unknown-source"


def _append_unique(items, value):
    if value not in items:
        items.append(value)


def normalize(*reports):
    """Merge independent read reports while retaining per-field provenance.

    Equal values from multiple surfaces reinforce one another. Different
    non-null values never resolve by precedence: the field becomes null with
    `state: "conflict"`, and the safe conflicting observations are listed.
    Null means unpublished/missing in one report and is simply ignored when
    another report has actual data.
    """
    reports = [report for report in reports if isinstance(report, dict)]
    all_sources = []
    for report in reports:
        _append_unique(all_sources, _source(report))

    fields = (
        ("enabled", "update", "enabled", "update.enabled"),
        ("server_ip", "dns_server", "address", "dns_server.address"),
        ("hostname", "hostname", "value", "hostname.value"),
        ("tsig_authentication", "tsig", "authentication_enabled", "tsig.authentication_enabled"),
    )
    result = {"sources": all_sources, "conflict_count": 0, "conflicts": []}
    conflicts = []
    for input_key, section_name, value_key, dotted in fields:
        observations = []
        sources = []
        for report in reports:
            value = report.get(input_key)
            if value is None:
                continue
            source = _source(report)
            observations.append({"source": source, "value": value})
            _append_unique(sources, source)
        values = []
        for observation in observations:
            if observation["value"] not in values:
                values.append(observation["value"])
        if len(values) == 1:
            value = values[0]
            state = "reported"
        elif values:
            value = None
            state = "conflict"
            conflicts.append({"field": dotted, "observations": observations})
        else:
            value = None
            state = "unknown"
        section = {value_key: value, "state": state, "sources": sources}
        if section_name == "tsig":
            section["key_material_exposure"] = "not published"
        result[section_name] = section
    result["conflicts"] = conflicts
    result["conflict_count"] = len(conflicts)
    return result


DDNS_ALLOWLIST = {
    "update": {"enabled": True, "state": True, "sources": [True]},
    "dns_server": {"address": True, "state": True, "sources": [True]},
    "hostname": {"value": True, "state": True, "sources": [True]},
    "tsig": {
        "authentication_enabled": True,
        "state": True,
        "sources": [True],
        "key_material_exposure": True,
    },
    "sources": [True],
    "conflict_count": True,
    "conflicts": [{
        "field": True,
        "observations": [{"source": True, "value": True}],
    }],
}
REQUIRED = ("update.enabled",)


def adapt_ddns_inventory(read, *, server, driver, source, permitted=True, supported=True, clock=None):
    """Run one Dynamic DNS inventory read through the PAR02 redacting boundary."""
    return read_adapter.adapt_read(
        OPERATION,
        read,
        server=server,
        driver=driver,
        source=source,
        allowlist=DDNS_ALLOWLIST,
        required=REQUIRED,
        permitted=permitted,
        supported=supported,
        clock=clock or time.time,
    )


def read_ddns_inventory(driver, *, server, driver_family, permitted=True,
                        supported=None, clock=time.time):
    """Read a driver's normalized Dynamic DNS inventory through the PAR02 boundary.

    This is deliberately only the adapter boundary. Gateway registration and UI
    exposure are separate integration work, and no write method exists here.
    """
    if supported is None:
        supported = callable(getattr(driver, "ddns_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("ddns_inventory"))
    return adapt_ddns_inventory(
        lambda: driver.ddns_inventory(),
        server=server,
        driver=driver_family,
        source="driver.ddns_inventory",
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
