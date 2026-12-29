"""Work out what kind of BMC sits at an address, and pick a driver for it.

Detection runs in layers, cheapest and least intrusive first:

1. RMCP presence ping (UDP 623, unauthenticated): is there an IPMI BMC at all?
2. Get Channel Authentication Capabilities (unauthenticated): IPMI 1.5/2.0
   support, and whether anonymous or null-user logins are enabled.
3. Web fingerprint: the login page names the firmware family (ATEN/Supermicro,
   iDRAC, iLO, XClarity, MegaRAC, OpenBMC).
4. Redfish service root (unauthenticated): present on X10+ Supermicro firmware
   and most current BMCs; absent on X9. The X10DRU-XLL's (firmware 3.27) takes
   1.4-3.2 s to answer, so the probe waits longer and tries twice (once, briefly,
   when nothing else at the address answered).
5. With credentials: IPMI `mc info` (IANA manufacturer ID, firmware) and FRU
   (board model, e.g. X9DRi-LN4+), which settle the generation.
6. Only for a Supermicro BMC whose FRU names no board generation and whose
   service root did not answer: the authenticated Redfish Systems/1/ (Model,
   SKU). Any answer means X10 or later; X9 firmware has no Redfish at all.
"""

import ipaddress
import json
import random
import re
import select
import socket
import time

from dell import DellDriver
from ipmi import IpmiDriver, IpmiError, Ipmitool
from redfish import RedfishClient, RedfishDriver
from supermicro import SupermicroDriver, SupermicroX9Driver, board_generation
import web

# Well-known IANA enterprise numbers reported by IPMI `Get Device ID`.
MANUFACTURERS = {2: "ibm", 11: "hp", 343: "intel", 674: "dell", 7244: "quanta", 10876: "supermicro",
                 15370: "gigabyte", 19046: "lenovo", 47196: "hpe"}

WEB_SIGNATURES = (
    ("supermicro", "aten", r"ATEN International|/cgi/login\.cgi|Supermicro|ATEN HTTP Server"),
    ("dell", "idrac", r"iDRAC|Integrated Dell Remote Access"),
    ("hpe", "ilo", r"Integrated Lights.Out|\biLO ?\d|Hewlett Packard"),
    ("lenovo", "xcc", r"XClarity|Lenovo"),
    ("ibm", "imm", r"Integrated Management Module"),
    ("asrockrack", "asrockrack", r"ASRock ?Rack"),
    ("ami", "megarac", r"MegaRAC|American Megatrends"),
    ("openbmc", "openbmc", r"OpenBMC|phosphor"),
)

# Fallback order: a vendor driver (OEM commands on top of IPMI), then generic IPMI, then Redfish
# alone. Every IPMI driver also keeps a Redfish client when the BMC serves Redfish, and falls
# back to it for reads and power when IPMI does not answer.
DRIVERS = {"supermicro-x9": SupermicroX9Driver, "supermicro": SupermicroDriver, "dell": DellDriver,
           "ipmi": IpmiDriver, "redfish": RedfishDriver}


# --- unauthenticated IPMI probes -------------------------------------------

def presence_ping_packet(tag):
    # RMCP v6, seq 0xFF (no ACK), class ASF; ASF IANA 4542, Presence Ping, tag, no data.
    return bytes([0x06, 0x00, 0xFF, 0x06, 0x00, 0x00, 0x11, 0xBE, 0x80, tag & 0xFF, 0x00, 0x00])


def parse_presence_pong(data):
    if len(data) < 28 or data[0] != 0x06 or data[3] != 0x06 or data[8] != 0x40:
        return None
    iana = int.from_bytes(data[12:16], "big")
    entities, interactions = data[20], data[21]
    return {"iana": iana, "ipmi_supported": bool(entities & 0x80),
            "asf_version": "1.0" if entities & 0x01 else None, "interactions": interactions}


def _checksum(data):
    return (-sum(data)) & 0xFF


