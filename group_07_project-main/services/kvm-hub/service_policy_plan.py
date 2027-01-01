"""Offline isolated planning model for sensitive BMC service policies (ADM07).

Each sensitive service capability (directory providers, IP access lists,
service ports, dynamic DNS, SNMP, KCS control, SSDP, and vendor authentication
policy) is modeled as an independent, disabled-by-default plan.  One claim may
touch at most one capability.

This module is strictly offline and plan-only:
- ``execution_enabled`` is always ``False`` and no BMC write hooks exist.
- Input configuration snapshots and proposals are never mutated.
- Secrets (bind passwords, SNMP community strings, tokens, keys) are rejected
  and never serialized into plans.
- Unknown firmware enums, missing evidence, insufficient target authorization,
  loss of the last recoverable administration path, overlapping/contradictory
  access rules, unrecognized options, and security downgrades are all blocked
  with explicit machine-readable reasons.
"""

from __future__ import annotations

import copy
import ipaddress
import sys
from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent.parent / "kvm-mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

try:
    import targets as _bmc_targets
except Exception:  # pragma: no cover - fallback when imported standalone
    _bmc_targets = None

ACCESS_LEVELS = ("read", "control", "full")

SUPPORTED_FIRMWARE = frozenset((
    "supermicro_x9_aten",
    "supermicro_x10_aten",
    "redfish_standard",
    "dell_idrac",
))

SUPPORTED_CHANNELS = frozenset((
    "ipmi_lan",
    "redfish_https",
    "aten_https",
    "local_console",
))

SECRET_FIELD_NAMES = frozenset((
    "password",
    "bind_password",
    "shared_secret",
    "secret",
    "community",
    "snmp_community",
    "token",
    "api_key",
    "private_key",
    "credential",
    "credentials",
))

KNOWN_DIRECTORY_PROVIDERS = frozenset((
    "LDAP",
    "ActiveDirectory",
    "RADIUS",
    "TACACSplus",
    "OAuth2",
))

_KCS_PRIVILEGE_RANK = {
    "disabled": 0,
    "callback": 1,
    "user": 2,
    "operator": 3,
    "administrator": 4,
    "oem": 5,
}

_KCS_ACCESS_RANK = {
    "disabled": 0,
    "pre_boot_only": 1,
    "shared": 2,
    "always_available": 3,
}

