"""BIOS settings: a small vendor-neutral catalog, recommended profiles, Redfish reads and writes,
and the keystroke checklist for boards whose BIOS can only be changed on screen.

A *logical setting* ("vt_x", "c_states", ...) is what a profile talks about. Each one says how to
find it on a Redfish BMC (exact attribute names known from vendor registries, then a pattern on
the attribute or its registry display name) and where it is expected in an AMI Aptio setup screen
(Supermicro X9, which has no Redfish). Nothing here is trusted blindly:

- On Redfish, a setting that matches no attribute, or more than one, or a read-only one, is
  reported and left out of the change set. A target value is taken from the registry's allowed
  values when the BMC publishes a registry; without one it follows the style of the current value
  ("Enabled" or "Enable") and the plan says it was inferred.
- On Aptio, every menu path is "expected" until a person (or a recorded BIOS walk) confirms it on
  the screen; each checklist step says what the screen must show before moving on.

Nothing in this module writes anything except `apply_redfish`, which PATCHes the BIOS settings
object (the BMC applies it at the next reset). The hub's BIOS optimizer (services/kvm-hub/
bios_optimize.py) calls it only for a plan a person approved.
"""

import hashlib
import hmac
import json
import re

from ipmi import IpmiError

# --- the catalog ---------------------------------------------------------------------

ON_OFF = ("enabled", "disabled")
# Raw values per canonical value, in parallel "styles": index i of each list belongs together,
# so a BMC that says "Enable" gets "Disable" back, not "Disabled".
ON_OFF_RAW = {"enabled": ["Enabled", "Enable", "On", True], "disabled": ["Disabled", "Disable", "Off", False]}