def channel_auth_packet(extended=True):
    """IPMI 1.5 session-less Get Channel Authentication Capabilities, admin level."""
    header = [0x20, 0x06 << 2]
    body = [0x81, 0x00, 0x38, 0x8E if extended else 0x0E, 0x04]
    message = header + [_checksum(header)] + body + [_checksum(body)]
    return bytes([0x06, 0x00, 0xFF, 0x07, 0x00, 0, 0, 0, 0, 0, 0, 0, 0, len(message)] + message)


def parse_channel_auth(data):
    if len(data) < 22 or data[3] != 0x07:
        return None
    start = 14 if data[4] == 0 else 30  # auth type none, else a 16-byte auth code precedes the length
    message = data[start:]
    if len(message) < 9 or message[5] != 0x38:
        return None
    completion = message[6]
    if completion != 0:
        return {"completion_code": completion}
    fields = message[7:]
    if len(fields) < 8:
        return None
    auth_types, status, extended = fields[1], fields[2], fields[3]
    return {
        "completion_code": 0,
        "channel": fields[0],
        "ipmi_v2": bool(auth_types & 0x80) and bool(extended & 0x02),
        "ipmi_v15": bool(extended & 0x01) or not (auth_types & 0x80),
        "auth_types": [name for bit, name in ((0x01, "none"), (0x02, "md2"), (0x04, "md5"),
                                              (0x10, "password"), (0x20, "oem")) if auth_types & bit],
        "anonymous_login": bool(status & 0x01),
        "null_user_names": bool(status & 0x02),
        "non_null_user_names": bool(status & 0x04),
        "per_message_auth_disabled": bool(status & 0x10),
        "kg_set": bool(status & 0x20),
        "oem_id": int.from_bytes(fields[4:7], "little"),
    }


def _udp_exchange(host, port, packet, timeout):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        for _ in range(2):
            try:
                sock.sendto(packet, (host, port))
                data, _ = sock.recvfrom(1024)
                return data
            except socket.timeout:
                continue
            except OSError:
                return None
    return None


def rmcp_ping(host, port=623, timeout=1.0):
    tag = random.randrange(256)
    data = _udp_exchange(host, port, presence_ping_packet(tag), timeout)
    return parse_presence_pong(data) if data else None


def channel_auth(host, port=623, timeout=1.0):
    data = _udp_exchange(host, port, channel_auth_packet(True), timeout)
    result = parse_channel_auth(data) if data else None
    if result and result.get("completion_code"):
        # IPMI 1.5-only BMCs reject the "report v2 data" bit; ask again without it.
        data = _udp_exchange(host, port, channel_auth_packet(False), timeout)
        result = parse_channel_auth(data) if data else result
    return result


def sweep(network, port=623, timeout=1.5, limit=1024):
    """RMCP-ping every address in `network`; returns the addresses that answered."""
    net = ipaddress.ip_network(network, strict=False)
    if net.version != 4:
        raise ValueError("only IPv4 networks can be swept")
    if net.num_addresses > limit:
        raise ValueError(f"network is larger than {limit} addresses; use a smaller prefix")
    hosts = [str(address) for address in (net.hosts() if net.num_addresses > 2 else net)]
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for attempt in range(2):
            for index, host in enumerate(hosts):
                if host in found:
                    continue
                try:
                    sock.sendto(presence_ping_packet(index), (host, port))
                except OSError:
                    pass
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                ready, _, _ = select.select([sock], [], [], remaining)
                if not ready:
                    break
                try:
                    data, (address, _) = sock.recvfrom(1024)
                except OSError:
                    continue
                pong = parse_presence_pong(data)
                if pong and address not in found:
                    found[address] = pong
    return [{"host": host, **found[host]} for host in sorted(found, key=ipaddress.ip_address)]


# --- web and Redfish fingerprints ------------------------------------------

