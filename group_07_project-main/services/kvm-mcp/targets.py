"""Managed-server (BMC target) configuration for the hub's MCP server.

Targets live in an INI file, one section per server, so one hub can manage
every BMC on its management switch:

    [hub]
    audit_log = /var/log/kvm/bmc-mcp.jsonl

    [x9-lab]
    host = 192.168.67.10
    user = ADMIN
    password = ADMIN
    access = control

When that file is absent the single-target `/etc/kvm/bmc.conf` used by the
kvm-bmc sidecar is read instead and exposed as the target `default`.
"""

import configparser
import ipaddress
import os
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urlsplit, urlunsplit

import vmedia

DEFAULT_TARGETS_PATH = "/etc/kvm/bmc-targets.ini"
LEGACY_CONFIG_PATH = "/etc/kvm/bmc.conf"

# What each access level lets the agent do. Every level includes the ones before it.
ACCESS_LEVELS = ("read", "control", "full")
DRIVERS = ("auto", "supermicro-x9", "supermicro", "dell", "ipmi", "redfish")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
HOSTNAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")


class ConfigError(Exception):
    pass


def valid_host(host):
    """An IP address or DNS name that cannot be mistaken for an ipmitool option."""
    if not isinstance(host, str) or not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(HOSTNAME_RE.fullmatch(host)) and ".." not in host


def _port(value, name, default):
    if value in (None, ""):
        return default
    if not str(value).isdecimal() or not 1 <= int(value) <= 65535:
        raise ConfigError(f"{name} must be a port number")
    return int(value)


def _flag(value, name, default):
    if value in (None, ""):
        return default
    if str(value).lower() in ("1", "yes", "true", "on"):
        return True
    if str(value).lower() in ("0", "no", "false", "off"):
        return False
    raise ConfigError(f"{name} must be 0 or 1")


OS_CHECK_KINDS = {"ssh": 22, "tcp": None, "ping": None}


def parse_os_check(value):
    """`ssh:HOST[:PORT]`, `tcp:HOST:PORT` or `ping:HOST` -> {kind, host, port}; None when empty.

    The health check of the server's own operating system (not its BMC), used by the hub's
    hung-host recovery playbook. ssh reads the server's SSH banner, tcp only connects, ping sends
    one ICMP echo. An IPv6 address goes in brackets: tcp:[fd00::5]:443."""
    value = (value or "").strip()
    if not value:
        return None
    kind, _, rest = value.partition(":")
    kind = kind.lower()
    if kind not in OS_CHECK_KINDS or not rest:
        raise ConfigError("os_check must be ssh:HOST[:PORT], tcp:HOST:PORT or ping:HOST")
    port = None
    if rest.startswith("["):
        host, bracket, tail = rest[1:].partition("]")
        if not bracket or tail and not tail.startswith(":"):
            raise ConfigError("os_check: put an IPv6 address in brackets, e.g. tcp:[fd00::5]:22")
        port = tail[1:] or None
    elif rest.count(":") == 1:
        host, port = rest.split(":")
    else:
        host = rest
    if not valid_host(host):
        raise ConfigError("os_check host must be an IP address or host name")
    if kind == "ping":
        if port:
            raise ConfigError("os_check ping takes no port")
        return {"kind": kind, "host": host, "port": None}
    if port is None and OS_CHECK_KINDS[kind] is None:
        raise ConfigError(f"os_check {kind} needs a port, e.g. {kind}:{host}:443")
    return {"kind": kind, "host": host, "port": _port(port, "os_check port", OS_CHECK_KINDS[kind])}