SETTINGS = {
    "power_profile": {
        "label": "Power profile", "choices": ("performance", "balanced", "power_saving"), "order": 10,
        "about": "The firmware's overall power and performance policy.",
        "redfish": {
            "names": {"SysProfile": {"performance": ["PerfOptimized"], "balanced": ["PerfPerWattOptimizedDapc"],
                                     "power_saving": ["PerfPerWattOptimizedOs"]},
                      "PowerRegulator": {"performance": ["StaticHighPerf"], "balanced": ["DynamicPowerSavings"],
                                         "power_saving": ["StaticLowPower"]},
                      "OperatingModes_ChooseOperatingMode": {
                          "performance": ["MaximumPerformance"], "balanced": ["EfficiencyFavorPerformance"],
                          "power_saving": ["EfficiencyFavorPower"]}},
            "pattern": None},
        "aptio": {"path": ["Advanced", "CPU Configuration", "CPU Power Management Configuration"],
                  "item": "Power Technology",
                  "values": {"performance": "Custom", "balanced": "Energy Efficient",
                             "power_saving": "Energy Efficient"},
                  "note": "On Supermicro X9, Custom shows the EIST, Turbo, C1E and C-state items the next "
                          "steps set; Energy Efficient sets them itself."},
    },
    "hyperthreading": {
        "label": "Hyper-Threading", "choices": ON_OFF, "order": 20,
        "about": "Two hardware threads per core.",
        "redfish": {"names": {"LogicalProc": None, "ProcHyperthreading": None, "Processors_HyperThreading": None,
                              "HyperThreading": None, "Hyperthreading": None},
                    "pattern": r"hyper.?threading|logical.?processor"},
        "aptio": {"path": ["Advanced", "CPU Configuration"], "item": "Hyper-threading"},
    },
    "vt_x": {
        "label": "Intel VT-x (virtualization)", "choices": ON_OFF, "order": 30,
        "about": "Hardware virtualization for KVM, Hyper-V, ESXi and other hypervisors.",
        "redfish": {"names": {"ProcVirtualization": None, "Processors_IntelVirtualizationTechnology": None,
                              "IntelVirtualizationTechnology": None, "VMX": None, "VTx": None},
                    "pattern": r"virtuali[sz]ation.?technology|\bvt.?x\b|\bvmx\b", "exclude": r"direct|\bvt.?d\b"},
        "aptio": {"path": ["Advanced", "CPU Configuration"], "item": "Intel Virtualization Technology"},
    },
    "vt_d": {
        "label": "Intel VT-d (I/O virtualization)", "choices": ON_OFF, "order": 40,
        "about": "DMA remapping, needed to pass PCIe devices through to virtual machines.",
        "redfish": {"names": {"Processors_IntelVTForDirectedIO": None, "IntelVTForDirectedIO": None,
                              "IntelVtd": None, "VTd": None, "VTdSupport": None},
                    "pattern": r"vt.?d\b|directed.?i.?o"},
        "aptio": {"path": ["Advanced", "Chipset Configuration", "System Agent (SA) Configuration"],
                  "item": "VT-d"},
    },
    "execute_disable": {
        "label": "Execute Disable bit", "choices": ON_OFF, "order": 50,
        "about": "No-execute page protection; hypervisors and current kernels expect it.",
        "redfish": {"names": {"ProcExecuteDisable": None, "ExecuteDisableBit": None,
                              "Processors_ExecuteDisableBit": None},
                    "pattern": r"execute.?disable|\bxd\b|\bnx\b"},
        "aptio": {"path": ["Advanced", "CPU Configuration"], "item": "Execute Disable Bit Capability"},
    },
    "sriov": {
        "label": "SR-IOV", "choices": ON_OFF, "order": 60,
        "about": "Lets one NIC appear as several PCIe functions for virtual machines.",
        "redfish": {"names": {"SriovGlobalEnable": None, "Sriov": None, "SRIOVSupport": None,
                              "PCIe_SRIOVSupport": None},
                    "pattern": r"sr.?iov"},
        "aptio": {"path": ["Advanced", "PCIe/PCI/PnP Configuration"], "item": "SR-IOV Support"},
    },
    "turbo": {
        "label": "Turbo Boost", "choices": ON_OFF, "order": 70,
        "about": "Lets cores run above base clock while power and temperature allow.",
        "redfish": {"names": {"ProcTurboMode": None, "ProcTurbo": None, "Processors_TurboMode": None,
                              "TurboMode": None},
                    "pattern": r"turbo"},
        "aptio": {"path": ["Advanced", "CPU Configuration", "CPU Power Management Configuration"],
                  "item": "Turbo Mode"},
    },
    "eist": {
        "label": "Enhanced SpeedStep (EIST)", "choices": ON_OFF, "order": 80,
        "about": "Lowers clock and voltage when the CPU is lightly loaded.",
        "redfish": {"names": {"ProcEist": None, "EnhancedIntelSpeedStepTech": None,
                              "Processors_IntelSpeedStepTechnology": None, "EIST": None},
                    "pattern": r"speed.?step|\beist\b"},
        "aptio": {"path": ["Advanced", "CPU Configuration", "CPU Power Management Configuration"], "item": "EIST"},
    },
    "c_states": {
        "label": "CPU C-states", "choices": ON_OFF, "order": 90,
        "about": "Deep idle states; the largest idle power saving, at some wake-up latency.",
        "redfish": {"names": {"ProcCStates": None, "Processors_CStates": None, "CStates": None,
                              "MinProcIdlePower": {"enabled": ["C6"], "disabled": ["NoCStates"]}},
                    "pattern": r"\bc.?states?\b", "exclude": r"package|c1e"},
        "aptio": {"path": ["Advanced", "CPU Configuration", "CPU Power Management Configuration"],
                  "item": "CPU C6 Report"},
    },
    "c1e": {
        "label": "C1E (enhanced halt)", "choices": ON_OFF, "order": 100,
        "about": "Lower voltage in the shallowest idle state.",
        "redfish": {"names": {"ProcC1E": None, "Processors_C1EnhancedMode": None, "C1E": None,
                              "C1ESupport": None},
                    "pattern": r"\bc1e\b|c1.?enhanced"},
        "aptio": {"path": ["Advanced", "CPU Configuration", "CPU Power Management Configuration"],
                  "item": "C1E Support"},
    },
    "network_stack": {
        "label": "UEFI network stack", "choices": ON_OFF, "order": 110,
        "about": "The firmware's own network driver; UEFI PXE needs it.",
        "redfish": {"names": {"NetworkStack": None, "UefiNetworkStack": None},
                    "pattern": r"network.?stack"},
        "aptio": {"path": ["Advanced", "Network Stack"], "item": "Network Stack"},
    },
    "ipv4_pxe": {
        "label": "IPv4 PXE", "choices": ON_OFF, "order": 120,
        "about": "Network boot over IPv4 (the hub's netboot service).",
        "redfish": {"names": {"Ipv4PXESupport": None, "IPv4PXESupport": None, "Ipv4PxeSupport": None},
                    "pattern": r"ipv4.?pxe"},
        "aptio": {"path": ["Advanced", "Network Stack"], "item": "Ipv4 PXE Support"},
    },
    "pxe_oprom": {
        "label": "PXE option ROM policy", "choices": ("uefi", "legacy", "disabled"), "order": 130,
        "about": "Which network boot firmware runs: UEFI PXE, legacy PXE, or none.",
        "redfish": {"names": {"LaunchPXEOpROMPolicy": {"uefi": ["UEFIOnly", "UEFI only", "UEFI"],
                                                       "legacy": ["LegacyOnly", "Legacy only", "Legacy"],
                                                       "disabled": ["DoNotLaunch", "Do not launch", "Disabled"]}},
                    "pattern": None},
        "aptio": {"path": ["Advanced", "PCIe/PCI/PnP Configuration"], "item": "Launch PXE OpROM Policy",
                  "values": {"uefi": "UEFI only", "legacy": "Legacy only", "disabled": "Do not launch"}},
    },
    "console_redirection": {
        "label": "Serial console redirection (SOL)", "choices": ON_OFF, "order": 140,
        "about": "Shows BIOS setup and the boot loader on the BMC's serial-over-LAN console.",
        "redfish": {"names": {"ConsoleRedirection": None, "SerialConsoleRedirection": None}, "pattern": None},
        "aptio": {"path": ["Advanced", "Serial Port Console Redirection", "SOL Console Redirection Settings"],
                  "item": "Console Redirection"},
    },
}

