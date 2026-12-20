"""Read-only external identity and access-policy inventory.

Models which external authentication providers a BMC is configured to use
(LDAP, ActiveDirectory, RADIUS, TACACS+), SNMP and dynamic-DNS enablement, and
the ordering of any published IP access rules. The model carries provider type,
enabled state and rule order only: bind credentials, shared secrets, server
certificates and account details never enter it — the recursive allowlist is
the second line of that boundary.

An unrecognized provider object is never reported as disabled: it surfaces as
`understood: false` with no enablement claim. A board with no external-identity
surface at all is `unsupported`, never "everything off".
"""

import time

from ipmi import IpmiError
import read_adapter


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _bool(value):
    return value if isinstance(value, bool) else None


def _enabled(section):
    """NetworkProtocol sections use ProtocolEnabled; provider objects ServiceEnabled."""
    if not section:
        return None
    if "ProtocolEnabled" in section:
        return _bool(section.get("ProtocolEnabled"))
    return _bool(section.get("ServiceEnabled"))


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


KNOWN_PROVIDERS = ("LDAP", "ActiveDirectory", "RADIUS", "TACACSplus", "TACACS+", "OAuth2")
PROVIDER_TYPE = {"TACACS+": "TACACSplus"}


def normalize_provider(name, section, source):
    """One external provider object. Unknown providers carry no enablement claim."""
    section = _obj(section)
    provider_type = PROVIDER_TYPE.get(name, name)
    known = name in KNOWN_PROVIDERS
    entry = {
        "provider": provider_type,
        "understood": known,
        "enabled": _bool(section.get("ServiceEnabled")) if known else None,
        "source": source,
    }
    addresses = [item for item in (_text(v) for v in _items(section.get("ServiceAddresses"))) if item]
    if known:
        # Counts only: the addresses themselves are network configuration, not policy shape.
        entry["server_count"] = len(addresses) if addresses else 0
    return entry


def normalize_rule(rule, index, source):
    rule = _obj(rule)
    action = _text(rule.get("Action")) or _text(rule.get("RuleType"))
    return {
        "order": _number(rule.get("Order")) if _number(rule.get("Order")) is not None else index,
        "action": action.lower() if action else None,
        "address_family": _text(rule.get("AddressFamily")) or _text(rule.get("Family")),
        "source": source,
    }


def normalize(account_service, network_protocol, additional_providers=()):
    """Normalize the AccountService and ManagerNetworkProtocol resources."""
    providers = []
    rules = []
    source = _text(_obj(account_service).get("@odata.id")) or "AccountService"
    for name, section in sorted(_obj(account_service).items()):
        if not isinstance(section, dict) or "ServiceEnabled" not in section and "ServiceAddresses" not in section:
            continue
        providers.append(normalize_provider(name, section, source))
    for member in additional_providers:
        member = _obj(member)
        member_source = _text(member.get("@odata.id")) or source
        name = (_text(member.get("AccountProviderType")) or _text(member.get("AuthenticationType"))
                or _text(member.get("Id")) or "ExternalAccountProvider")
        providers.append(normalize_provider(name, member, member_source))
    # Ordered IP access rules, when a vendor publishes them; order survives normalization.
    for index, rule in enumerate(_items(_obj(account_service).get("IPAccessRules")), start=1):
        rules.append(normalize_rule(rule, index, source))
    protocol = _obj(network_protocol)
    snmp = _obj(protocol.get("SNMP"))
    ddns = _obj(protocol.get("DynamicDNS"))
    return {
        "provider_count": len(providers),
        "providers": providers,
        "rule_count": len(rules),
        "rules": rules,
        "snmp_enabled": _enabled(snmp),
        "snmp_known": bool(snmp),
        "dynamic_dns_enabled": _enabled(ddns),
        "dynamic_dns_known": bool(ddns),
    }


def collect_redfish(client, *, max_age=0):
    """Collect identity/access policy. No AccountService surface at all is unsupported."""
    account_service = None
    try:
        root = client.get("/redfish/v1/AccountService", max_age)
        if isinstance(root, dict):
            account_service = root
    except IpmiError as error:
        if error.kind != "unsupported":
            raise
    if account_service is None:
        raise IpmiError("Redfish publishes no account service surface", "unsupported")
    additional = []
    link = _obj(account_service.get("AdditionalExternalAccountProviders")).get("@odata.id")
    if isinstance(link, str) and link.startswith("/"):
        for member in client.members(link, max_age):
            if isinstance(member, dict):
                additional.append(member)
    network_protocol = None
    for manager in client.managers(max_age):
        candidate = client.linked(manager, "NetworkProtocol", max_age)
        if candidate is not None:
            network_protocol = candidate
            break
    result = normalize(account_service, network_protocol, additional)
    if (not result["providers"] and not result["rules"] and result["snmp_enabled"] is None
            and result["dynamic_dns_enabled"] is None):
        raise IpmiError("Redfish serves no readable external identity policy", "unsupported")
    return result


IDENTITY_ALLOWLIST = {
    "provider_count": True,
    "providers": [{
        "provider": True, "understood": True, "enabled": True, "server_count": True, "source": True,
    }],
    "rule_count": True,
    "rules": [{
        "order": True, "action": True, "address_family": True, "source": True,
    }],
    "snmp_enabled": True,
    "snmp_known": True,
    "dynamic_dns_enabled": True,
    "dynamic_dns_known": True,
}


def read_identity_policy(driver, *, server, driver_family, permitted=True,
                         supported=None, clock=time.time):
    """Run the identity-policy inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "identity_policy", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("identity_policy"))
    return read_adapter.adapt_read(
        "identity_policy",
        lambda: driver.identity_policy(),
        server=server,
        driver=driver_family,
        source="driver.identity_policy",
        allowlist=IDENTITY_ALLOWLIST,
        required=("provider_count",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