def parse_metrics_url(value):
    """Validate an opt-in Prometheus node_exporter endpoint URL; empty returns ''."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ConfigError("metrics_url contains whitespace or control characters")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https"):
        raise ConfigError("metrics_url must start with http:// or https://")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigError("metrics_url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ConfigError("metrics_url must not include a query string or fragment")
    host = parsed.hostname
    if not host or not valid_host(host):
        raise ConfigError("metrics_url host must be an IP address or host name")
    try:
        port = parsed.port
    except ValueError as error:
        raise ConfigError("metrics_url port must be 1 to 65535") from error
    if port is not None and not 1 <= port <= 65535:
        raise ConfigError("metrics_url port must be 1 to 65535")
    host_fmt = f"[{host}]" if ":" in host else host
    netloc = f"{host_fmt}:{port}" if port is not None else host_fmt
    path = parsed.path or "/metrics"
    return urlunsplit((parsed.scheme, netloc, path, "", ""))


def make_target(name, values, base_dir=None, read_file=None):
    """Validate one target's settings. `values` is a plain dict of strings.

    A relative password_file is taken from `base_dir`. `read_file(path)` reads it (default:
    straight from disk); it raises OSError when it cannot, or ConfigError with its reason."""
    if not NAME_RE.fullmatch(name):
        raise ConfigError(f"target name {name!r} must be letters, digits, '.', '_' or '-'")
    host = (values.get("host") or "").strip()
    if not valid_host(host):
        raise ConfigError(f"[{name}] host must be an IP address or host name")
    user = values.get("user", "")
    password = values.get("password", "")
    password_file = values.get("password_file", "")
    if password_file:
        path = Path(password_file)
        if base_dir and not path.is_absolute():
            path = Path(base_dir) / path
        try:
            password = (read_file or Path.read_text)(path).rstrip("\r\n")
        except OSError as error:
            raise ConfigError(f"[{name}] cannot read password_file") from error
        except ConfigError as error:
            raise ConfigError(f"[{name}] {error}") from error
    if any(ord(ch) < 0x20 for ch in user + password) or user.startswith("-"):
        raise ConfigError(f"[{name}] user or password contains control characters")
    if (len(user.encode()) > 16 or len(password.encode()) > 20) and values.get("driver") != "redfish":
        # IPMI 2.0 limits: 16-byte user names, 20-byte passwords (16 for IPMI 1.5). Redfish has none.
        raise ConfigError(f"[{name}] IPMI user names are at most 16 bytes and passwords 20 "
                          "(set driver = redfish for a longer Redfish-only login)")
    access = values.get("access", "read")
    if access not in ACCESS_LEVELS:
        raise ConfigError(f"[{name}] access must be one of {', '.join(ACCESS_LEVELS)}")
    driver = values.get("driver", "auto")
    if driver not in DRIVERS:
        raise ConfigError(f"[{name}] driver must be one of {', '.join(DRIVERS)}")
    web = values.get("web", "auto").strip()
    if web not in ("auto", "off") and not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+(?::\d+)?/?", web):
        raise ConfigError(f"[{name}] web must be auto, off, or a base URL such as http://192.168.67.10")
    web_cert_sha256 = values.get("web_cert_sha256", "").replace(":", "").lower().strip()
    if web_cert_sha256 and not re.fullmatch(r"[0-9a-f]{64}", web_cert_sha256):
        raise ConfigError(f"[{name}] web_cert_sha256 must be a SHA-256 certificate fingerprint")
    if web_cert_sha256 and (web == "off" or web.startswith("http://")):
        raise ConfigError(f"[{name}] web_cert_sha256 requires an HTTPS web URL or auto")
    redfish = values.get("redfish", "auto").strip()
    if redfish not in ("auto", "off") and not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+(?::\d+)?/?", redfish):
        raise ConfigError(f"[{name}] redfish must be auto, off, or a base URL such as https://192.168.67.10")
    cipher = values.get("cipher_suite", "")
    if cipher and (not cipher.isdecimal() or int(cipher) > 17):
        raise ConfigError(f"[{name}] cipher_suite must be 0 to 17")
    interface = values.get("interface", "auto")
    if interface not in ("auto", "lanplus", "lan"):
        raise ConfigError(f"[{name}] interface must be auto, lanplus or lan")
    floor = values.get("min_fan_duty", "25")
    if not floor.isdecimal() or not 0 <= int(floor) <= 100:
        raise ConfigError(f"[{name}] min_fan_duty must be 0 to 100")
    inventory_id = values.get("inventory_id", "").strip()
    if inventory_id and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", inventory_id):
        raise ConfigError(f"[{name}] inventory_id must be a rescue inventory machine ID")
    try:
        os_check = parse_os_check(values.get("os_check"))
    except ConfigError as error:
        raise ConfigError(f"[{name}] {error}") from error
    try:
        metrics_url = parse_metrics_url(values.get("metrics_url"))
    except ConfigError as error:
        raise ConfigError(f"[{name}] {error}") from error
    # Where mount_virtual_media may take images from: space-separated URL prefixes. Empty (the
    # default) leaves mounting off for this server; status and unmount still work.
    try:
        parsed_vmedia_sources = vmedia.parse_sources(values.get("vmedia_sources", ""))
    except vmedia.ImageError as error:
        raise ConfigError(f"[{name}] {error}") from error
    vmedia_sources = [source["url"] for source in parsed_vmedia_sources]
    # Optional explicitly configured memtest image URL. Empty by default; must lie under vmedia_sources
    # so the hub never guesses or hardcodes an unverified image.
    memtest_image = values.get("memtest_image", "").strip()
    if memtest_image:
        try:
            parsed_memtest = vmedia.parse_image(memtest_image)
        except vmedia.ImageError as error:
            raise ConfigError(f"[{name}] memtest_image: {error}") from None
        if not parsed_vmedia_sources or not vmedia.allowed(parsed_memtest, parsed_vmedia_sources):
            raise ConfigError(f"[{name}] memtest_image must lie under vmedia_sources")
        memtest_image = parsed_memtest["url"]
    # The share login for BMCs that store one with the image (the X10's OEM VM1/CfgCD). Empty (the
    # default) means a guest login. Never part of an image URL, a tool result or the audit log.
    vmedia_user = values.get("vmedia_user", "")
    vmedia_password = values.get("vmedia_password", "")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in vmedia_user + vmedia_password):
        raise ConfigError(f"[{name}] vmedia_user or vmedia_password contains control characters")
    recovery_timeout = values.get("recovery_timeout", "600").strip()
    if not recovery_timeout.isdecimal() or not 60 <= int(recovery_timeout) <= 3600:
        raise ConfigError(f"[{name}] recovery_timeout must be 60 to 3600 seconds")
    return {
        "name": name,
        "host": host,
        "user": user,
        "password": password,
        "access": access,
        "driver": driver,
        "description": values.get("description", ""),
        "inventory_id": inventory_id,
        "ipmi_port": _port(values.get("ipmi_port"), "ipmi_port", 623),
        "interface": interface,
        "cipher_suite": int(cipher) if cipher else None,
        "web": web.rstrip("/"),
        "web_cert_sha256": web_cert_sha256,
        "redfish": redfish.rstrip("/"),
        "verify_tls": _flag(values.get("verify_tls"), "verify_tls", False),
        "min_fan_duty": int(floor),
        "os_check": os_check,
        "metrics_url": metrics_url,
        "recovery_timeout": int(recovery_timeout),
        "vmedia_sources": vmedia_sources,
        "memtest_image": memtest_image,
        # This server's VGA is wired to the hub's own video capture (kvm-web), so read_screen may use
        # that frame when the BMC has no screenshot (docs/SCREEN-READING.md).
        "capture": _flag(values.get("capture"), "capture", False),
        "vmedia_user": vmedia_user,
        "vmedia_password": vmedia_password,
    }


def _warn_mode(path):
    try:
        # kvm-bmc-video needs group read on bmc-targets.ini (0640 root:kvmconf); group write
        # or any permission for others is still too broad for a file holding BMC passwords.
        if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o037:
            print(f"warning: {path} holds BMC passwords; chmod 640 it", file=sys.stderr)
    except OSError:
        pass


def load_ini(path, base_dir=None, read_file=None):
    """Targets from an INI file. A relative password_file is taken from `base_dir` (default: the
    file's folder) and read with `read_file`, as make_target does."""
    path = Path(path)
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
    try:
        parser.read_string(path.read_text(), source=str(path))
    except (configparser.Error, OSError) as error:
        raise ConfigError(f"cannot parse {path}: {error}") from error
    _warn_mode(path)
    hub = dict(parser["hub"]) if parser.has_section("hub") else {}
    targets = {}
    for section in parser.sections():
        if section == "hub":
            continue
        targets[section] = make_target(section, dict(parser[section]), base_dir=base_dir or path.parent,
                                       read_file=read_file)
    return {"hub": hub, "targets": targets, "source": str(path)}


def load_legacy(path):
    """The kvm-bmc sidecar's KEY=VALUE file, as one target named `default`."""
    path = Path(path)
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    _warn_mode(path)
    if values.get("ENABLED", "0") != "1":
        return {"hub": {}, "targets": {}, "source": str(path)}
    target = make_target("default", {
        "host": values.get("HOST", ""), "user": values.get("USER", ""),
        "password": values.get("PASSWORD", ""),
        "access": "control" if values.get("POWER_ACTIONS") == "1" else "read",
        "verify_tls": values.get("VERIFY_TLS", "0"),
    })
    return {"hub": {}, "targets": {"default": target}, "source": str(path)}


def load(path=None):
    """Load targets from `path`, $KVM_BMC_TARGETS, or the default locations."""
    path = path or os.environ.get("KVM_BMC_TARGETS")
    if path:
        return load_ini(path)
    if Path(DEFAULT_TARGETS_PATH).exists():
        return load_ini(DEFAULT_TARGETS_PATH)
    if Path(LEGACY_CONFIG_PATH).exists():
        return load_legacy(LEGACY_CONFIG_PATH)
    return {"hub": {}, "targets": {}, "source": None}


def allows(target, level):
    return ACCESS_LEVELS.index(target["access"]) >= ACCESS_LEVELS.index(level)


def control_endpoint(target):
    """Public routing fields that must still match when a browser submits an action."""
    redfish = target.get("redfish") or "auto"
    if redfish == "auto":
        web = target.get("web") or ""
        redfish = web if web.startswith("https://") else "https://" + target["host"]
    return {"ipmi_port": target.get("ipmi_port", 623), "redfish": redfish,
            "driver": target.get("driver", "auto")}


def public(target):
    """A target's settings without its credentials."""
    return {key: value for key, value in target.items() if key not in ("password",)}