def web_fingerprint(host, base=None, verify_tls=False, timeout=4):
    """Fetch the BMC's landing page over HTTP and HTTPS and match it against known firmware."""
    bases = [base] if base and base not in ("auto", "off") else [f"http://{host}", f"https://{host}"]
    for url in bases:
        session = web.Session(url, verify_tls=verify_tls, timeout=timeout)
        try:
            status, headers, body = session.request("/")
        except web.WebError:
            continue
        text = " ".join(f"{key}: {value}" for key, value in headers.items()) + "\n"
        text += body[:65536].decode("latin-1", "replace")
        title = re.search(r"<title>\s*(.*?)\s*</title>", text, re.IGNORECASE | re.DOTALL)
        result = {"base": url, "status": status, "server": headers.get("Server"),
                  "title": title.group(1)[:120] if title else None, "vendor": None, "firmware": None}
        for vendor, firmware, pattern in WEB_SIGNATURES:
            if re.search(pattern, text, re.IGNORECASE):
                result["vendor"], result["firmware"] = vendor, firmware
                break
        return result
    return None


REDFISH_TIMEOUT = 8  # seconds; the X10DRU-XLL's service root takes up to 3.2 s


def redfish_root(host, verify_tls=False, timeout=REDFISH_TIMEOUT, base=None, attempts=2):
    """The unauthenticated service root, or None. A connection error or timeout is tried again (slow
    BMC web servers drop the odd request); an HTTP answer is not."""
    base = base if base and base not in ("auto", "off") else f"https://{host}"
    for attempt in range(attempts):
        session = web.Session(base, verify_tls=verify_tls, timeout=timeout)
        try:
            status, _, body = session.request("/redfish/v1/", headers={"Accept": "application/json"})
            break
        except web.WebError:
            if attempt + 1 >= attempts:
                return None
    if status != 200:
        return None
    try:
        root = json.loads(body)
    except ValueError:
        return None
    if not isinstance(root, dict) or "RedfishVersion" not in root and "@odata.id" not in root:
        return None
    oem = root.get("Oem")
    return {"version": root.get("RedfishVersion"), "vendor": root.get("Vendor"), "product": root.get("Product"),
            "oem": sorted(oem) if isinstance(oem, dict) else []}


# --- authenticated identification ------------------------------------------

def identify(target, runner=None):
    """`mc info` + FRU over IPMI: RMCP+ with cipher suite 3 (X9-safe), then 17, then IPMI 1.5."""
    last = None
    attempts = [("lanplus", 3), ("lanplus", 17), ("lan", None)]
    if target.get("interface", "auto") != "auto":
        attempts = [(interface, cipher) for interface, cipher in attempts if interface == target["interface"]]
    for interface, cipher in attempts:
        tool = Ipmitool(target, runner=runner, default_cipher=cipher)
        tool.interface = interface
        driver = IpmiDriver(target, ipmitool=tool)
        try:
            inventory = driver.inventory()
        except IpmiError as error:
            last = error
            if error.kind != "session":
                break
            continue
        return {"cipher_suite": cipher if tool.interface == "lanplus" else None, "interface": tool.interface,
                "bmc": inventory["bmc"], "board": driver.board_name(inventory), "fru": inventory["fru"],
                "inventory_source": inventory.get("source") or "fru"}
    return {"error": str(last), "error_kind": last.kind if last else "failed"}


def _clean(value):
    text = value.strip() if isinstance(value, str) else ""
    return text[:128] or None


def redfish_system(target):
    """With credentials, the Redfish computer system Systems/1/ (Supermicro's only one), or None.

    {"model", "sku", "manufacturer"}, each a string or None: an answer at all shows the BMC serves
    Redfish, even when its slow service root timed out during detection."""
    try:
        system = RedfishClient(target, timeout=REDFISH_TIMEOUT).get("/redfish/v1/Systems/1/")
    except IpmiError:
        return None
    if "@odata.id" not in system and "@odata.type" not in system:
        return None  # an empty or non-Redfish 200 (an X9's web server) is no Redfish answer
    return {"model": _clean(system.get("Model")), "sku": _clean(system.get("SKU")),
            "manufacturer": _clean(system.get("Manufacturer"))}