PROFILES = {
    "virtualization": {
        "label": "Virtualization host",
        "about": "Run virtual machines: hardware virtualization and I/O passthrough on, all threads available.",
        "settings": [
            ("vt_x", "enabled", "required", "Hypervisors refuse to start hardware-accelerated guests without it."),
            ("vt_d", "enabled", "required", "PCIe passthrough and IOMMU isolation need it."),
            ("execute_disable", "enabled", "required", "Hypervisors and guests rely on no-execute pages."),
            ("hyperthreading", "enabled", "recommended", "More vCPUs per host for most workloads."),
            ("sriov", "enabled", "recommended", "NIC virtual functions for guests; ignored on boards without it."),
            ("turbo", "enabled", "recommended", "Faster guests while power and temperature allow."),
            ("power_profile", "performance", "recommended",
             "Steadier guest latency; costs idle power (choose balanced on a lightly used host)."),
        ],
    },
    "low_power": {
        "label": "Low power",
        "about": "Lowest idle power for a lightly used server, at some latency on wake-up.",
        "settings": [
            ("power_profile", "power_saving", "required", "Lets the firmware lower clocks and voltages."),
            ("eist", "enabled", "required", "Lower clock and voltage under light load."),
            ("c_states", "enabled", "required", "Deep idle states are the largest idle saving."),
            ("c1e", "enabled", "recommended", "A small further idle saving."),
        ],
    },
    "netboot": {
        "label": "Netboot-ready",
        "about": "Boot from the hub's netboot service: UEFI PXE ready, and BIOS and boot loader visible over SOL. "
                 "Boot order and boot mode are left alone: the hub uses a one-time boot override.",
        "settings": [
            ("network_stack", "enabled", "required", "UEFI PXE runs on the firmware's network stack."),
            ("ipv4_pxe", "enabled", "required", "The hub's netboot service answers IPv4 PXE."),
            ("pxe_oprom", "uefi", "recommended",
             "The X9 boots UEFI and the hub serves snponly.efi to UEFI clients; pick legacy only for a server "
             "that boots in legacy mode."),
            ("console_redirection", "enabled", "recommended",
             "Lets the hub and the agent see BIOS setup and GRUB over serial-over-LAN."),
        ],
    },
}

IMPORTANCE = ("required", "recommended")


def catalog():
    """The settings and profiles, for the BIOS page and the agent."""
    settings = {key: {"label": spec["label"], "choices": list(spec["choices"]), "about": spec["about"],
                      "aptio": {"path": spec["aptio"]["path"], "item": spec["aptio"]["item"]}}
                for key, spec in sorted(SETTINGS.items(), key=lambda item: item[1]["order"])}
    profiles = {key: {"label": profile["label"], "about": profile["about"],
                      "settings": [{"id": setting, "target": target, "importance": importance, "why": why}
                                   for setting, target, importance, why in profile["settings"]]}
                for key, profile in PROFILES.items()}
    return {"settings": settings, "profiles": profiles}


def validate_record(settings):
    """A recorded settings dict {id: canonical value}; unknown ids or values raise ValueError."""
    if not isinstance(settings, dict) or not settings:
        raise ValueError("settings must be an object of setting id -> value")
    if len(settings) > len(SETTINGS):
        raise ValueError("too many settings")
    clean = {}
    for key, value in settings.items():
        if key not in SETTINGS:
            raise ValueError(f"unknown setting {key!r}; known: {', '.join(sorted(SETTINGS))}")
        value = str(value).strip().lower() if value is not None else None
        if value not in SETTINGS[key]["choices"]:
            raise ValueError(f"{key} must be one of {', '.join(SETTINGS[key]['choices'])}")
        clean[key] = value
    return clean


# --- Redfish ---------------------------------------------------------------------------

REDACTED = "<redacted>"
# BIOS attribute naming is vendor-specific and inconsistent, so the boundary is deliberately
# conservative: a harmless serial-like setting may be hidden, but a credential-like one must not leak.
SENSITIVE_KEY_RE = re.compile(
    r"password|passwd|pwd|secret|token|credential|private|api[-_.]?key|auth|community|license|"
    r"certificate|ssh|encrypt|serial(?:[-_. ]?(?:number|num|no|id))?(?=$|[-_. ])|uuid|guid|"
    r"mac[-_.]?address|asset|key", re.I)
PRIVATE_MATERIAL_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\$2[aby]\$|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.|"
    r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$|^[0-9A-Fa-f]{32,}$")
BASE64ISH_RE = re.compile(r"^[A-Za-z0-9+/]{40,}={0,2}$")


def sensitive_attribute(name, value):
    """Whether a raw BIOS attribute looks secret or identifying enough to keep out of snapshots."""
    if SENSITIVE_KEY_RE.search(str(name)):
        return True
    if not isinstance(value, str):
        return False
    text = value.strip()
    if PRIVATE_MATERIAL_RE.search(text):
        return True
    # Long mixed-alphabet opaque strings are often tokens or encoded keys. Ordinary enum values are
    # far shorter, while erring toward hiding an opaque inventory string is the safe direction here.
    return bool(BASE64ISH_RE.fullmatch(text) and any(c.islower() for c in text)
                and any(c.isupper() for c in text) and any(c.isdigit() for c in text))