CAPABILITY_CATALOG = {
    "directory_providers": {
        "title": "External directory authentication providers (LDAP/AD/RADIUS/TACACS+/OAuth2)",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x9_aten",
            "supermicro_x10_aten",
            "redfish_standard",
            "dell_idrac",
        ),
        "allowed_options": frozenset((
            "provider",
            "enabled",
            "require_tls",
            "fallback_local_auth",
        )),
        "rollback_boundary": (
            "Preserve a verified local administrator account and out-of-band console "
            "session; rollback disables only the targeted external provider without "
            "altering local accounts."
        ),
    },
    "access_lists": {
        "title": "Ordered IP access control rules",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x9_aten",
            "supermicro_x10_aten",
            "redfish_standard",
        ),
        "allowed_options": frozenset((
            "rules",
            "default_action",
        )),
        "rollback_boundary": (
            "Requires a second verified out-of-band or physical console recovery path "
            "before any rule edit; rollback restores the prior ordered rule table "
            "atomically."
        ),
    },
    "ports": {
        "title": "BMC service ports and transport redirect settings",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x9_aten",
            "supermicro_x10_aten",
            "redfish_standard",
            "dell_idrac",
        ),
        "allowed_options": frozenset((
            "https_enabled",
            "https_port",
            "http_enabled",
            "ssl_redirect",
            "ssh_enabled",
            "ikvm_port",
            "vmedia_port",
            "wsman_enabled",
        )),
        "rollback_boundary": (
            "Requires an independent IPMI LAN or local console recovery path; "
            "rollback restores prior port bindings and TLS redirect state."
        ),
    },
    "dynamic_dns": {
        "title": "Dynamic DNS registration policy",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x10_aten",
            "redfish_standard",
        ),
        "allowed_options": frozenset((
            "enabled",
            "require_tsig_or_tls",
        )),
        "rollback_boundary": (
            "Disable Dynamic DNS registration and verify static management endpoint "
            "reachability remains unchanged."
        ),
    },
    "snmp": {
        "title": "SNMP monitoring service policy",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x9_aten",
            "supermicro_x10_aten",
            "redfish_standard",
            "dell_idrac",
        ),
        "allowed_options": frozenset((
            "enabled",
            "version",
            "v3_auth_priv_only",
        )),
        "rollback_boundary": (
            "Disable SNMP protocol listener or revert to SNMPv3 authPriv-only state "
            "without touching core IPMI/Redfish management."
        ),
    },
    "kcs": {
        "title": "Host KCS system-interface control",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x10_aten",
        ),
        "allowed_options": frozenset((
            "volatile_access_mode",
            "nonvolatile_access_mode",
            "privilege_limit",
            "vendor_disable_kcs",
        )),
        "rollback_boundary": (
            "Volatile and non-volatile KCS channel access stay independent; rollback "
            "requires an out-of-band IPMI/Redfish session and never relies solely on "
            "host-side KCS."
        ),
    },
    "ssdp": {
        "title": "SSDP multicast discovery policy",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x10_aten",
            "redfish_standard",
            "dell_idrac",
        ),
        "allowed_options": frozenset((
            "enabled",
            "port",
            "notify_ttl",
            "multicast_interval_s",
            "ipv6_scope",
        )),
        "rollback_boundary": (
            "Toggle SSDP discovery off via ManagerNetworkProtocol without affecting "
            "authenticated HTTPS/Redfish sessions."
        ),
    },
    "vendor_auth_policy": {
        "title": "Vendor authentication and cipher-suite hardening policy",
        "required_access": "full",
        "coverage_decision": "defer_write",
        "supported_firmware": (
            "supermicro_x9_aten",
            "supermicro_x10_aten",
        ),
        "allowed_options": frozenset((
            "smc_rakp_enabled",
            "require_rmcp_plus",
            "min_cipher_suite",
            "lockout_threshold",
            "lockout_window_s",
        )),
        "rollback_boundary": (
            "Requires verified local console recovery before tightening lockout or "
            "cipher policies; rollback restores prior IPMI cipher and lockout values."
        ),
    },
}


def list_capability_catalog() -> dict:
    """Return a JSON-serializable copy of the isolated capability catalog."""
    out = {}
    for name, spec in CAPABILITY_CATALOG.items():
        out[name] = {
            "title": spec["title"],
            "required_access": spec["required_access"],
            "coverage_decision": spec["coverage_decision"],
            "execution_enabled": False,
            "supported_firmware": list(spec["supported_firmware"]),
            "allowed_options": sorted(spec["allowed_options"]),
            "rollback_boundary": spec["rollback_boundary"],
        }
    return out


def _target_allows(target: dict | None, required_level: str) -> bool:
    if not isinstance(target, dict):
        return False
    access = target.get("access")
    if access not in ACCESS_LEVELS:
        return False
    if _bmc_targets is not None:
        return bool(_bmc_targets.allows(target, required_level))
    return ACCESS_LEVELS.index(access) >= ACCESS_LEVELS.index(required_level)