def needs_redfish_system(target, result):
    """Whether detection should ask the authenticated Redfish: a Supermicro BMC whose FRU names no board
    generation and whose service root did not answer. A real X9 has its board in the FRU (or no
    Redfish to answer), so this changes nothing for it."""
    if not target.get("user") or target.get("redfish", "auto") == "off" or result.get("redfish"):
        return False
    first = classify(dict(result))
    return first["vendor"] == "supermicro" and first["generation"] is None


def classify(result):
    """Choose a family and driver from the gathered evidence. Mutates and returns `result`."""
    evidence = []
    ident = result.get("identity") or {}
    bmc = ident.get("bmc") or {}
    webfp = result.get("web") or {}
    redfish = result.get("redfish")
    vendor = MANUFACTURERS.get(bmc.get("manufacturer_id"))
    if vendor:
        evidence.append(f"IPMI manufacturer ID {bmc['manufacturer_id']} ({vendor})")
    elif bmc.get("manufacturer") and "supermicro" in bmc["manufacturer"].lower():
        vendor = "supermicro"
        evidence.append("IPMI manufacturer name Supermicro")
    if webfp.get("vendor"):
        evidence.append(f"web page looks like {webfp['firmware']} ({webfp['vendor']})")
        vendor = vendor or webfp["vendor"]
    if redfish:
        evidence.append(f"Redfish {redfish.get('version')} service root" +
                        (f" from {redfish['vendor']}" if redfish.get("vendor") else ""))
        if not vendor and redfish.get("vendor"):
            vendor = redfish["vendor"].lower()
        if not vendor and "Supermicro" in redfish.get("oem", []):
            vendor = "supermicro"
    system = result.get("redfish_system")
    if system is not None:
        evidence.append("authenticated Redfish answered" + ("" if redfish else " (the service root did not)") +
                        (f": system model {system['model']}" if system.get("model") else ""))
    elif result.get("ipmi") and not redfish:
        evidence.append("no Redfish service")

    family, confidence, generation = None, "low", None
    board, source = identity_board(ident)
    if vendor == "supermicro":
        series, generation = board_generation(board)
        for key in ("model", "sku"):
            if generation is None and board_generation((system or {}).get(key))[1] is not None:
                board, source = system[key], "Redfish system " + ("Model" if key == "model" else "SKU")
                series, generation = board_generation(board)
        if generation is not None:
            evidence.append(f"board {board} is generation {series}{generation}" +
                            ("" if source == "FRU" else f" (from the {source})"))
            family = "supermicro-x9" if generation <= 9 else "supermicro"
            confidence = "high"
        elif redfish or system is not None:
            # X9 firmware has no Redfish; any Redfish answer means X10 or later.
            family, confidence = "supermicro", "medium"
        else:
            # ATEN firmware without Redfish is X9-era (X10 gained Redfish with firmware 3.x).
            family, confidence = "supermicro-x9", "medium"
    elif vendor == "dell" and (result.get("ipmi") or ident.get("bmc")):
        family = "dell"
        confidence = "medium" if ident.get("bmc") else "low"
    elif result.get("ipmi") or ident.get("bmc"):
        family = "ipmi"
        confidence = "medium" if ident.get("bmc") else "low"
        if vendor:
            evidence.append(f"no {vendor}-specific driver yet; using generic IPMI" +
                            (" with Redfish beside it" if redfish else ""))
    elif redfish:
        family, confidence = "redfish", "medium"
        evidence.append("no IPMI answer; driving the BMC over Redfish alone")
    result.update({"vendor": vendor, "family": family, "generation": generation, "confidence": confidence,
                   "evidence": evidence})
    if family:
        result["driver"] = family
        result["driver_description"] = DRIVERS[family].description
    else:
        result["driver"] = None
        result["note"] = ("nothing answered IPMI on UDP 623; check the address and cabling, and that "
                          "IPMI over LAN is enabled on the BMC")
    if (ident.get("error_kind") or "") == "auth":
        result["note"] = "the BMC answered but rejected the configured user name or password"
    return result