def redact_attributes(attributes):
    """A copy of a raw attribute map with sensitive-looking values replaced by REDACTED."""
    return {key: REDACTED if sensitive_attribute(key, value) else value
            for key, value in (attributes or {}).items()}


def redact_resolutions(found):
    """A presentation copy of redfish_current with sensitive-looking raw/canonical values hidden."""
    presented = json.loads(json.dumps(found or {}, default=str))
    for logical, resolution in presented.items():
        attribute = resolution.get("attribute") or logical
        fields = ("value", "raw", "pending", "pending_raw")
        if any(sensitive_attribute(attribute, resolution.get(field)) for field in fields):
            for field in fields:
                if field in resolution:
                    resolution[field] = REDACTED
    return presented


def redact_plan_item(item):
    """Redact sensitive raw presentation fields of one compare_targets item in place.

    Canonical catalog values remain useful and are not secret by construction; raw BMC values,
    pending values and inferred write payloads are the fields that may carry opaque machine data.
    """
    fields = ("raw", "pending", "pending_raw", "raw_target")
    attribute = item.get("attribute") or item.get("id")
    if item.get("sensitive_write_refused") or any(sensitive_attribute(attribute, item.get(field))
                                                  for field in fields):
        for field in fields:
            if field in item:
                item[field] = REDACTED
    return item


def redact_plan_change(change):
    """Redact sensitive raw endpoints of one stored plan change in place."""
    fields = ("raw_from", "raw_to")
    attribute = change.get("attribute") or change.get("id")
    if any(sensitive_attribute(attribute, change.get(field)) for field in fields):
        for field in fields:
            if field in change:
                change[field] = REDACTED
    return change


def sensitive_catalog_write(item, raw_target):
    """Whether writing this catalog item would use or overwrite sensitive-looking BIOS data."""
    attribute = item.get("attribute")
    if not attribute:
        return False
    return any(sensitive_attribute(attribute, value)
               for value in (item.get("raw"), item.get("pending_raw"), raw_target))


def attribute_fingerprints(attributes, key):
    """Keyed equality fingerprints for redacted values, without persisting the values themselves.

    The key is local to the optimizer process. The fingerprint exists only to detect drift in a
    redacted attribute; it is not a reversible representation and is never needed by the UI.
    """
    if not key:
        return {}
    if isinstance(key, str):
        key = key.encode()
    result = {}
    for name, value in (attributes or {}).items():
        if sensitive_attribute(name, value):
            encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
            result[name] = hmac.new(key, b"bios-attribute\0" + str(name).encode() + b"\0" + encoded,
                                    hashlib.sha256).hexdigest()[:32]
    return result