def _contains_secret_key(obj, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_text = str(key).strip().lower()
            path = f"{prefix}.{key}" if prefix else str(key)
            if key_text in SECRET_FIELD_NAMES:
                found.append(path)
            else:
                found.extend(_contains_secret_key(value, path))
    elif isinstance(obj, list):
        for index, item in enumerate(obj):
            found.extend(_contains_secret_key(item, f"{prefix}[{index}]"))
    return found


def _parse_network(cidr: str):
    try:
        return ipaddress.ip_network(cidr, strict=False)
    except (TypeError, ValueError):
        return None


def _check_access_list_rules(rules, default_action, local_recovery, reasons):
    if not isinstance(rules, list):
        reasons.append({
            "code": "invalid_rule",
            "detail": "access_lists rules must be an ordered list",
        })
        return
    if default_action is not None and default_action not in ("allow", "deny"):
        reasons.append({
            "code": "unrecognized_option",
            "detail": f"default_action {default_action!r} must be 'allow' or 'deny'",
        })

    seen_orders: set[int] = set()
    parsed_rules = []
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            reasons.append({
                "code": "invalid_rule",
                "detail": f"rule at index {idx} must be a mapping",
            })
            continue
        order = rule.get("order")
        action = rule.get("action")
        cidr = rule.get("cidr")
        if not isinstance(order, int) or isinstance(order, bool) or order < 1:
            reasons.append({
                "code": "invalid_rule",
                "detail": f"rule at index {idx} has invalid order {order!r}",
            })
            continue
        if order in seen_orders:
            reasons.append({
                "code": "overlapping_or_contradictory_rules",
                "detail": f"duplicate rule order {order}",
            })
            continue
        seen_orders.add(order)
        if action not in ("allow", "deny"):
            reasons.append({
                "code": "invalid_rule",
                "detail": f"rule order {order} has unrecognized action {action!r}",
            })
            continue
        net = _parse_network(cidr)
        if net is None:
            reasons.append({
                "code": "invalid_rule",
                "detail": f"rule order {order} has invalid CIDR {cidr!r}",
            })
            continue
        parsed_rules.append((order, action, net))

    parsed_rules.sort(key=lambda item: item[0])

    # Detect overlapping or contradictory rules in order.
    for i, (ord_a, act_a, net_a) in enumerate(parsed_rules):
        for ord_b, act_b, net_b in parsed_rules[i + 1:]:
            if net_a.version != net_b.version:
                continue
            if net_a.overlaps(net_b):
                if act_a != act_b or net_b.subnet_of(net_a):
                    reasons.append({
                        "code": "overlapping_or_contradictory_rules",
                        "detail": (
                            f"rule order {ord_a} ({act_a} {net_a}) overlaps or "
                            f"contradicts rule order {ord_b} ({act_b} {net_b})"
                        ),
                    })

    # Ensure the final recoverable administration subnet is not blocked.
    admin_ip_text = (local_recovery or {}).get("admin_source_ip")
    if isinstance(admin_ip_text, str) and admin_ip_text.strip():
        try:
            admin_addr = ipaddress.ip_address(admin_ip_text.strip())
        except ValueError:
            admin_addr = None
        if admin_addr is not None:
            matched_action = None
            for _, action, net in parsed_rules:
                if net.version == admin_addr.version and admin_addr in net:
                    matched_action = action
                    break
            effective = matched_action if matched_action is not None else (default_action or "deny")
            if effective != "allow":
                reasons.append({
                    "code": "loss_of_last_admin_path",
                    "detail": (
                        f"proposed access list denies recovery admin source {admin_addr}"
                    ),
                })


def _check_capability_rules(capability: str, current: dict, settings: dict,
                            local_recovery: dict, evidence: dict, reasons: list):
    if capability == "directory_providers":
        provider = settings.get("provider")
        if provider is not None and provider not in KNOWN_DIRECTORY_PROVIDERS:
            reasons.append({
                "code": "unrecognized_option",
                "detail": f"unrecognized directory provider {provider!r}",
            })
        # Check PAR08 understood flag in evidence when provider is named.
        if provider is not None:
            ev_providers = (evidence or {}).get("providers") or []
            matching = [p for p in ev_providers if isinstance(p, dict) and p.get("provider") == provider]
            if matching and any(not p.get("understood", False) for p in matching):
                reasons.append({
                    "code": "insufficient_evidence",
                    "detail": f"provider {provider!r} is marked understood=false in inventory evidence",
                })
        if settings.get("require_tls") is False:
            reasons.append({
                "code": "weaker_security",
                "detail": "disabling TLS for external directory authentication is rejected",
            })
        if settings.get("fallback_local_auth") is False:
            reasons.append({
                "code": "loss_of_last_admin_path",
                "detail": "disabling local fallback authentication risks losing the last admin path",
            })
        if (settings.get("enabled") is False
                and not (local_recovery or {}).get("local_admin_present")
                and current.get("fallback_local_auth") is not True):
            reasons.append({
                "code": "loss_of_last_admin_path",
                "detail": "cannot disable directory provider without verified local administrator account",
            })

    elif capability == "access_lists":
        rules = settings.get("rules", current.get("rules", []))
        default_action = settings.get("default_action", current.get("default_action", "deny"))
        _check_access_list_rules(rules, default_action, local_recovery, reasons)
        if default_action == "allow" and current.get("default_action") == "deny":
            reasons.append({
                "code": "weaker_security",
                "detail": "changing access list default_action from deny to allow weakens security",
            })

    elif capability == "ports":
        if settings.get("http_enabled") is True:
            reasons.append({
                "code": "weaker_security",
                "detail": "enabling cleartext HTTP management weakens transport protection",
            })
        if settings.get("ssl_redirect") is False and current.get("ssl_redirect", True) is True:
            reasons.append({
                "code": "weaker_security",
                "detail": "disabling SSL redirect weakens transport protection",
            })
        if settings.get("wsman_enabled") is True and current.get("wsman_enabled") is not True:
            reasons.append({
                "code": "weaker_security",
                "detail": "enabling WSMAN expands unverified management attack surface",
            })
        for port_key in ("https_port", "ikvm_port", "vmedia_port"):
            if port_key in settings:
                port = settings[port_key]
                if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
                    reasons.append({
                        "code": "unrecognized_option",
                        "detail": f"{port_key} must be a TCP port in 1..65535",
                    })
        https_after = settings.get("https_enabled", current.get("https_enabled", True))
        ssh_after = settings.get("ssh_enabled", current.get("ssh_enabled", False))
        has_alt = bool((local_recovery or {}).get("alternative_management_channel"))
        if https_after is False and not ssh_after and not has_alt:
            reasons.append({
                "code": "loss_of_last_admin_path",
                "detail": "disabling HTTPS without a verified alternative management channel removes the last admin path",
            })

    elif capability == "dynamic_dns":
        if settings.get("enabled") is True and settings.get("require_tsig_or_tls") is not True:
            reasons.append({
                "code": "weaker_security",
                "detail": "enabling Dynamic DNS without TSIG/TLS authentication weakens security",
            })

    elif capability == "snmp":
        version = settings.get("version", current.get("version"))
        if version is not None and version not in ("v1", "v2c", "v3"):
            reasons.append({
                "code": "unrecognized_option",
                "detail": f"unrecognized SNMP version {version!r}",
            })
        if version in ("v1", "v2c"):
            reasons.append({
                "code": "weaker_security",
                "detail": f"SNMP {version} lacks authenticated encryption and is rejected",
            })
        if settings.get("v3_auth_priv_only") is False:
            reasons.append({
                "code": "weaker_security",
                "detail": "SNMPv3 without authPriv weakens security",
            })

    elif capability == "kcs":
        for mode_key in ("volatile_access_mode", "nonvolatile_access_mode"):
            if mode_key in settings:
                mode = settings[mode_key]
                if mode not in _KCS_ACCESS_RANK:
                    reasons.append({
                        "code": "unrecognized_option",
                        "detail": f"unrecognized KCS {mode_key} {mode!r}",
                    })
                else:
                    cur_mode = current.get(mode_key)
                    if cur_mode in _KCS_ACCESS_RANK and _KCS_ACCESS_RANK[mode] > _KCS_ACCESS_RANK[cur_mode]:
                        reasons.append({
                            "code": "weaker_security",
                            "detail": f"expanding KCS {mode_key} from {cur_mode!r} to {mode!r} weakens host isolation",
                        })
        if "privilege_limit" in settings:
            priv = settings["privilege_limit"]
            if priv not in _KCS_PRIVILEGE_RANK:
                reasons.append({
                    "code": "unrecognized_option",
                    "detail": f"unrecognized KCS privilege_limit {priv!r}",
                })
            else:
                cur_priv = current.get("privilege_limit")
                if cur_priv in _KCS_PRIVILEGE_RANK and _KCS_PRIVILEGE_RANK[priv] > _KCS_PRIVILEGE_RANK[cur_priv]:
                    reasons.append({
                        "code": "weaker_security",
                        "detail": f"raising KCS privilege_limit from {cur_priv!r} to {priv!r} weakens host isolation",
                    })
        if (settings.get("vendor_disable_kcs") is True
                and (local_recovery or {}).get("recovery_path") == "host_kcs"):
            reasons.append({
                "code": "loss_of_last_admin_path",
                "detail": "disabling KCS while host_kcs is the only recovery path is blocked",
            })

    elif capability == "ssdp":
        if settings.get("enabled") is True and current.get("enabled") is not True:
            reasons.append({
                "code": "weaker_security",
                "detail": "enabling SSDP multicast discovery expands unauthenticated network exposure",
            })
        if "ipv6_scope" in settings and settings["ipv6_scope"] not in ("link", "site", "organization"):
            reasons.append({
                "code": "unrecognized_option",
                "detail": f"unrecognized SSDP ipv6_scope {settings['ipv6_scope']!r}",
            })
        if "port" in settings:
            port = settings["port"]
            if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
                reasons.append({
                    "code": "unrecognized_option",
                    "detail": "SSDP port must be in 1..65535",
                })

    elif capability == "vendor_auth_policy":
        if settings.get("smc_rakp_enabled") is False and current.get("smc_rakp_enabled") is True:
            reasons.append({
                "code": "weaker_security",
                "detail": "disabling SMC RAKP weakens IPMI authentication protection",
            })
        if settings.get("require_rmcp_plus") is False:
            reasons.append({
                "code": "weaker_security",
                "detail": "disabling RMCP+ requirement weakens IPMI transport security",
            })
        if "min_cipher_suite" in settings:
            suite = settings["min_cipher_suite"]
            if not isinstance(suite, int) or isinstance(suite, bool) or suite < 0:
                reasons.append({
                    "code": "unrecognized_option",
                    "detail": f"invalid min_cipher_suite {suite!r}",
                })
            else:
                cur_suite = current.get("min_cipher_suite", 17)
                if suite < 17 or (isinstance(cur_suite, int) and suite < cur_suite):
                    reasons.append({
                        "code": "weaker_security",
                        "detail": f"lowering min_cipher_suite to {suite} weakens cryptographic protection",
                    })
        if "lockout_threshold" in settings:
            threshold = settings["lockout_threshold"]
            if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 0:
                reasons.append({
                    "code": "unrecognized_option",
                    "detail": f"invalid lockout_threshold {threshold!r}",
                })
            elif threshold == 0:
                reasons.append({
                    "code": "weaker_security",
                    "detail": "lockout_threshold=0 disables brute-force lockout protection",
                })


def build_service_policy_plan(
    *,
    target: dict,
    firmware: str,
    management_channel: str,
    local_recovery: dict,
    current_config: dict,
    proposal: dict,
    evidence: dict | None = None,
) -> dict:
    """Build an isolated, disabled-by-default plan for one sensitive service policy.

    Input dicts are never mutated.  Returns a JSON-serializable plan envelope
    whose ``execution_enabled`` is always ``False``.
    """
    # Snapshot inputs immediately so nothing below can mutate caller state.
    current_snap = copy.deepcopy(current_config) if isinstance(current_config, dict) else {}
    proposal_snap = copy.deepcopy(proposal) if isinstance(proposal, dict) else {}
    recovery_snap = copy.deepcopy(local_recovery) if isinstance(local_recovery, dict) else {}
    evidence_snap = copy.deepcopy(evidence) if isinstance(evidence, dict) else {}

    reasons: list[dict] = []
    unavailable = False

    # 1. Enforce single-capability isolation per claim.
    capability = proposal_snap.get("capability")
    extra_caps = proposal_snap.get("capabilities")
    if isinstance(extra_caps, list) and len(extra_caps) > 1:
        reasons.append({
            "code": "multiple_capabilities",
            "detail": f"one capability per claim; received {extra_caps!r}",
        })
        capability = None
    elif not isinstance(capability, str) or capability not in CAPABILITY_CATALOG:
        reasons.append({
            "code": "unknown_capability",
            "detail": f"unrecognized capability {capability!r}",
        })
        capability = None

    spec = CAPABILITY_CATALOG.get(capability) if capability else None

    # 2. Firmware support check: unknown firmware remains unsupported.
    firmware_known = isinstance(firmware, str) and firmware in SUPPORTED_FIRMWARE
    firmware_supported = False
    if not firmware_known:
        reasons.append({
            "code": "unsupported_firmware",
            "detail": f"firmware {firmware!r} is unrecognized and remains unsupported",
        })
    elif spec is not None:
        firmware_supported = firmware in spec["supported_firmware"]
        if not firmware_supported:
            unavailable = True
            reasons.append({
                "code": "capability_unsupported_on_firmware",
                "detail": f"capability {capability!r} is unavailable on firmware {firmware!r}",
            })

    # 3. Verified authorization via targets.allows(..., "full").
    required_access = spec["required_access"] if spec else "full"
    authorization_ok = _target_allows(target, required_access)
    if not authorization_ok:
        reasons.append({
            "code": "insufficient_authorization",
            "detail": f"target access must allow {required_access!r}",
        })

    # 4. Supported management channel check.
    channel_ok = isinstance(management_channel, str) and management_channel in SUPPORTED_CHANNELS
    if not channel_ok:
        reasons.append({
            "code": "unsupported_management_channel",
            "detail": f"management_channel {management_channel!r} is not supported",
        })

    # 5. Working local recovery prerequisite.
    local_recovery_ok = (
        recovery_snap.get("local_admin_present") is True
        and isinstance(recovery_snap.get("recovery_path"), str)
        and bool(recovery_snap["recovery_path"].strip())
        and recovery_snap.get("verified") is True
    )
    if not local_recovery_ok:
        reasons.append({
            "code": "missing_local_recovery",
            "detail": "verified local administrator account and recovery path are required",
        })

    # 6. Sufficient read-inventory evidence (defaults unavailable without evidence).
    evidence_ok = bool(evidence_snap.get("present")) and evidence_snap.get("status", "ok") == "ok"
    if not evidence_ok:
        unavailable = True
        reasons.append({
            "code": "insufficient_evidence",
            "detail": "verified PAR08/inventory snapshot evidence is required before planning",
        })

    # 7. Reject any secret material anywhere in the proposal.
    secret_paths = _contains_secret_key(proposal_snap)
    if secret_paths:
        reasons.append({
            "code": "secret_material_forbidden",
            "detail": f"secret fields are forbidden in policy plans: {', '.join(secret_paths)}",
        })

    # 8. Validate settings keys against capability allowlist and domain invariants.
    settings = proposal_snap.get("settings")
    if not isinstance(settings, dict) or not settings:
        reasons.append({
            "code": "empty_proposal",
            "detail": "proposal.settings must be a non-empty mapping",
        })
        settings = {}

    current_section = current_snap.get(capability, {}) if capability else {}
    if not isinstance(current_section, dict):
        current_section = {}

    if spec is not None and settings:
        unknown_keys = sorted(k for k in settings if k not in spec["allowed_options"])
        for key in unknown_keys:
            reasons.append({
                "code": "unrecognized_option",
                "detail": f"option {key!r} is not recognized for capability {capability!r}",
            })
        if not secret_paths:
            _check_capability_rules(
                capability,
                current_section,
                settings,
                recovery_snap,
                evidence_snap,
                reasons,
            )

    # Compute sanitized diff (strip any secret keys defensively).
    safe_before = {
        k: v for k, v in current_section.items()
        if str(k).strip().lower() not in SECRET_FIELD_NAMES
    }
    safe_proposed = {
        k: v for k, v in settings.items()
        if str(k).strip().lower() not in SECRET_FIELD_NAMES
    }
    changed_fields = sorted(
        k for k in safe_proposed if safe_before.get(k) != safe_proposed.get(k)
    )

    if not reasons:
        status = "planned_disabled"
    elif unavailable and all(
        r["code"] in ("capability_unsupported_on_firmware", "insufficient_evidence")
        for r in reasons
    ):
        status = "unavailable"
    else:
        status = "blocked"

    return {
        "status": status,
        "mode": "plan_only",
        "execution_enabled": False,
        "capability": capability,
        "firmware": firmware,
        "coverage_decision": spec["coverage_decision"] if spec else "defer_write",
        "rollback_boundary": spec["rollback_boundary"] if spec else None,
        "prerequisites": {
            "authorization_ok": authorization_ok,
            "local_recovery_ok": local_recovery_ok,
            "management_channel_ok": channel_ok,
            "evidence_sufficient": evidence_ok,
            "firmware_supported": firmware_supported,
        },
        "blocked_reasons": reasons,
        "diff": {
            "before": safe_before,
            "proposed": safe_proposed,
            "changed_fields": changed_fields,
        },
    }