def detect(target, runner=None, probes=None):
    """Full detection for one configured target. `probes` overrides the network probes in tests."""
    probes = probes or {}
    host, port = target["host"], target.get("ipmi_port", 623)
    started = time.monotonic()
    result = {"host": host}
    result["ipmi"] = (probes.get("rmcp_ping") or rmcp_ping)(host, port)
    result["channel_auth"] = (probes.get("channel_auth") or channel_auth)(host, port)
    if result["channel_auth"] and not result["ipmi"]:
        result["ipmi"] = {"ipmi_supported": True, "via": "channel_auth"}
    notes = []
    auth = result["channel_auth"] or {}
    if auth.get("anonymous_login") or auth.get("null_user_names"):
        notes.append("the BMC allows anonymous or null-user IPMI logins")
    if auth.get("ipmi_v2"):
        notes.append("IPMI 2.0 RAKP lets anyone who can reach UDP 623 fetch an offline-crackable "
                     "password hash; keep the BMC on an isolated management network")
    if target.get("web") != "off":
        result["web"] = (probes.get("web") or web_fingerprint)(host, target.get("web"), target.get("verify_tls", False))
    # Redfish is probed on its own switch, so a target with the web UI turned off still finds it.
    if target.get("redfish", "auto") != "off":
        if probes.get("redfish"):
            probe = probes["redfish"]
        elif result["ipmi"] or result.get("web"):
            probe = redfish_root
        else:
            # Nothing else answered (a server that is off the network): one short try, as before.
            def probe(*args, **kwargs):
                return redfish_root(*args, timeout=4, attempts=1, **kwargs)
        result["redfish"] = probe(host, target.get("verify_tls", False), base=target.get("redfish"))
    if target.get("user") and (result["ipmi"] or result.get("web")):
        result["identity"] = (probes.get("identify") or identify)(target, runner)
    if needs_redfish_system(target, result):
        result["redfish_system"] = (probes.get("redfish_system") or redfish_system)(target)
    classify(result)
    result["security_notes"] = notes
    result["elapsed_s"] = round(time.monotonic() - started, 2)
    return result


def identity_board(identity):
    """(board, source): the FRU's board, else the board ipmitool names from the BMC's product ID when it is
    a Supermicro board model. Some X10 FRUs are empty (the lab X10DRU-XLL), while `mc info` still says
    "X10DRU-XLL"; without it the X10 driver has to read the board back over slow Redfish."""
    identity = identity or {}
    if identity.get("board"):
        return identity["board"], "FRU"
    product = (identity.get("bmc") or {}).get("product")
    if isinstance(product, str) and board_generation(product)[1] is not None:
        return product.strip(), "BMC product ID"
    return None, None


def make_driver(target, detection=None, runner=None):
    family = target.get("driver", "auto")
    if family == "auto":
        family = (detection or {}).get("driver") or "ipmi"
    driver_class = DRIVERS[family]
    use_redfish = target.get("redfish", "auto") != "off" and (
        family == "redfish" or bool((detection or {}).get("redfish"))
        or (detection or {}).get("redfish_system") is not None)
    client = RedfishClient(target) if use_redfish else None
    if driver_class is RedfishDriver:
        return RedfishDriver(target, client=client)
    identity = (detection or {}).get("identity") or {}
    cipher = identity.get("cipher_suite") or driver_class.default_cipher
    tool = Ipmitool(target, runner=runner, default_cipher=cipher)
    if identity.get("interface") and target.get("interface", "auto") == "auto":
        tool.interface = identity["interface"]
    kwargs = {"ipmitool": tool, "redfish": client}
    if driver_class is SupermicroX9Driver and (detection or {}).get("web"):
        kwargs["web_base"] = detection["web"]["base"]
    driver = driver_class(target, **kwargs)
    if isinstance(driver, SupermicroDriver):
        # Picks the X10's OEM virtual media (VM1/CfgCD) over the standard VirtualMedia.
        driver.board = identity_board(identity)[0]
        driver.redfish_version = ((detection or {}).get("redfish") or {}).get("version")
    return driver