def _norm(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _link(value):
    link = value.get("@odata.id") if isinstance(value, dict) else None
    return link if isinstance(link, str) and link.startswith("/") else None


def attribute_registry(client, name):
    """The BIOS attribute registry's entries {AttributeName: entry}, or None if the BMC does not
    publish one that can be found. Best effort: a registry is help, not a requirement."""
    if not isinstance(name, str) or not name:
        return None
    base = name.split(".")[0].lower()
    try:
        for entry in client.members("/redfish/v1/Registries"):
            names = [str(entry.get(key) or "") for key in ("Registry", "Id")]
            if not any(n and (n.lower() == name.lower() or n.split(".")[0].lower() == base) for n in names):
                continue
            for location in entry.get("Location") or []:
                uri = location.get("Uri") if isinstance(location, dict) else None
                if isinstance(uri, str) and uri.startswith("/"):
                    registry = client.get(uri)
                    attributes = (registry.get("RegistryEntries") or {}).get("Attributes")
                    if isinstance(attributes, list):
                        return {item["AttributeName"]: item for item in attributes
                                if isinstance(item, dict) and isinstance(item.get("AttributeName"), str)}
    except (IpmiError, AttributeError, TypeError):
        return None
    return None


def read_redfish(client, registry=True):
    """The system's BIOS attributes, the settings object and its pending values, and the registry.

    Raises IpmiError("unsupported") when the BMC has no Bios resource."""
    system = client.system()
    bios_path = _link(system.get("Bios"))
    if not bios_path:
        raise IpmiError("this BMC's Redfish system has no Bios resource", "unsupported")
    # The base BIOS resource and its settings resource are separate Redfish GETs. A settings
    # If-Match protects the write boundary for the latter; it cannot make the two reads atomic.
    bios = client.get(bios_path)
    attributes = bios.get("Attributes")
    if not isinstance(attributes, dict):
        raise IpmiError("the BMC's Bios resource has no Attributes", "unsupported")
    settings = bios.get("@Redfish.Settings") if isinstance(bios.get("@Redfish.Settings"), dict) else {}
    settings_path = _link(settings.get("SettingsObject"))
    apply_times = [t for t in settings.get("SupportedApplyTimes") or [] if isinstance(t, str)]
    pending = {}
    settings_etag = None
    if settings_path:
        try:
            if hasattr(client, "get_with_headers"):
                future_resource, response_headers = client.get_with_headers(settings_path)
            else:  # small test doubles that model only the older client surface
                future_resource, response_headers = client.get(settings_path), {}
            future = future_resource.get("Attributes")
            tag = response_headers.get("etag") or future_resource.get("@odata.etag")
            settings_etag = tag if isinstance(tag, str) and tag else None
        except IpmiError as error:
            if error.kind != "unsupported":
                raise
            future = None
        if isinstance(future, dict):
            pending = {key: value for key, value in future.items() if attributes.get(key) != value}
    entries = attribute_registry(client, bios.get("AttributeRegistry")) if registry else None
    return {"system": _link(system), "bios_path": bios_path, "settings_path": settings_path,
            "settings_etag": settings_etag, "apply_times": apply_times, "bios_version": system.get("BiosVersion"),
            "attribute_registry": bios.get("AttributeRegistry"), "registry_entries": entries,
            "attributes": attributes, "pending": pending}


def _allowed(entry):
    """Allowed raw values (and display names) of a registry entry, or None."""
    if not isinstance(entry, dict):
        return None
    if entry.get("Type") == "Boolean":
        return [True, False]
    values = entry.get("Value")
    if not isinstance(values, list):
        return None
    return [(item.get("ValueName"), item.get("ValueDisplayName")) for item in values if isinstance(item, dict)]


def _value_map(spec, attribute):
    mapped = spec["redfish"]["names"].get(attribute)
    if mapped:
        return mapped
    if set(spec["choices"]) == set(ON_OFF):
        return ON_OFF_RAW
    return {choice: [choice] for choice in spec["choices"]}


def canonical(spec, attribute, raw, entry=None):
    """The canonical value of a raw attribute value, or None when it is not one we know."""
    display = None
    allowed = _allowed(entry)
    if allowed and allowed != [True, False]:
        for value_name, value_display in allowed:
            if value_name == raw:
                display = value_display
    for choice, candidates in _value_map(spec, attribute).items():
        for candidate in candidates:
            if _norm(candidate) == _norm(raw) or display is not None and _norm(candidate) == _norm(display):
                return choice
    return None


def target_raw(spec, attribute, target, current_raw, entry=None):
    """(raw value to write, how it was chosen) for a canonical target; (None, reason) if none fits."""
    candidates = _value_map(spec, attribute).get(target) or []
    allowed = _allowed(entry)
    if allowed:
        if allowed == [True, False]:
            booleans = [c for c in candidates if isinstance(c, bool)]
            return (booleans[0], "registry") if booleans else (None, "the registry allows only true/false")
        for candidate in candidates:
            for value_name, value_display in allowed:
                if _norm(candidate) in (_norm(value_name), _norm(value_display or "")):
                    return value_name, "registry"
        return None, "no allowed value in the BMC's registry matches " + target
    if isinstance(current_raw, bool):
        booleans = [c for c in candidates if isinstance(c, bool)]
        return (booleans[0], "inferred") if booleans else (None, "the current value is a boolean")
    # No registry: follow the style of the current value (Enabled/Enable/On).
    for values in _value_map(spec, attribute).values():
        for index, value in enumerate(values):
            if not isinstance(value, bool) and _norm(value) == _norm(current_raw) and index < len(candidates):
                if not isinstance(candidates[index], bool):
                    return candidates[index], "inferred"
    strings = [c for c in candidates if not isinstance(c, bool)]
    return (strings[0], "inferred") if strings else (None, "no string value for " + target)


def resolve(setting_id, attributes, registry=None):
    """Find one logical setting among a BMC's attributes.

    {"status": "found", "attribute", "raw", "value", "read_only"} or {"status": "missing"} or
    {"status": "ambiguous", "candidates": [...]}."""
    spec = SETTINGS[setting_id]
    names = [name for name in spec["redfish"]["names"] if name in attributes]
    if not names and spec["redfish"].get("pattern"):
        pattern = re.compile(spec["redfish"]["pattern"], re.I)
        exclude = re.compile(spec["redfish"]["exclude"], re.I) if spec["redfish"].get("exclude") else None
        for name in attributes:
            texts = [name, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)]
            entry = (registry or {}).get(name)
            if isinstance(entry, dict) and isinstance(entry.get("DisplayName"), str):
                texts.append(entry["DisplayName"])
            if any(pattern.search(text) for text in texts) and not (
                    exclude and any(exclude.search(text) for text in texts)):
                names.append(name)
    if not names:
        return {"status": "missing"}
    if len(names) > 1:
        return {"status": "ambiguous", "candidates": sorted(names)[:8]}
    name = names[0]
    entry = (registry or {}).get(name)
    raw = attributes[name]
    return {"status": "found", "attribute": name, "raw": raw, "value": canonical(spec, name, raw, entry),
            "read_only": bool(isinstance(entry, dict) and entry.get("ReadOnly")),
            "display": entry.get("DisplayName") if isinstance(entry, dict) else None}


def redfish_current(info):
    """{setting id: resolution} for every catalog setting, from read_redfish's result.

    When the BMC already holds a pending value for the attribute, the resolution carries it beside
    the current one as `pending_raw` and its canonical form as `pending`. Pending values are not
    evidence of what is in effect; they are what the next reset would apply."""
    pending = info.get("pending") or {}
    registry = info.get("registry_entries")
    found = {}
    for key in SETTINGS:
        resolution = resolve(key, info["attributes"], registry)
        attribute = resolution.get("attribute")
        if attribute in pending:
            raw = pending[attribute]
            resolution["pending_raw"] = raw
            resolution["pending"] = canonical(SETTINGS[key], attribute, raw,
                                              (registry or {}).get(attribute))
        found[key] = resolution
    return found


def apply_redfish(client, settings_path, changes, apply_times=(), if_match=None):
    """PATCH the BIOS settings object with {attribute: raw value}; the BMC applies it at the next
    reset. The PATCH is anchored with the settings-resource ETag that was reviewed and re-read; without
    one there is no safe compare-and-set boundary, so the write is refused. Returns what the BMC now
    holds as pending for those attributes."""
    if not settings_path:
        raise IpmiError("this BMC's Bios resource names no settings object (@Redfish.Settings); it cannot take "
                        "BIOS changes over Redfish", "unsupported")
    if not isinstance(changes, dict) or not changes:
        raise IpmiError("nothing to change", "invalid")
    if not isinstance(if_match, str) or not if_match:
        raise IpmiError("the BMC's BIOS settings resource exposed no ETag to anchor the approved write; "
                        "refusing an unconditional write", "conflict")
    body = {"Attributes": changes}
    if "OnReset" in apply_times:
        body["@Redfish.SettingsApplyTime"] = {"ApplyTime": "OnReset"}
    client.patch(settings_path, body, if_match=if_match)
    try:
        future = client.get(settings_path).get("Attributes")
    except IpmiError:
        future = None
    pending = {key: future.get(key) for key in changes} if isinstance(future, dict) else None
    return {"settings_path": settings_path, "sent": changes, "apply_time": body.get("@Redfish.SettingsApplyTime"),
            "pending": pending, "pending_all": dict(future) if isinstance(future, dict) else None}


# --- comparison --------------------------------------------------------------------------

def compare(profile_id, current, source):
    """compare_targets for a profile's settings."""
    if profile_id not in PROFILES:
        raise ValueError(f"unknown profile {profile_id!r}; known: {', '.join(PROFILES)}")
    return compare_targets(PROFILES[profile_id]["settings"], current, source)


def compare_targets(settings_list, current, source):
    """Compare current settings with targets: [(setting id, target, importance, why), ...].

    `current` is {setting id: {"status": "found"|"missing"|"ambiguous"|"recorded"|"not_recorded",
    "value": canonical or None, ...}}. Returns the plan's items, each with a status:
    ok (already right), change, unknown (value not read or not understood), unsupported (no such
    setting found), ambiguous (several attributes match), read_only."""
    items = []
    for setting_id, target, importance, why in settings_list:
        spec = SETTINGS[setting_id]
        found = current.get(setting_id) or {"status": "missing" if source == "redfish" else "not_recorded"}
        item = {"id": setting_id, "label": spec["label"], "target": target, "importance": importance, "why": why,
                "current": found.get("value"), "order": spec["order"]}
        for key in ("attribute", "raw", "pending", "pending_raw", "display", "candidates", "path", "item"):
            if found.get(key) is not None:
                item[key] = found[key]
        if found["status"] == "missing":
            item["status"] = "unsupported"
        elif found["status"] == "ambiguous":
            item["status"] = "ambiguous"
        elif found["status"] == "not_recorded":
            item["status"] = "unknown"
        elif found.get("read_only"):
            item["status"] = "read_only"
        elif found.get("value") is None:
            item["status"] = "unknown"
        elif found["value"] == target:
            item["status"] = "ok"
        else:
            item["status"] = "change"
        items.append(item)
    return items


def redfish_changes(items, info):
    """{attribute: raw target} for the items to change, and notes on any left out."""
    changes, notes = {}, []
    registry = info.get("registry_entries") or {}
    for item in items:
        sensitive_resolution = bool(item.get("attribute")) and any(
            sensitive_attribute(item["attribute"], item.get(field)) for field in ("raw", "pending_raw"))
        if sensitive_resolution:
            # Even when this item does not need a change, surface the unsafe catalog resolution;
            # when it does need one, the write is omitted below.
            item["sensitive_write_refused"] = True
        if item["status"] != "change":
            continue
        spec = SETTINGS[item["id"]]
        raw, how = target_raw(spec, item["attribute"], item["target"], item.get("raw"), registry.get(item["attribute"]))
        if raw is None:
            item["status"] = "unknown"
            notes.append(f"{item['label']}: {how}; left out")
            continue
        if sensitive_catalog_write(item, raw):
            # This optimizer is for performance/boot settings. A catalog match whose name, current
            # value or pending value looks credential-like is treated as a dangerous resolution, not
            # as a secret payload to persist or overwrite.
            item["status"] = "unknown"
            item["sensitive_write_refused"] = True
            notes.append(f"{item['label']}: the resolved BIOS attribute looks sensitive; left out")
            continue
        item["raw_target"] = raw
        item["raw_source"] = how
        changes[item["attribute"]] = raw
    return changes, notes


# --- the Aptio checklist ---------------------------------------------------------------

def _aptio(setting_id, record_paths=None):
    spec = SETTINGS[setting_id]["aptio"]
    confirmed = (record_paths or {}).get(setting_id)
    if isinstance(confirmed, dict) and confirmed.get("path"):
        return {"path": list(confirmed["path"]), "item": confirmed.get("item") or spec["item"],
                "values": spec.get("values"), "note": spec.get("note"), "confirmed": True}
    return {"path": spec["path"], "item": spec["item"], "values": spec.get("values"), "note": spec.get("note"),
            "confirmed": False}


def aptio_label(setting_id, value):
    values = SETTINGS[setting_id]["aptio"].get("values") or {}
    return values.get(value) or {"enabled": "Enabled", "disabled": "Disabled"}.get(value, value)


def checklist(items, server, battery_flagged=False, record_paths=None):
    """Steps a person follows in the BMC console (or serial-over-LAN) to make the changes: what to do,
    how to move through the menus, the serial_console key names where they are exact, and what the
    screen must show before the next step. Never run unattended."""
    steps = []

    def add(kind, text, how=None, keys=None, check=None, setting=None):
        steps.append({"n": len(steps) + 1, "kind": kind, "text": text, "how": how, "keys": keys, "check": check,
                      "setting": setting, "done": False, "done_by": None, "done_at": None, "note": None})

    if battery_flagged:
        add("precheck", "The BMC flags the CMOS battery (VBAT). Settings saved now may be lost at the next power "
            "loss, as the PXE OpROM change was on 2026-12-15. Replace the CR2032 cell first, or accept that the "
            "persistence check at the end may fail.")
    add("precheck", f"Make sure nobody needs {server} for the next 10 minutes: saving the changes restarts it. "
        "Open the BMC console (Console tab, or the BMC web UI's Remote Control > Console Redirection).")
    add("enter_setup", "Restart into BIOS setup: either ask the hub to set the next boot to BIOS setup "
        "(set_boot_device bios, then a power reset; both need approval), or reset the server and press Delete "
        "while the Supermicro logo shows.", how=["Delete during POST (over serial-over-LAN: ami-del)"],
        keys=["delete"], check="The Aptio Setup Utility opens on the Main tab and shows the BIOS version.")
    todo = sorted((item for item in items if item["status"] in ("change", "unknown")), key=lambda item: item["order"])
    for item in todo:
        where = _aptio(item["id"], record_paths)
        target = aptio_label(item["id"], item["target"])
        trail = " > ".join(where["path"] + [where["item"]])
        how = [f"← / → until the {where['path'][0]} tab is highlighted"]
        how += [f"↓ to '{menu}', Enter" for menu in where["path"][1:]]
        how += [f"↓ to '{where['item']}', Enter, ↑ / ↓ to '{target}', Enter", "Esc back to the tab"]
        if item["status"] == "change":
            current = aptio_label(item["id"], item["current"]) if item.get("current") else "?"
            text = f"{item['label']}: {trail}, from [{current}] to [{target}]."
        else:
            text = f"{item['label']} was not recorded: open {trail} and set it to [{target}] if it shows anything else."
        if not where["confirmed"]:
            text += " Path expected from the board's manual; confirm it on screen."
        if where["note"]:
            text += " " + where["note"]
        add("change", text, how=how, check=f"The screen shows {where['item']} [{target}].", setting=item["id"])
    add("save", "Save and restart: F4 (Save & Exit) on Supermicro's Aptio, then Enter on Yes. If F4 does nothing, "
        "use the Save & Exit tab > Save Changes and Reset.",
        how=["F4, then Enter on Yes (over serial-over-LAN: f4, or ami-f4 in VT100+ mode)"],
        keys=["f4", "enter"], check="The server restarts and POST begins.")
    add("verify", f"Check that the changes held: power {server} fully off from the BMC, wait 30 s, power it on, "
        "enter setup again, read each changed item, and record the values on the BIOS page (or let the agent "
        "record them). Then press Verify.",
        check="Every changed item shows its new value after a full power cycle.")
    return steps


# --- MCP tools -------------------------------------------------------------------------------
# The specs are built with server.py's tool() and the handlers are mixed into server.Hub. Plans and
# records live in the kvm-hub service (services/kvm-hub/bios_optimize.py), which sets `hub.bios`;
# without it (kvm-mcp over stdio) only the Redfish read and the profiles work.

def tool_specs(tool):
    profile = {"type": "string", "enum": list(PROFILES)}
    specs = [
        tool("bios_profiles", "BIOS profiles",
             "The recommended BIOS profiles (virtualization, low_power, netboot) and the settings catalog: each "
             "setting's choices and where it is expected in AMI Aptio setup screens.",
             required=(), per_target=False),
        tool("get_bios_settings", "Read BIOS settings",
             "A server's BIOS settings under the catalog's names: live from Redfish Bios attributes where the BMC "
             "has them (with any pending changes), otherwise the latest record of a walk through BIOS setup kept "
             "on the hub. raw=true adds the BMC's raw attributes.",
             {"raw": {"type": "boolean", "default": False}}),
        tool("preview_bios_plan", "Preview a BIOS change plan",
             "Compare a server's BIOS settings with a profile and show what would change, the warnings (CMOS "
             "battery, pending changes, fans) and, for boards without Redfish BIOS, the keystroke checklist. "
             "Changes nothing.",
             {"profile": profile}, required=("server", "profile")),
        tool("propose_bios_plan", "Propose a BIOS change plan",
             "Store a BIOS change plan for a profile and put it up for an admin's approval on the Hub page. Needs "
             "BIOS optimize mode, which an admin turns on. Changes nothing on the server: after approval a Redfish "
             "plan is written to the BMC's pending settings (applied at the next reset, which is a separate power "
             "action) and a checklist plan is followed by a person in BIOS setup. Change BIOS settings only "
             "through these plans: never type changes into BIOS setup with serial_console unless an admin approved "
             "a checklist plan and a person asks you to follow it.",
             {"profile": profile}, required=("server", "profile"), idempotent=False),
        tool("record_bios_settings", "Record BIOS settings",
             "Record BIOS settings you read on a server's setup screens (console_screenshot or serial_console), as "
             "{setting id: value} with ids and values from bios_profiles. The record is marked unreviewed until a "
             "person records the values on the BIOS page. Use it only for values you actually saw on screen.",
             {"settings": {"type": "object", "description": "setting id -> value, e.g. {\"vt_x\": \"enabled\"}"},
              "bios_version": {"type": "string", "maxLength": 64},
              "note": {"type": "string", "maxLength": 500}},
             required=("server", "settings"), level="control", idempotent=False),
        tool("apply_bios_plan", "Apply an approved BIOS plan",
             "Write an approved Redfish BIOS plan's changes to the BMC's pending BIOS settings (they take effect at "
             "the next reset). Refuses any plan an admin has not approved on the Hub page.",
             {"plan": {"type": "string", "maxLength": 40}}, required=("server", "plan"), level="full",
             destructive=True, idempotent=False),
    ]
    # Proposing writes a plan on the hub (never to a server), so it is not read-only.
    specs[3]["annotations"]["readOnlyHint"] = False
    return specs


def redfish_settings(driver, server, raw=False):
    """get_bios_settings without the hub's records: Redfish only."""
    client = getattr(driver, "redfish", None)
    if client is None:
        raise IpmiError(f"{server}'s BMC has no Redfish, so its BIOS settings can only be read on its setup screens; "
                        "the hub's BIOS page keeps records of them", "unsupported")
    info = read_redfish(client)
    result = {"server": server, "source": "redfish", "bios_version": info.get("bios_version"),
              "attribute_registry": info.get("attribute_registry"), "registry": info.get("registry_entries") is not None,
              "pending": redact_attributes(info.get("pending")), "settings": redact_resolutions(redfish_current(info))}
    if raw:
        result["attributes"] = dict(list(redact_attributes(info["attributes"]).items())[:400])
        result["redacted"] = any(value == REDACTED for value in result["attributes"].values())
    return result


class BiosTools:
    """Handlers for the tools above, mixed into server.Hub."""

    def _bios_optimizer(self):
        optimizer = getattr(self, "bios", None)
        if optimizer is None:
            raise IpmiError("BIOS plans and records are kept by the hub's kvm-hub service; use its /mcp or the hub "
                            "agent", "unavailable")
        return optimizer

    def _bios_call(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except IpmiError:
            raise
        except Exception as error:  # the optimizer's BiosError and ValueError, as a tool error
            if type(error).__name__ in ("BiosError", "ValueError"):
                raise IpmiError(str(error), "invalid") from error
            raise

    def tool_bios_profiles(self):
        return catalog()

    def tool_get_bios_settings(self, driver, server, raw=False):
        optimizer = getattr(self, "bios", None)
        if optimizer is None:
            return redfish_settings(driver, server, raw)
        return self._bios_call(optimizer.settings, server, driver=driver, raw=raw)

    def tool_preview_bios_plan(self, driver, server, profile):
        return self._bios_call(self._bios_optimizer().preview, server, profile, "agent", driver)

    def tool_propose_bios_plan(self, driver, server, profile):
        return self._bios_call(self._bios_optimizer().propose, server, profile, "agent", driver)

    def tool_record_bios_settings(self, driver, server, settings, bios_version=None, note=None):
        return self._bios_call(self._bios_optimizer().record, server, settings, "agent", "agent", bios_version, note)

    def tool_apply_bios_plan(self, driver, server, plan):
        return self._bios_call(self._bios_optimizer().apply, plan, server, driver)
