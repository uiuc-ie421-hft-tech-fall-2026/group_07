"""BMC MCP server: detection, the Supermicro X9 driver, and the MCP protocol, against fake BMCs.

The fake BMC is three pieces: a UDP responder for the unauthenticated RMCP/IPMI
probes, a fake ipmitool that answers like an X9DRi-LN4+ (and refuses cipher
suite 17 as a real X9 does), and an HTTP server that imitates the ATEN web CGI.
"""

import contextlib
import http.server
import io
import json
import shutil
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services/kvm-mcp"
FAKE_IPMITOOL = Path(__file__).resolve().parent / "fixtures/fake_ipmitool.py"
sys.path.insert(0, str(SERVICE))

import clock_inventory  # noqa: E402
import alert_inventory  # noqa: E402
import detect  # noqa: E402
import ipmi  # noqa: E402
import network_inventory  # noqa: E402
import read_adapter  # noqa: E402
import service_inventory  # noqa: E402
import identity_policy
import post_codes
import power_inventory  # noqa: E402
import storage_inventory  # noqa: E402
import threshold_inventory  # noqa: E402
import server  # noqa: E402
import sol  # noqa: E402
import supermicro  # noqa: E402
import targets  # noqa: E402


def _checksum(data):
    return (-sum(data)) & 0xFF


class FakeUdpBmc:
    """Answers RMCP presence pings and Get Channel Authentication Capabilities like an X9."""

    def __init__(self, anonymous=False):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.anonymous = anonymous
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while True:
            try:
                data, peer = self.sock.recvfrom(1024)
            except OSError:
                return
            if data[3] == 0x06 and data[8] == 0x80:
                reply = bytes([0x06, 0x00, 0xFF, 0x06, 0x00, 0x00, 0x11, 0xBE, 0x40, data[9], 0x00, 0x10,
                               0x00, 0x00, 0x11, 0xBE, 0, 0, 0, 0, 0x81, 0x00, 0, 0, 0, 0, 0, 0])
            elif data[3] == 0x07 and data[19] == 0x38:
                header = [0x81, 0x1C]
                body = [0x20, data[18], 0x38, 0x00, 0x01, 0x97, 0x05 if self.anonymous else 0x04, 0x03,
                        0x00, 0x00, 0x00, 0x00]
                message = header + [_checksum(header)] + body + [_checksum(body)]
                reply = bytes([0x06, 0x00, 0xFF, 0x07, 0x00, 0, 0, 0, 0, 0, 0, 0, 0, len(message)] + message)
            else:
                continue
            self.sock.sendto(reply, peer)

    def close(self):
        self.sock.close()


def make_bmp(width=4, height=2):
    """A 24-bit bottom-up BMP whose top-left pixel is red and the rest blue."""
    stride = (width * 3 + 3) & ~3
    rows = []
    for y in range(height - 1, -1, -1):
        row = bytearray()
        for x in range(width):
            row += bytes((0, 0, 255)) if (x, y) == (0, 0) else bytes((255, 0, 0))
        rows.append(bytes(row) + b"\0" * (stride - len(row)))
    pixels = b"".join(rows)
    header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    return header + info + pixels


class FakeSidecar(http.server.ThreadingHTTPServer):
    """The fan-control sidecar's /fans evidence, as much as the ownership probe reads."""

    def __init__(self, state=None):
        self.state = state if state is not None else {
            "engaged": False, "mode": "advise", "sample_fresh": True,
            "sidecar": {"host": "127.0.0.1", "stale": False}}
        super().__init__(("127.0.0.1", 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != "/fans":
                self.send_error(404)
                return
            body = json.dumps(self.server.state).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


class FakeAtenWeb(http.server.ThreadingHTTPServer):
    """The bits of the X9 ATEN web CGI the driver uses."""

    def __init__(self):
        self.requests = []
        self.preview_requested = False
        self.preview_bmp = make_bmp(320, 200)
        self.alert_forms = True
        super().__init__(("127.0.0.1", 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", headers=None):
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authed(self):
            return "SID=goodsid" in (self.headers.get("Cookie") or "")

        def do_GET(self):
            self.server.requests.append(("GET", self.path))
            if self.path == "/":
                self.reply(200, b"<html><head><title>  </title></head><body>ATEN International Co Ltd."
                                b"<form action='/cgi/login.cgi'></form></body></html>",
                           {"Server": "ATEN HTTP Server(V1.0)"})
            elif self.path.startswith("/cgi/CapturePreview.cgi") and self.authed():
                self.server.preview_requested = True
                self.reply(200, b"<?xml version='1.0'?><IPMI></IPMI>")
            elif self.path.startswith("/cgi/url_redirect.cgi?url_name=Snapshot") and self.authed():
                if self.server.preview_requested:
                    self.reply(200, self.server.preview_bmp, {"Content-Type": "image/bmp"})
                else:
                    self.reply(200, b"")
            elif self.path == "/cgi/logout.cgi":
                self.reply(200, b"bye")
            else:
                self.reply(404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode()
            self.server.requests.append(("POST", self.path, body))
            if self.path == "/cgi/login.cgi":
                if body == "name=ADMIN&pwd=ADMIN":
                    self.reply(200, b"<script>self.location='../cgi/url_redirect.cgi?url_name=mainmenu'</script>",
                               {"Set-Cookie": "SID=goodsid; path=/"})
                else:
                    self.reply(200, b"<html>login failed</html>")
            elif self.path == "/cgi/ipmi.cgi" and body.startswith("CONFIG_INFO.XML=(0,0)&") and self.server.alert_forms:
                fixture = Path(__file__).resolve().parent / "fixtures" / "aten_smtp_config_info.xml"
                self.reply(200, fixture.read_bytes())
            elif self.path == "/cgi/ipmi.cgi" and body.startswith("ALERT_INFO.XML=(0,0)&") and self.server.alert_forms:
                fixture = Path(__file__).resolve().parent / "fixtures" / "aten_alert_info.xml"
                self.reply(200, fixture.read_bytes())
            else:
                self.reply(404)


class Workspace:
    """Temp dir with a fake ipmitool wrapper and its state file."""

    def __init__(self, test, password="ADMIN"):
        self.temp = tempfile.TemporaryDirectory(prefix="bmc-mcp-test-")
        test.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.state = self.dir / "state.json"
        self.state.write_text(json.dumps({"power": "on", "fan_mode": 0, "password": password}))
        self.ipmitool = self.dir / "ipmitool"
        self.ipmitool.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{FAKE_IPMITOOL}' --state '{self.state}' \"$@\"\n")
        self.ipmitool.chmod(0o755)
        self.audit = self.dir / "audit.jsonl"

    def read_state(self):
        return json.loads(self.state.read_text())

    def target(self, **overrides):
        values = {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN", "access": "control", "web": "off"}
        values.update({key: str(value) for key, value in overrides.items()})
        return targets.make_target("x9", values)


class ParserTest(unittest.TestCase):
    def fixture(self, name):
        source = FAKE_IPMITOOL.read_text()
        namespace = {}
        exec(compile(source.split("def fail")[0], "fixture", "exec"), namespace)
        return namespace[name]

    def test_sensor_rows_keep_status_units_and_thresholds(self):
        sensors = {s["name"]: s for s in ipmi.parse_sensor_list(self.fixture("SENSOR"))}
        self.assertEqual(sensors["CPU1 Temp"]["value"], 38)
        self.assertEqual(sensors["CPU1 Temp"]["kind"], "temperature")
        self.assertEqual(sensors["CPU1 Temp"]["thresholds"]["upper_critical"], 88)
        self.assertEqual(sensors["FANA"]["status"], "critical")
        self.assertEqual(sensors["FAN2"]["status"], "unavailable")
        self.assertIsNone(sensors["FAN2"]["value"])
        self.assertEqual(sensors["PS1 Status"]["kind"], "discrete")
        self.assertEqual(sensors["PS1 Status"]["status"], "ok")
        self.assertEqual(sensors["12V"]["value"], 12.137)

    def test_sdr_elist_rows(self):
        sensors = {s["name"]: s for s in ipmi.parse_sdr_elist(self.fixture("SDR"))}
        self.assertEqual(sensors["FAN1"]["value"], 3375)
        self.assertEqual(sensors["FANA"]["status"], "critical")
        self.assertEqual(sensors["FAN2"]["status"], "unavailable")
        self.assertEqual(sensors["PS1 Status"]["state"], "Presence detected")

    def test_numeric_sensor_placeholders_with_no_reading_statuses_are_absent(self):
        for status in ("ns", "na", "unavailable", "disabled"):
            with self.subTest(status=status):
                row = f"CPU Temp         | 39h | {status} |  3.1 | 0 degrees C\n"
                sensor = ipmi.parse_sdr_elist(row)[0]
                self.assertEqual(sensor["status"], "unavailable")
                self.assertIsNone(sensor["value"])

        for status in ("ns", "na", "unavailable", "disabled"):
            with self.subTest(command="sensor", status=status):
                row = (f"CPU Temp         | 0.000      | degrees C  | {status}    | "
                       "na        | na        | na        | na        | na        | na\n")
                sensor = ipmi.parse_sensor_list(row)[0]
                self.assertEqual(sensor["status"], "unavailable")
                self.assertIsNone(sensor["value"])

    def test_numeric_sensor_values_with_alarm_statuses_are_real_readings(self):
        for status, expected in (("cr", "critical"), ("nr", "non-recoverable"),
                                 ("ucr", "critical"), ("unr", "non-recoverable"),
                                 ("nc", "warning")):
            with self.subTest(status=status):
                row = f"CPU Temp         | 39h | {status} |  3.1 | 91 degrees C\n"
                sensor = ipmi.parse_sdr_elist(row)[0]
                self.assertEqual(sensor["status"], expected)
                self.assertEqual(sensor["value"], 91)

                row = (f"CPU Temp         | 91.000     | degrees C  | {status}    | "
                       "0.000     | 0.000     | 0.000     | 83.000    | 88.000    | 88.000\n")
                sensor = ipmi.parse_sensor_list(row)[0]
                self.assertEqual(sensor["status"], expected)
                self.assertEqual(sensor["value"], 91)

    def test_sdr_elist_blank_reading_keeps_the_bmc_status(self):
        # The X9 lists CPU Temp with status ok and no reading: it reports a state, not degrees.
        rows = ("CPU Temp         | 12h | ok  |  3.1 |\n"
                "FAN3             | 43h | ns  | 29.3 | No Reading\n"
                "P2 Temp          | 13h | ns  |  3.2 |\n")
        sensors = {s["name"]: s for s in ipmi.parse_sdr_elist(rows)}
        self.assertEqual((sensors["CPU Temp"]["status"], sensors["CPU Temp"]["value"], sensors["CPU Temp"]["kind"]),
                         ("ok", None, "temperature"))
        self.assertEqual(sensors["FAN3"]["status"], "unavailable")
        self.assertEqual(sensors["P2 Temp"]["status"], "unavailable")

    def test_colon_blocks_handle_continuations(self):
        info = ipmi.parse_colon_block(self.fixture("MC_INFO"))
        self.assertEqual(info["Manufacturer ID"], "10876")
        self.assertIn("Chassis Device", info["Additional Device Support"])
        lan = ipmi.parse_colon_block(self.fixture("LAN"))
        self.assertEqual(lan["MAC Address"], "00:25:90:4c:1a:2b")
        self.assertEqual(len(lan["Auth Type Enable"]), 4)
        fru = ipmi.parse_colon_block(self.fixture("FRU"))
        self.assertEqual(fru["Board Product"], "X9DRi-LN4+/X9DR3-LN4+")
        self.assertEqual(fru["Board Mfg Date"], "Mon Jan  1 00:00:00 1996")

    def test_lan_config_is_structured_without_snmp_secret(self):
        lan = ipmi.parse_lan_config(self.fixture("LAN"))
        self.assertEqual(lan["ipv4"]["address_source"], "Static Address")
        self.assertEqual(lan["ipv4"]["address"], "192.168.67.10")
        self.assertEqual(lan["gateways"]["default_ip"], "192.168.67.1")
        self.assertEqual(lan["vlan"], {"enabled": False, "id": None, "priority": 0})
        self.assertEqual(lan["authentication"]["enable"]["admin"], ["MD2", "MD5", "PASSWORD"])
        self.assertEqual(lan["ipmi"]["rmcp_plus_cipher_suites"], [1, 2, 3, 6, 7, 8, 11, 12])
        self.assertEqual(lan["password_lockout"]["bad_password_threshold"], 3)
        self.assertEqual(lan["password_lockout"]["invalid_password_disable"], "yes")
        self.assertEqual(lan["password_lockout"]["attempt_count_reset_interval"], "300")
        self.assertEqual(lan["fields"]["IP Address"], "192.168.67.10")
        self.assertEqual(lan["IP Address"], "192.168.67.10")  # compatibility with the original flat reply
        self.assertNotIn("SNMP Community String", lan["fields"])
        self.assertNotIn("public", json.dumps(lan))
        vlan = ipmi.parse_lan_config(self.fixture("LAN").replace(
            "802.1q VLAN ID          : Disabled", "802.1q VLAN ID          : 42"))
        self.assertEqual(vlan["vlan"], {"enabled": True, "id": 42, "priority": 0})
        fixed_spelling = ipmi.parse_lan_config(self.fixture("LAN").replace(
            "Gratituous ARP Intrvl", "Gratuitous ARP Intrvl"))
        self.assertEqual(fixed_spelling["arp"]["gratuitous_interval"], "2.0 seconds")

    def test_lan6_config_is_structured_and_truncation_stays_unknown(self):
        parsed = ipmi.parse_lan6_config(self.fixture("LAN6"))
        self.assertEqual(parsed["addressing_enables"], "both")
        self.assertEqual(parsed["support"], {"ipv6_only": False, "ipv4_and_ipv6": True,
                                             "ipv6_destination_addresses_for_lan_alerting": False})
        self.assertEqual(parsed["status"]["dhcpv6_support"], True)
        self.assertEqual(parsed["static_addresses"][0],
                         {"index": 0, "enabled": True, "address": "2001:db8::10/64", "status": "active"})
        self.assertEqual(parsed["dynamic_addresses"][0]["source_type"], "SLAAC")
        self.assertNotIn("ipv6_dhcpv6_duid_storage_length", parsed["dynamic_addresses"][0])
        self.assertEqual(parsed["static_routers"][0],
                         {"index": 0, "address": "fe80::1", "prefix": "2001:db8::/64"})
        self.assertEqual(parsed["dynamic_routers"][0],
                         {"index": 0, "address": "fe80::2", "mac": "02:00:00:00:00:01", "prefix": "2001:db8:1::/48"})
        self.assertEqual(parsed["router_configuration"],
                         {"enable_static_router_address": True, "enable_dynamic_router_address": True})
        self.assertIsNone(parsed["autoconf"])
        self.assertIsNone(parsed["dhcpv6_mode"])
        self.assertEqual(parsed["addresses"], [])
        self.assertIsNone(parsed["dns_server"])
        self.assertIsNone(parsed["duid"])

        truncated = ipmi.parse_lan6_config(self.fixture("LAN6").split("IPv6 Dynamic Address 0:")[0])
        self.assertEqual(truncated["dynamic_addresses"], [])
        self.assertIsNone(truncated["router_configuration"]["enable_static_router_address"])
        self.assertEqual(truncated["static_addresses"][0]["address"], "2001:db8::10/64")
        self.assertIn("autoconf", truncated)

    def test_aten_network_fixture_models_web_only_fields_without_secrets(self):
        fixture = Path(__file__).resolve().parent / "fixtures"
        web = network_inventory.parse_aten_network_config(
            (fixture / "aten_network_config.xml").read_text(),
            (fixture / "aten_network_ipv6.xml").read_text())
        self.assertEqual(web["hostname"], "bmc-example")
        self.assertEqual(web["ipv4"]["address_source"], "Static Address")
        self.assertIsNone(web["gateways"]["default_ip"])  # an empty gateway stays absent
        self.assertEqual(web["dns"], {"ipv4_server": "192.0.2.53", "ipv6_server": "2001:db8::53", "domain_name": None})
        self.assertEqual(web["vlan"], {"enabled": True, "id": 0, "priority": None})  # numeric zero is real data
        self.assertEqual(web["lan_mode"], {"mode": "unknown (9)", "code": 9})
        self.assertEqual(web["management_ports"], {"rmcp": 623})
        self.assertEqual(web["link"]["active_interface"], "shared")
        self.assertEqual(web["link"]["dedicated"], {"status": "disconnected", "speed": None, "duplex": None})
        self.assertEqual(web["link"]["shared"], {"status": "connected", "speed": "1G", "duplex": "full"})
        fast_full = network_inventory.parse_aten_network_config(
            (fixture / "aten_network_config.xml").read_text().replace('NCSI_SPEED_AND_DUPLEX="7"', 'NCSI_SPEED_AND_DUPLEX="4"'),
            (fixture / "aten_network_ipv6.xml").read_text())
        self.assertEqual(fast_full["link"]["shared"], {"status": "connected", "speed": "100M", "duplex": "full"})
        self.assertEqual(web["ipv6"]["dhcpv6_mode"], "stateful")
        self.assertEqual(web["ipv6"]["addresses"], ["2001:db8::10/64"])
        self.assertNotIn("PAR03_COMMUNITY_SENTINEL", json.dumps(web))

        invalid_port = network_inventory.parse_aten_network_config(
            (fixture / "aten_network_config.xml").read_text().replace('RMCP_PORT="026f"', 'RMCP_PORT="10000"'))
        self.assertIsNone(invalid_port["management_ports"]["rmcp"])
        with self.assertRaises(ValueError):
            network_inventory.parse_aten_network_config("<IPMI><CONFIG_INFO>")

    def test_merged_network_inventory_adapter_preserves_existing_fields_and_bounds_output(self):
        fixture = Path(__file__).resolve().parent / "fixtures"
        lan_text = self.fixture("LAN").replace("Default Gateway IP      : 192.168.67.1\n", "")
        base = ipmi.parse_lan_config(lan_text)
        web = network_inventory.parse_aten_network_config(
            (fixture / "aten_network_config.xml").read_text(),
            (fixture / "aten_network_ipv6.xml").read_text())
        merged = network_inventory.merge_network_inventory(
            base,
            ipv6=ipmi.parse_lan6_config(self.fixture("LAN6")),
            web=web,
            interface_mode={"mode": "failover", "code": 2})
        self.assertEqual(merged["ipv4"]["address_source"], "Static Address")
        self.assertIsNone(merged["gateways"]["default_ip"])
        self.assertEqual(merged["vlan"], {"enabled": False, "id": None, "priority": 0})  # known IPv4 report is not erased
        self.assertEqual(merged["hostname"], "bmc-example")
        self.assertEqual(merged["ipv6"]["static_addresses"][0]["address"], "2001:db8::10/64")
        self.assertEqual(merged["ipv6"]["static_routers"][0]["address"], "fe80::1")
        self.assertIn("autoconf", merged["ipv6"])
        self.assertEqual(merged["ipv6"]["dns_server"], "2001:db8::53")
        self.assertEqual(merged["IP Address"], "192.168.67.10")
        self.assertEqual(merged["lan_mode"]["mode"], "failover")
        self.assertEqual(merged["lan_mode"]["web_mode"], "unknown (9)")
        self.assertEqual(merged["link"]["shared"]["status"], "connected")
        errored = network_inventory.merge_network_inventory(base, web=web, interface_mode={"error": "unavailable"})
        self.assertEqual(errored["lan_mode"], {"mode": "unknown (9)", "code": 9})

        result = network_inventory.adapt_network_inventory(
            lambda: merged, server="x10-lab", driver="supermicro", source="fixture", clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assertEqual((result.status, result.reason, result.missing), ("supported", None, ()))
        self.assertEqual(set(output), {"status", "operation", "provenance", "observed_at", "fields", "reason", "missing"})
        self.assertNotIn("public", json.dumps(output))
        self.assertNotIn("PAR03_COMMUNITY_SENTINEL", json.dumps(output))
        self.assertEqual(output["fields"]["management_ports"]["rmcp"], 623)

    def test_boot_flag_rows_canonicalize_device_and_options(self):
        boot = ipmi.parse_boot_flags(self.fixture("boot_flags")({"bootdev": ["pxe", "options=persistent,efiboot"]}))
        self.assertEqual(boot["device"], "pxe")
        self.assertEqual(boot["device_label"], "Force PXE")
        self.assertTrue(boot["valid"])
        self.assertTrue(boot["persistent"])
        self.assertTrue(boot["efi"])
        self.assertEqual(boot["boot_mode"], "efi")
        self.assertEqual(boot["settings"]["Console Redirection control"], "System Default")
        cleared = ipmi.parse_boot_flags(self.fixture("boot_flags")({"bootdev": ["none", "flags-invalidated"]}))
        self.assertEqual((cleared["device"], cleared["valid"]), ("none", False))
        text = self.fixture("boot_flags")({"bootdev": ["pxe"]})
        remote = ipmi.parse_boot_flags(text.replace(
            "Force PXE", "Force boot from remotely connected (redirected) CD/DVD"))
        self.assertEqual((remote["device"], remote["device_label"]),
                         ("cdrom", "Force boot from remotely connected (redirected) CD/DVD"))
        safe = ipmi.parse_boot_flags(text.replace(
            "Force PXE", "Force Boot from default Hard-Drive, request Safe Mode"))
        self.assertEqual(safe["device"], "safe")
        unknown = ipmi.parse_boot_flags(text.replace("Force PXE", "Force boot from primary remote media"))
        self.assertEqual((unknown["device"], unknown["device_label"]), (None, "Force boot from primary remote media"))

    def test_sel_and_users(self):
        events = ipmi.parse_sel(self.fixture("SEL"))
        self.assertEqual(events[1]["sensor"], "Fan #0x45")
        self.assertEqual(events[1]["direction"], "Asserted")
        users = ipmi.parse_user_list(self.fixture("USERS"))
        self.assertEqual(users[0], {"id": 1, "name": "", "callin": True, "link_auth": False,
                                    "ipmi_messaging": False, "privilege": "Unknown (0x00)"})
        self.assertEqual(users[1]["name"], "ADMIN")

    def test_alert_inventory_model_resolves_read_only_references_and_redacts_credentials(self):
        smtp_xml = ("<IPMI><CONFIG_INFO><SERVICE SMTP_SERVER='192.0.2.25' SMTP_PORT='587' "
                    "MAIL_USR='bmc' MAIL_PWD='PAR05_SMTP_SECRET' SMTP_SSL='1'/></CONFIG_INFO></IPMI>")
        alert_xml = ("<IPMI><ALERT><PET IP0='' IP1='192.0.2.20'/>"
                     "<SMTP ADDR0='' ADDR1='alerts@example.com' SUB1='bmc alert' MSG1='fixture' "
                     "FROM0='bmc@example.com' FROM1='bmc@example.com'/>"
                     "<SEVERITY S0='00' S1='10'/></ALERT></IPMI>")
        with patch("smtplib.SMTP", side_effect=AssertionError("delivery attempted")):
            inventory = alert_inventory.build_alert_inventory(
                info=alert_inventory.parse_pef_info(self.fixture("PEF_INFO")),
                status=alert_inventory.parse_pef_status(self.fixture("PEF_STATUS")),
                destinations=alert_inventory.parse_lan_alert_print(self.fixture("LAN_ALERTS"), channel=1),
                policies=alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY")),
                filters=alert_inventory.parse_pef_filter_list(self.fixture("PEF_FILTER_LIST")),
                smtp=alert_inventory.parse_aten_smtp_config(smtp_xml, alert_xml))
        self.assertEqual(inventory["inventory_source"], "bmc-native")
        self.assertEqual(inventory["hub_monitor_notifications"], "separate")
        self.assertEqual(inventory["delivery"], "inventory-only")
        self.assertTrue(inventory["status"]["pef_enabled"])
        counts_only = alert_inventory.parse_pef_info(" 0x51 | 4 | 4\n")
        self.assertEqual((counts_only["filter_slots"], counts_only["policy_slots"]), (4, 4))
        self.assertEqual(counts_only["actions_supported"], [])
        without_guid = alert_inventory.parse_pef_info(" 0x51 | 4 | 4 | Alert,Power-off\n")
        self.assertEqual((without_guid["filter_slots"], without_guid["policy_slots"]), (4, 4))
        self.assertEqual(without_guid["actions_supported"], ["alert", "power_off"])
        without_actions = alert_inventory.parse_pef_info(
            " 0x51 | 4 | 4 | 00000000-0000-0000-0000-0025904c1a2b\n")
        self.assertEqual((without_actions["filter_slots"], without_actions["policy_slots"]), (4, 4))
        self.assertEqual(without_actions["actions_supported"], [])
        control_only = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 | PEF,PEF event messages\n")
        self.assertEqual(control_only["last_sel_record"], "0x0005")
        self.assertEqual(control_only["last_software_event"], "0xffff")
        self.assertEqual(control_only["last_bmc_event"], "0x0007")
        self.assertTrue(control_only["pef_enabled"])
        self.assertEqual(control_only["actions_enabled"], [])
        scalars_only = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007\n")
        self.assertEqual(scalars_only["last_sel_record"], "0x0005")
        self.assertIsNone(scalars_only["pef_enabled"])
        blank_flags = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 |  | Alert\n")
        self.assertIsNone(blank_flags["pef_enabled"])
        self.assertEqual(blank_flags["actions_enabled"], ["alert"])
        collapsed_control = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 | Alert\n")
        self.assertIsNone(collapsed_control["pef_enabled"])
        self.assertEqual(collapsed_control["actions_enabled"], ["alert"])
        collapsed_actions = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 | PEF\n")
        self.assertTrue(collapsed_actions["pef_enabled"])
        self.assertFalse(collapsed_actions["event_messages_enabled"])
        self.assertEqual(collapsed_actions["actions_enabled"], [])
        startup_only = alert_inventory.parse_pef_status(
            " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 | PEF startup delay,Alert startup delay\n")
        self.assertFalse(startup_only["pef_enabled"])
        self.assertFalse(startup_only["event_messages_enabled"])
        self.assertEqual(startup_only["actions_enabled"], [])
        self.assertTrue(inventory["destinations"][0]["empty"])
        self.assertTrue(inventory["destinations"][1]["configured"])
        acknowledged = alert_inventory.parse_lan_alert_print(
            self.fixture("LAN_ALERTS").replace("Retry Interval", "Acknowledge Timeout"))[1]
        self.assertEqual(acknowledged["retry_interval"], 0)
        self.assertFalse(acknowledged["partial"])
        self.assertEqual(inventory["references"]["policies_to_destinations"],
                         [{"policy": 1, "destination": 1, "candidates": [1], "state": "resolved"}])
        self.assertEqual(inventory["references"]["filters_to_policies"],
                         [{"filter": 1, "policy_set": 1, "policies": [1], "state": "resolved"}])
        self.assertFalse(inventory["policies"][0]["event_specific"])
        self.assertEqual(inventory["smtp"]["state"], "configured")
        self.assertEqual(inventory["smtp"]["recipient_slots"], 1)
        self.assertTrue(inventory["smtp"]["username_present"])
        self.assertTrue(inventory["smtp"]["password_present"])
        aten_slots = alert_inventory.parse_aten_alert_info(alert_xml)
        self.assertFalse(aten_slots[0]["enabled"])
        unknown_aten = alert_inventory.parse_aten_alert_info(alert_xml.replace("S1='10'", "S1='40'"))[1]
        self.assertTrue(unknown_aten["severity_unknown"])
        self.assertIsNone(unknown_aten["enabled"])
        self.assertTrue(unknown_aten["partial"])
        self.assertEqual(aten_slots[1]["severity"], "critical")
        self.assertTrue(aten_slots[1]["enabled"])
        self.assertEqual(aten_slots[1]["email_address"], "alerts@example.com")
        hex_slot = alert_inventory.parse_aten_alert_info(
            '<IPMI><ALERT><PET IPa="192.0.2.30"/><SMTP ADDRa="a@example.com"/><SEVERITY Sa="08"/></ALERT></IPMI>')[0]
        self.assertEqual(hex_slot["slot"], 10)
        self.assertEqual(hex_slot["severity"], "warning")
        firmware_unknown = alert_inventory.parse_aten_alert_info(alert_xml.replace("S1='10'", "S1='ff'"))[1]
        self.assertEqual(firmware_unknown["severity"], "unknown")
        self.assertTrue(firmware_unknown["severity_unknown"])
        self.assertTrue(firmware_unknown["partial"])
        encoded = json.dumps(inventory)
        self.assertNotIn("PAR05_SMTP_SECRET", encoded)
        self.assertNotIn("public", encoded)
        numeric_community = alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY").replace("public", "123"))[0]
        self.assertTrue(numeric_community["community_present"])
        self.assertEqual(numeric_community["ack_timeout"], 10)
        self.assertEqual(numeric_community["ip_address"], "192.0.2.20")
        without_community = alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY").replace("PET | public |", "PET |"))[0]
        self.assertFalse(without_community["community_present"])
        self.assertFalse(without_community["partial"])
        self.assertEqual(without_community["ack_timeout"], 10)
        self.assertEqual(without_community["ip_address"], "192.0.2.20")
        missing_service = alert_inventory.parse_aten_smtp_config("<IPMI><CONFIG_INFO/></IPMI>")
        self.assertEqual(missing_service["state"], "unknown")
        self.assertFalse(hasattr(alert_inventory, "send_test_alert"))
        serial_policy = alert_inventory.parse_pef_policy(
            " 3 | 2 | enabled | Match-always | 1 | Serial/Modem (RS-232) | TAP page | 10 | 3 | 5550100-private\n")[0]
        self.assertTrue(serial_policy["partial"])
        self.assertEqual(serial_policy["ack_timeout"], 10)
        encoded_serial = json.dumps(serial_policy)
        self.assertNotIn("5550100-private", encoded_serial)
        cross_channel = alert_inventory.build_alert_inventory(
            destinations=alert_inventory.parse_lan_alert_print(self.fixture("LAN_ALERTS"), channel=2),
            policies=alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY")))
        self.assertEqual(cross_channel["references"]["policies_to_destinations"][0]["state"], "unresolved")
        self.assertEqual(cross_channel["references"]["policies_to_destinations"][0]["candidates"], [])
        email_only = [{"slot": 9, "configured": True, "ip_address": None, "mac_address": None}]
        serial_inventory = alert_inventory.build_alert_inventory(destinations=email_only, policies=[serial_policy])
        self.assertEqual(serial_inventory["references"]["policies_to_destinations"][0]["state"], "unresolved")
        self.assertFalse(hasattr(alert_inventory, "deliver_alert"))

    def test_alert_inventory_marks_duplicate_unresolved_unknown_and_disabled_records(self):
        second_block = self.fixture("LAN_ALERTS").split("\n\n", 1)[1]
        duplicate_destination = second_block.replace("192.0.2.20", "192.0.2.21").replace(
            "00:25:90:ff:ff:01", "00:25:90:ff:ff:02")
        destinations = alert_inventory.parse_lan_alert_print(self.fixture("LAN_ALERTS") + "\n" + duplicate_destination, channel=1)
        policies = alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY") + " 2 | 1 | disabled | Match-always | 1 | 802.3 LAN | PET | 10 | 3 | 192.0.2.21 | 00:25:90:ff:ff:02\n")
        filter_text = self.fixture("PEF_FILTER_LIST").replace("Non-recoverable", "0x07").replace(
            "Alert | 1", "Alert,Power-off,0x20 | 99")
        filters = alert_inventory.parse_pef_filter_list(filter_text)
        inventory = alert_inventory.build_alert_inventory(
            info=alert_inventory.parse_pef_info(self.fixture("PEF_INFO")),
            status=alert_inventory.parse_pef_status(self.fixture("PEF_STATUS")),
            destinations=destinations,
            policies=policies,
            filters=filters)
        self.assertEqual(inventory["duplicate_slots"]["destinations"], [1])
        self.assertTrue(next(item for item in inventory["destinations"] if item["slot"] == 1)["duplicate"])
        disabled = next(item for item in inventory["policies"] if item["slot"] == 2)
        self.assertFalse(disabled["enabled"])
        self.assertFalse(disabled["partial"])
        active = inventory["filters"][0]
        self.assertTrue(active["severity_unknown"])
        actions = {action["raw"]: action for action in active["actions"]}
        self.assertTrue(actions["Power-off"]["destructive"])
        self.assertTrue(actions["Power-off"]["inert"])
        self.assertTrue(actions["0x20"]["unknown"])
        unknown_state = alert_inventory.parse_pef_filter_list(
            " 4 | mediated | Fan | Any | Critical | Discrete | Any | Alert | 1\n")[0]
        self.assertIsNone(unknown_state["enabled"])
        self.assertTrue(unknown_state["partial"])
        unknown_only = alert_inventory.parse_pef_filter_list(
            " 5 | enabled, configurable | Fan | Any | Critical | Discrete | Any | \n")[0]
        self.assertEqual(unknown_only["actions"], [])
        self.assertTrue(unknown_only["partial"])
        self.assertTrue(actions["0x20"]["inert"])
        self.assertIsNone(actions["0x20"]["destructive"])
        self.assertEqual(inventory["references"]["filters_to_policies"][0]["state"], "unresolved")
        self.assertTrue(active["partial"])
        power_only = alert_inventory.parse_pef_filter_list(
            " 3 | enabled, pre-configured | Fan | Any | Critical | Discrete | Any | Power-off\n")[0]
        self.assertFalse(power_only["partial"])
        self.assertTrue(power_only["preconfigured"])
        self.assertTrue(power_only["sensor_number_any"])
        self.assertIsNone(power_only["policy_set"])
        power_inventory = alert_inventory.build_alert_inventory(filters=[power_only])
        self.assertEqual(power_inventory["references"]["filters_to_policies"], [])
        self.assertFalse(any("filter slot 3" in issue for issue in power_inventory["issues"]))
        self.assertTrue(inventory["partial"])

    def test_alert_inventory_adapter_bounds_output_without_secret_shaped_fields(self):
        inventory = alert_inventory.build_alert_inventory(
            info=alert_inventory.parse_pef_info(self.fixture("PEF_INFO")),
            status=alert_inventory.parse_pef_status(self.fixture("PEF_STATUS")),
            destinations=alert_inventory.parse_lan_alert_print(self.fixture("LAN_ALERTS"), channel=1),
            policies=alert_inventory.parse_pef_policy(self.fixture("PEF_POLICY")),
            filters=alert_inventory.parse_pef_filter_list(self.fixture("PEF_FILTER_LIST")))
        inventory["smtp"]["password"] = "PAR05_ADAPTER_SECRET"
        inventory["policies"][0]["community"] = "public"
        result = alert_inventory.adapt_alert_inventory(
            lambda: inventory, server="x9", driver="supermicro-x9", source="test", clock=lambda: 1.0)
        self.assertEqual(result.status, "supported")
        encoded = json.dumps(result.as_dict())
        self.assertNotIn("PAR05_ADAPTER_SECRET", encoded)
        self.assertNotIn("public", encoded)
        self.assertEqual(result.fields["delivery"], "inventory-only")
        self.assertEqual(result.fields["references"]["filters_to_policies"][0]["policies"], [1])

    def test_stderr_classification(self):
        self.assertEqual(ipmi.classify_stderr("Error: Unable to establish IPMI v2 / RMCP+ session")[0], "session")
        self.assertEqual(ipmi.classify_stderr("RAKP 2 message indicates an error : unauthorized name\n"
                                              "Error: Unable to establish IPMI v2 / RMCP+ session")[0], "auth")
        self.assertEqual(ipmi.classify_stderr("Get Auth Capabilities error")[0], "unreachable")


class ReadAdapterTest(unittest.TestCase):
    RESULT_KEYS = {"status", "operation", "provenance", "observed_at", "fields", "reason", "missing"}
    FIXTURES = Path(__file__).resolve().parent / "fixtures" / "read_adapter"

    class PowerDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def power_state(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    class ThresholdDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def threshold_inventory(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_threshold_fixture_is_supported_allowlisted_and_secret_free(self):
        fixture = self.fixture("x10-thresholds.json")
        driver = self.ThresholdDriver(fixture["raw"])
        result = threshold_inventory.read_threshold_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_threshold_policy_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-thresholds.json")
        driver = self.ThresholdDriver(fixture["raw"])
        denied = threshold_inventory.read_threshold_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = threshold_inventory.read_threshold_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    class StorageDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def storage_inventory(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_storage_fixture_is_supported_allowlisted_and_secret_free(self):
        fixture = self.fixture("x10-storage.json")
        driver = self.StorageDriver(fixture["raw"])
        result = storage_inventory.read_storage_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_storage_policy_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-storage.json")
        driver = self.StorageDriver(fixture["raw"])
        denied = storage_inventory.read_storage_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = storage_inventory.read_storage_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    class PowerInventoryDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def power_inventory(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_power_inventory_fixture_is_supported_allowlisted_and_secret_free(self):
        fixture = self.fixture("x10-power-inventory.json")
        driver = self.PowerInventoryDriver(fixture["raw"])
        result = power_inventory.read_power_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_power_inventory_policy_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-power-inventory.json")
        driver = self.PowerInventoryDriver(fixture["raw"])
        denied = power_inventory.read_power_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = power_inventory.read_power_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    class IdentityPolicyDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def identity_policy(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_identity_policy_fixture_is_supported_allowlisted_and_secret_free(self):
        fixture = self.fixture("x10-identity-policy.json")
        driver = self.IdentityPolicyDriver(fixture["raw"])
        result = identity_policy.read_identity_policy(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_identity_policy_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-identity-policy.json")
        driver = self.IdentityPolicyDriver(fixture["raw"])
        denied = identity_policy.read_identity_policy(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = identity_policy.read_identity_policy(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    class PostCodesDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def post_codes(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_post_codes_fixture_is_supported_and_allowlisted(self):
        fixture = self.fixture("x10-post-codes.json")
        driver = self.PostCodesDriver(fixture["raw"])
        result = post_codes.read_post_codes(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertEqual(driver.calls, 1)

    def test_post_codes_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-post-codes.json")
        driver = self.PostCodesDriver(fixture["raw"])
        denied = post_codes.read_post_codes(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = post_codes.read_post_codes(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    class ServiceDriver:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def service_inventory(self):
            self.calls += 1
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    def test_x10_service_fixture_is_supported_allowlisted_and_secret_free(self):
        fixture = self.fixture("x10-services.json")
        driver = self.ServiceDriver(fixture["raw"])
        result = service_inventory.read_service_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_service_inventory_policy_denial_and_capability_absence_are_bounded(self):
        fixture = self.fixture("x10-services.json")
        driver = self.ServiceDriver(fixture["raw"])
        denied = service_inventory.read_service_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = service_inventory.read_service_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    def fixture(self, name):
        return json.loads((self.FIXTURES / name).read_text())

    def power_result(self, fixture, **overrides):
        driver = self.PowerDriver(fixture.get("raw", "on"))
        result = read_adapter.read_power_state(
            driver,
            server=fixture["server"],
            driver_family=fixture["driver"],
            supported=fixture.get("supported", True),
            clock=lambda: 1700000000.25,
            **overrides,
        )
        return result, driver

    def assert_exact_result_shape(self, result):
        self.assertEqual(set(result), self.RESULT_KEYS)
        self.assertEqual(set(result["provenance"]), {"operation", "server", "driver", "source"})
        self.assertEqual(result["observed_at"], 1700000000.25)

    def test_x9_fixture_complete_read_is_supported_with_exact_keys(self):
        fixture = self.fixture("x9-power.json")
        result, driver = self.power_result(fixture)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], fixture["operation"])
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertIsNone(output["reason"])
        self.assertEqual(output["missing"], [])
        self.assertEqual(driver.calls, 1)

    def test_x10_fixture_complete_read_is_supported(self):
        fixture = self.fixture("x10-power.json")
        result, _driver = self.power_result(fixture)
        self.assertEqual(result.as_dict()["fields"], fixture["expected_fields"])
        self.assertEqual(result.status, "supported")

    def test_unsupported_fixture_is_classified_before_driver_invocation(self):
        fixture = self.fixture("unsupported-power.json")
        result, driver = self.power_result(fixture)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], fixture["expected_status"])
        self.assertEqual(output["reason"], fixture["expected_reason"])
        self.assertEqual(output["fields"], {})
        self.assertEqual(driver.calls, 0)

    def test_x9_alert_inventory_fixture_round_trips_through_the_adapter(self):
        fixture = self.fixture("x9-alert-inventory.json")
        result = alert_inventory.adapt_alert_inventory(
            lambda: fixture["raw"], server=fixture["server"], driver=fixture["driver"],
            source=fixture["source"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertNotIn("public", json.dumps(output))

    def test_policy_denial_is_classified_before_driver_invocation(self):
        fixture = self.fixture("x9-power.json")
        result, driver = self.power_result(fixture, permitted=False)
        self.assertEqual((result.status, result.reason), ("denied", "policy_denied"))
        self.assertEqual(driver.calls, 0)


    class ClockDriver:
        def __init__(self, payload):
            self.payload = payload
            self.calls = 0

        def clock_inventory(self, include_details=False):
            self.calls += 1
            return self.payload

    def clock_result(self, fixture, **overrides):
        driver = self.ClockDriver(fixture["raw"])
        result = clock_inventory.read_clock_inventory(
            driver,
            server=fixture["server"],
            driver_family=fixture["driver"],
            clock=lambda: 1700000000.25,
            **overrides,
        )
        return result, driver

    def test_x10_clock_fixture_is_supported_and_allowlisted(self):
        fixture = self.fixture("x10-clock.json")
        result, driver = self.clock_result(fixture)
        output = result.as_dict()
        self.assert_exact_result_shape(output)
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertEqual(driver.calls, 1)
        self.assertNotIn("fixture-secret", json.dumps(output))

    def test_clock_policy_denial_and_missing_clock_are_bounded(self):
        fixture = self.fixture("x10-clock.json")
        result, driver = self.clock_result(fixture, permitted=False)
        self.assertEqual((result.status, result.reason), ("denied", "policy_denied"))
        self.assertEqual(driver.calls, 0)

        payload = json.loads(json.dumps(fixture["raw"]))
        payload["clock"].pop("local_time")
        result = clock_inventory.read_clock_inventory(
            self.ClockDriver(payload), server=fixture["server"], driver_family=fixture["driver"],
            clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assertEqual((output["status"], output["reason"]), ("partial", "missing_fields"))
        self.assertEqual(output["missing"], ["clock.local_time"])
        self.assertNotIn("fixture-secret", json.dumps(output))

    def test_clock_inventory_capability_absent_invokes_no_driver(self):
        fixture = self.fixture("x10-clock.json")
        result, driver = self.clock_result(fixture, supported=False)
        self.assertEqual((result.status, result.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)


    def test_clock_capability_report_is_honored_before_driver_invocation(self):
        fixture = self.fixture("x10-clock.json")
        driver = self.ClockDriver(fixture["raw"])
        driver.capabilities = lambda: {"clock_inventory": False}
        result = clock_inventory.read_clock_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        self.assertEqual((result.status, result.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    def test_missing_required_property_is_partial_and_preserves_safe_fields(self):
        result = read_adapter.adapt_read(
            "inventory",
            lambda: {"board": "X9DRi-LN4+", "firmware": "3.91"},
            server="x9-lab", driver="supermicro-x9", source="fixture",
            allowlist={"board": True, "firmware": True, "system": True},
            required=("board", "system"), clock=lambda: 1700000000.25,
        )
        output = result.as_dict()
        self.assertEqual((output["status"], output["reason"]), ("partial", "missing_fields"))
        self.assertEqual(output["missing"], ["system"])
        self.assertEqual(output["fields"], {"board": "X9DRi-LN4+", "firmware": "3.91"})

    def test_an_empty_supported_list_is_still_supported(self):
        result = read_adapter.adapt_read(
            "users",
            lambda: {"users": []},
            server="x9-lab", driver="supermicro-x9", source="fixture",
            allowlist={"users": [{"name": True}]}, required=("users",), clock=lambda: 1700000000.25,
        )
        self.assertEqual(result.status, "supported")
        self.assertEqual(result.fields, {"users": []})

    def test_a_malformed_top_level_object_is_unavailable(self):
        result = read_adapter.adapt_read(
            "inventory", lambda: ["not", "an", "object"],
            server="x9-lab", driver="supermicro-x9", source="fixture",
            allowlist={"board": True}, clock=lambda: 1700000000.25,
        )
        self.assertEqual((result.status, result.reason, result.fields), ("unavailable", "malformed_response", {}))

    def test_driver_timeout_and_transport_failure_are_distinct(self):
        timeout = read_adapter.adapt_read(
            "power_state", lambda: (_ for _ in ()).throw(ipmi.IpmiError("timed out", "timeout")),
            server="x9-lab", driver="supermicro-x9", source="fixture", allowlist={}, clock=lambda: 1700000000.25,
        )
        unreachable = read_adapter.adapt_read(
            "power_state", lambda: (_ for _ in ()).throw(ipmi.IpmiError("no answer", "unreachable")),
            server="x9-lab", driver="supermicro-x9", source="fixture", allowlist={}, clock=lambda: 1700000000.25,
        )
        self.assertEqual((timeout.status, timeout.reason), ("unavailable", "transport_timeout"))
        self.assertEqual((unreachable.status, unreachable.reason), ("unavailable", "transport_error"))

    def test_driver_unsupported_and_privilege_denial_have_bounded_reasons(self):
        unsupported = read_adapter.adapt_read(
            "power_state", lambda: (_ for _ in ()).throw(ipmi.IpmiError("no command", "unsupported")),
            server="x9-lab", driver="supermicro-x9", source="fixture", allowlist={}, clock=lambda: 1700000000.25,
        )
        denied = read_adapter.adapt_read(
            "power_state", lambda: (_ for _ in ()).throw(ipmi.IpmiError("denied", "privilege")),
            server="x9-lab", driver="supermicro-x9", source="fixture", allowlist={}, clock=lambda: 1700000000.25,
        )
        self.assertEqual((unsupported.status, unsupported.reason), ("unsupported", "driver_unsupported"))
        self.assertEqual((denied.status, denied.reason), ("denied", "bmc_denied"))

    def test_unexpected_nested_sentinel_is_not_copied(self):
        sentinel = "PAR02_SECRET_SENTINEL"
        result = read_adapter.adapt_read(
            "inventory",
            lambda: {"board": "X10DRU", "debug": {"token": sentinel},
                     "system": {"model": "6059", "password": sentinel}},
            server="x10-lab", driver="supermicro", source="fixture",
            allowlist={"board": True, "system": {"model": True}}, clock=lambda: 1700000000.25,
        )
        rendered = json.dumps(result.as_dict())
        self.assertNotIn(sentinel, rendered)
        self.assertEqual(result.fields, {"board": "X10DRU", "system": {"model": "6059"}})

    def test_error_text_with_a_sentinel_is_reduced_to_a_reason_code(self):
        sentinel = "PAR02_SECRET_SENTINEL"
        result = read_adapter.adapt_read(
            "power_state", lambda: (_ for _ in ()).throw(ipmi.IpmiError(f"transport failed for {sentinel}", "unreachable")),
            server="x10-lab", driver="supermicro", source="fixture", allowlist={}, clock=lambda: 1700000000.25,
        )
        self.assertNotIn(sentinel, json.dumps(result.as_dict()))
        self.assertEqual(result.reason, "transport_error")

    def test_malformed_allowlisted_field_type_is_partial(self):
        result = read_adapter.adapt_read(
            "inventory", lambda: {"board": {"unexpected": "object"}},
            server="x9-lab", driver="supermicro-x9", source="fixture",
            allowlist={"board": True}, clock=lambda: 1700000000.25,
        )
        self.assertEqual((result.status, result.reason), ("partial", "malformed_fields"))
        self.assertEqual(result.fields, {})


class UnauthenticatedProbeTest(unittest.TestCase):
    def setUp(self):
        self.bmc = FakeUdpBmc(anonymous=True)
        self.addCleanup(self.bmc.close)

    def test_channel_auth_packet_checksums(self):
        packet = detect.channel_auth_packet()
        message = packet[14:]
        self.assertEqual(packet[13], len(message))
        self.assertEqual(sum(message[:3]) & 0xFF, 0)
        self.assertEqual(sum(message[3:]) & 0xFF, 0)

    def test_ping_and_channel_auth_over_udp(self):
        pong = detect.rmcp_ping("127.0.0.1", self.bmc.port, timeout=1)
        self.assertTrue(pong["ipmi_supported"])
        self.assertEqual(pong["iana"], 4542)
        auth = detect.channel_auth("127.0.0.1", self.bmc.port, timeout=1)
        self.assertTrue(auth["ipmi_v2"])
        self.assertTrue(auth["anonymous_login"])
        self.assertIn("md5", auth["auth_types"])

    def test_silent_host_reports_nothing(self):
        quiet = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        quiet.bind(("127.0.0.1", 0))
        self.addCleanup(quiet.close)
        self.assertIsNone(detect.rmcp_ping("127.0.0.1", quiet.getsockname()[1], timeout=0.2))

    def test_sweep_rejects_huge_networks(self):
        with self.assertRaises(ValueError):
            detect.sweep("10.0.0.0/16")


class ClassifyTest(unittest.TestCase):
    def test_x9_board_from_fru_is_high_confidence(self):
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "web": None, "redfish": None,
                                  "identity": {"bmc": {"manufacturer_id": 10876}, "board": "X9DRi-LN4+/X9DR3-LN4+"}})
        self.assertEqual((result["family"], result["confidence"], result["generation"]), ("supermicro-x9", "high", 9))

    def test_aten_web_without_redfish_suggests_x9(self):
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "redfish": None,
                                  "web": {"vendor": "supermicro", "firmware": "aten"}})
        self.assertEqual((result["family"], result["confidence"]), ("supermicro-x9", "medium"))

    def test_x11_board_uses_newer_supermicro_driver(self):
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "redfish": {"version": "1.0.1", "oem": []},
                                  "identity": {"bmc": {"manufacturer_id": 10876}, "board": "X11SPi-TF"}})
        self.assertEqual(result["family"], "supermicro")

    def test_other_vendors_fall_back_to_generic_ipmi(self):
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "redfish": None,
                                  "identity": {"bmc": {"manufacturer_id": 47196}, "board": "ProLiant DL360 Gen9"}})
        self.assertEqual((result["vendor"], result["family"]), ("hpe", "ipmi"))

    def test_nothing_answering_has_no_driver(self):
        self.assertIsNone(detect.classify({"ipmi": None, "redfish": None})["family"])

    def test_empty_fru_takes_the_board_from_the_bmc_product(self):
        # The lab X10DRU-XLL has an empty FRU; `mc info` still names the board.
        identity = {"bmc": {"manufacturer_id": 10876, "product": "X10DRU-XLL"}, "board": None, "fru": {}}
        result = detect.classify({"ipmi": {"ipmi_supported": True}, "redfish": {"version": "1.0.0", "oem": []},
                                  "identity": identity})
        self.assertEqual((result["family"], result["confidence"], result["generation"]), ("supermicro", "high", 10))
        self.assertIn("board X10DRU-XLL is generation X10 (from the BMC product ID)", result["evidence"])
        self.assertEqual(detect.identity_board(identity), ("X10DRU-XLL", "BMC product ID"))
        # The FRU wins when it names a board; a product name that is no board model is not used.
        self.assertEqual(detect.identity_board({**identity, "board": "X10DRU-i+"}), ("X10DRU-i+", "FRU"))
        self.assertEqual(detect.identity_board({"bmc": {"product": "Unknown (0x085C)"}}), (None, None))


class X9DriverTest(unittest.TestCase):
    def setUp(self):
        self.work = Workspace(self)
        os.environ["KVM_IPMITOOL"] = str(self.work.ipmitool)
        self.addCleanup(os.environ.pop, "KVM_IPMITOOL", None)
        self.driver = supermicro.SupermicroX9Driver(self.work.target())

    def test_pins_cipher_suite_3_and_keeps_password_out_of_argv(self):
        self.assertEqual(self.driver.power_state(), "on")
        call = self.work.read_state()["calls"][-1]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("-C") + 1], "3")
        self.assertIn("-E", argv)
        self.assertNotIn("ADMIN", [a for i, a in enumerate(argv) if argv[i - 1] != "-U"])
        self.assertEqual(call["password_env"], "ADMIN")

    def test_generic_cipher_17_fails_on_x9_then_detection_finds_3(self):
        generic = ipmi.IpmiDriver(self.work.target())
        generic.ipmi.default_cipher = 17
        generic.ipmi.interface = "lanplus"
        with self.assertRaises(ipmi.IpmiError) as caught:
            generic.power_state()
        self.assertEqual(caught.exception.kind, "session")
        identity = detect.identify(self.work.target())
        self.assertEqual(identity["cipher_suite"], 3)
        self.assertEqual(identity["board"], "X9DRi-LN4+/X9DR3-LN4+")
        self.assertEqual(identity["bmc"]["firmware"], "3.48")

    def test_wrong_password_is_reported_as_auth(self):
        driver = supermicro.SupermicroX9Driver(self.work.target(password="nope"))
        with self.assertRaises(ipmi.IpmiError) as caught:
            driver.power_state()
        self.assertEqual(caught.exception.kind, "auth")

    def test_fan_duty_needs_full_mode_and_respects_floor(self):
        with self.assertRaises(ipmi.IpmiError):
            self.driver.set_fan_duty(0, 50)  # BMC still in standard mode
        self.assertEqual(self.driver.set_fan_mode("full"), {"mode": "full", "mode_before": "standard"})
        with self.assertRaises(ipmi.IpmiError):
            self.driver.set_fan_duty(0, 10)  # below min_fan_duty 25
        result = self.driver.set_fan_duty(1, 50)
        self.assertEqual((result["register"], result["raw_duty"]), ("0x11", 128))
        self.assertEqual(self.work.read_state()["duty"], {"17": 128})
        self.assertEqual(self.driver.fan_duty(1)["percent"], 50)
        self.driver.set_fan_duty(0, 10, force_low=True)
        self.assertEqual(self.work.read_state()["duty"]["16"], 26)

    def test_x9_that_refuses_duty_writes_reports_unsupported(self):
        state = self.work.read_state()
        state["no_manual_duty"] = True
        self.work.state.write_text(json.dumps(state))
        self.driver.set_fan_mode("full")
        with self.assertRaises(ipmi.IpmiError) as caught:
            self.driver.set_fan_duty(0, 60)
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertIn("set_fan_mode", str(caught.exception))
        self.assertIn("rsp=0x82", caught.exception.detail)
        self.assertFalse(self.driver.capabilities()["fan_duty"])
        calls = len(self.work.read_state()["calls"])
        with self.assertRaises(ipmi.IpmiError) as again:
            self.driver.set_fan_duty(1, 60)  # refused without asking the BMC again
        self.assertEqual(again.exception.kind, "unsupported")
        self.assertEqual(len(self.work.read_state()["calls"]), calls)
        self.assertNotIn("duty", self.work.read_state())

    def test_x9_rejects_pue_fan_mode(self):
        with self.assertRaises(ipmi.IpmiError):
            self.driver.set_fan_mode("pue")

    def test_alert_inventory_raises_transport_or_auth_failure_when_no_read_succeeds(self):
        driver = supermicro.SupermicroX9Driver(self.work.target(password="nope"))
        with self.assertRaises(ipmi.IpmiError) as caught:
            driver.alert_inventory()
        self.assertEqual(caught.exception.kind, "auth")
        self.assertEqual(len(self.work.read_state()["calls"]), 1)

    def test_alert_inventory_uses_read_only_ipmi_commands(self):
        inventory = self.driver.alert_inventory()
        self.assertEqual(inventory["delivery"], "inventory-only")
        self.assertEqual(inventory["references"]["filters_to_policies"][0]["state"], "resolved")
        calls = [" ".join(call["argv"]) for call in self.work.read_state()["calls"]]
        self.assertTrue(any("lan alert print 1" in call for call in calls))
        self.assertTrue(any("pef policy list" in call for call in calls))
        self.assertTrue(any("pef filter list" in call for call in calls))
        self.assertFalse(any("lan alert set" in call or "test alert" in call or "pef set" in call for call in calls))

    def test_alert_inventory_merges_read_only_aten_smtp_and_alert_slots(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        driver = supermicro.SupermicroX9Driver(self.work.target(web=web.base))
        inventory = driver.alert_inventory()
        self.assertEqual(inventory["smtp"]["server"], "192.0.2.25")
        self.assertEqual(inventory["smtp"]["port"], 587)
        self.assertTrue(inventory["smtp"]["password_present"])
        slot1 = next(item for item in inventory["destinations"] if item["slot"] == 1)
        self.assertEqual(slot1["severity"], "critical")
        self.assertTrue(slot1["enabled"])
        self.assertEqual(slot1["email_address"], "alerts@example.com")
        self.assertEqual(slot1["ip_address"], "192.0.2.20")  # IPMI LAN alert detail is retained
        encoded = json.dumps(inventory)
        self.assertNotIn("PAR05_SYNTHETIC_PASSWORD", encoded)
        web_posts = [request for request in web.requests if request[0] == "POST"]
        self.assertTrue(any(request[1] == "/cgi/ipmi.cgi" and "ALERT_INFO.XML" in request[2] for request in web_posts))
        self.assertFalse(any(request[1] in ("/cgi/send_test_alert.cgi", "/cgi/config_alert.cgi", "/cgi/config_smtp.cgi")
                             for request in web_posts))

    def test_failed_ipmi_alert_reads_are_not_rebuilt_as_sources(self):
        state = self.work.read_state()
        state["fail_pef_policy_list"] = True
        self.work.state.write_text(json.dumps(state))
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        driver = supermicro.SupermicroX9Driver(self.work.target(web=web.base))
        inventory = driver.alert_inventory()
        self.assertEqual(inventory["source_errors"]["pef_policy_list"], "unsupported")
        self.assertNotIn("ipmi-pef-policy-list", inventory["sources"])
        self.assertIn("ipmi-pef-filter-list", inventory["sources"])
        self.assertEqual(inventory["policies"], [])

    def test_alert_inventory_keeps_ipmi_inventory_when_optional_aten_forms_are_absent(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        web.alert_forms = False
        driver = supermicro.SupermicroX9Driver(self.work.target(web=web.base))
        inventory = driver.alert_inventory()
        self.assertEqual(inventory["references"]["filters_to_policies"][0]["state"], "resolved")
        self.assertEqual(inventory["smtp"]["state"], "unknown")
        self.assertEqual(inventory["source_errors"]["smtp"], "failed")
        self.assertEqual(inventory["source_errors"]["aten_alert_info"], "failed")
        self.assertNotIn("aten-web-smtp", inventory["sources"])
        self.assertNotIn("aten-web-alert-info", inventory["sources"])

    def test_boot_device_and_power(self):
        initial = self.driver.boot_device()
        self.assertEqual((initial["device"], initial["device_label"]), ("pxe", "Force PXE"))
        self.assertEqual((initial["valid"], initial["persistent"], initial["efi"]), (True, False, False))
        self.driver.set_boot_device("pxe", persistent=True, efi=True)
        self.assertEqual(self.work.read_state()["bootdev"], ["pxe", "options=persistent,efiboot"])
        armed = self.driver.boot_device()
        self.assertEqual((armed["device"], armed["persistent"], armed["efi"], armed["boot_mode"]),
                         ("pxe", True, True, "efi"))
        cleared = self.driver.set_boot_device("none", persistent=True, efi=True)
        self.assertEqual((cleared["persistent"], cleared["efi"], cleared["bmc_reply"]),
                         (False, False, "boot flags invalidated"))
        self.assertEqual(self.work.read_state()["bootdev"], ["none", "flags-invalidated"])
        self.assertEqual(self.work.read_state()["calls"][-1]["argv"][-9:],
                         ["raw", "0x00", "0x08", "0x05", "0x00", "0x00", "0x00", "0x00", "0x00"])
        cleared_read = self.driver.boot_device()
        self.assertEqual((cleared_read["device"], cleared_read["valid"]), ("none", False))
        result = self.driver.power("soft")
        self.assertEqual(result["power_before"], "on")
        self.assertEqual(self.driver.power_state(), "off")

    def test_interface_falls_back_to_ipmi_15_when_rmcp_plus_fails(self):
        target = self.work.target(cipher_suite=17)
        tool = ipmi.Ipmitool(target)
        self.assertIn("Chassis Power is on", tool.run("chassis", "power", "status"))
        self.assertEqual(tool.interface, "lan")

    def test_lan_interface_mode(self):
        self.assertEqual(self.driver.lan_interface_mode()["mode"], "shared (onboard LAN1)")

    def test_lan_config_and_users_are_read_only_inventory(self):
        lan = self.driver.lan_config()
        self.assertEqual(lan["ipv4"]["address"], "192.168.67.10")
        self.assertEqual(lan["authentication"]["enable"]["operator"], ["MD2", "MD5", "PASSWORD"])
        self.assertEqual(lan["ipv6"]["static_addresses"][0]["address"], "2001:db8::10/64")
        self.assertIn("ipmi-lan6-print", lan["sources"])
        users = self.driver.users()
        self.assertEqual(users[1]["name"], "ADMIN")
        self.assertEqual(users[1]["privilege"], "ADMINISTRATOR")


class ScreenshotTest(unittest.TestCase):
    def test_incomplete_bmp_is_rejected_without_crashing_converter(self):
        with self.assertRaisesRegex(ValueError, "incomplete BMP"):
            supermicro.bmp_to_png(make_bmp(4, 2)[:-2])

    def test_bmp_to_png_keeps_pixels(self):
        png = supermicro.bmp_to_png(make_bmp(4, 2))
        self.assertTrue(png.startswith(b"\x89PNG"))
        width, height = struct.unpack(">II", png[16:24])
        self.assertEqual((width, height), (4, 2))
        idat = png.index(b"IDAT")
        length = struct.unpack(">I", png[idat - 4:idat])[0]
        raw = zlib.decompress(png[idat + 4:idat + 4 + length])
        self.assertEqual(raw[:7], b"\x00\xff\x00\x00\x00\x00\xff")  # filter byte, red, then blue

    def test_preview_through_aten_cgi(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                            "web": web.base})
        image, mime = supermicro.SupermicroX9Driver(target).screenshot(wait=3)
        self.assertEqual(mime, "image/png")
        self.assertTrue(image.startswith(b"\x89PNG"))
        paths = [request[1] for request in web.requests]
        self.assertEqual(paths[0], "/cgi/login.cgi")
        self.assertEqual(paths[-1], "/cgi/logout.cgi")

    def test_auto_web_logs_in_over_https_only(self):
        # Detection's landing-page probe tries http:// first, so web_base is usually http://.
        # The login carries the BMC password, so with web=auto it must still go over https://.
        from unittest import mock
        sessions = []

        class RecordingSession:
            def __init__(self, base, verify_tls=False, timeout=10, cert_sha256=""):
                sessions.append({"base": base, "verify_tls": verify_tls, "cert_sha256": cert_sha256})

            def request(self, path, data=None, **kwargs):
                sessions[-1].setdefault("paths", []).append(path)
                return 401, {}, b""

            def cookie(self, name):
                return None

        pin = "ab" * 32
        for values, expected in (({"web": "auto"}, ""), ({"web": "auto", "web_cert_sha256": pin}, pin),
                                 ({"web": "auto", "verify_tls": "1"}, "")):
            sessions.clear()
            target = targets.make_target("x9", {"host": "h", "user": "ADMIN", "password": "ADMIN", **values})
            driver = supermicro.SupermicroX9Driver(target, web_base="http://h")
            with mock.patch.object(supermicro.web, "Session", RecordingSession), \
                    mock.patch.object(supermicro, "local_ikvm_sessions", return_value=0), \
                    self.assertRaises(ipmi.IpmiError):
                driver.screenshot(wait=0)
            self.assertEqual([session["base"] for session in sessions], ["https://h"])
            self.assertEqual(sessions[0]["paths"], ["/cgi/login.cgi"])
            self.assertEqual(sessions[0]["cert_sha256"], expected)
            self.assertEqual(sessions[0]["verify_tls"], target["verify_tls"])

    def test_certificate_pin_needs_https(self):
        import web
        with self.assertRaisesRegex(web.WebError, "https"):
            web.Session("http://h", cert_sha256="ab" * 32)

    def test_tiny_preview_placeholder_is_not_returned_as_a_console_frame(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        web.preview_bmp = make_bmp(47, 41)
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                            "web": web.base})
        with self.assertRaisesRegex(ipmi.IpmiError, "did not produce a console preview"):
            supermicro.SupermicroX9Driver(target).screenshot(wait=1)

    def test_preview_blocked_by_the_hubs_own_console_bridge_says_so(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        web.preview_bmp = make_bmp(47, 41)
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                            "web": web.base})
        from unittest import mock
        with mock.patch.object(supermicro, "local_ikvm_sessions", return_value=1):
            with self.assertRaises(ipmi.IpmiError) as caught:
                supermicro.SupermicroX9Driver(target).screenshot(wait=1)
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn("browser BMC console", str(caught.exception))

    def test_preview_uses_the_frame_the_browser_console_shared(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                            "web": web.base})
        frames = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, frames, True)
        jpeg = b"\xff\xd8\xff\xe0" + b"\0" * 100
        supermicro.console_frame_path("127.0.0.1", frames).write_bytes(jpeg)
        from unittest import mock
        with mock.patch.dict(os.environ, {"KVM_CONSOLE_FRAMES": frames}), \
                mock.patch.object(supermicro, "local_ikvm_sessions", return_value=1):
            driver = supermicro.SupermicroX9Driver(target)
            self.assertEqual(driver.screenshot(wait=1), (jpeg, "image/jpeg"))
            self.assertEqual(driver.screenshot_source["source"], "hub browser console")
            self.assertEqual(web.requests, [], "the BMC is not asked while the console holds the iKVM")
            # A stale frame is not used: the preview is tried and the busy error explains why.
            old = time.time() - 120
            os.utime(supermicro.console_frame_path("127.0.0.1", frames), (old, old))
            web.preview_bmp = make_bmp(47, 41)
            with self.assertRaises(ipmi.IpmiError) as caught:
                driver.screenshot(wait=1)
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn("shares its frames", str(caught.exception))
        # Without a console session the BMC's own preview is used.
        self.assertIsNone(supermicro.shared_console_frame("127.0.0.1", directory=frames))
        with self.assertRaises(ValueError):
            supermicro.console_frame_path("../etc/passwd", frames)

    def test_local_ikvm_sessions_reads_established_connections(self):
        # 192.168.50.2:53504 -> 192.168.50.11:5900, once established (01) and once in TIME_WAIT (06).
        table = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
                 "   0: 0232A8C0:D100 0B32A8C0:170C 01 00000000:00000000 00:00000000 00000000  0\n"
                 "   1: 0232A8C0:D102 0B32A8C0:170C 06 00000000:00000000 00:00000000 00000000  0\n"
                 "   2: 0232A8C0:D104 0C32A8C0:170C 01 00000000:00000000 00:00000000 00000000  0\n")
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write(table)
        self.addCleanup(os.unlink, handle.name)
        self.assertEqual(supermicro.local_ikvm_sessions("192.168.50.11", proc_net_tcp=handle.name), 1)
        self.assertEqual(supermicro.local_ikvm_sessions("192.168.50.99", proc_net_tcp=handle.name), 0)
        self.assertEqual(supermicro.local_ikvm_sessions("bmc.example", proc_net_tcp=handle.name), 0)
        self.assertEqual(supermicro.local_ikvm_sessions("192.168.50.11", proc_net_tcp="/nonexistent"), 0)

    def test_bad_web_login(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "wrong",
                                            "web": web.base})
        with self.assertRaises(ipmi.IpmiError) as caught:
            supermicro.SupermicroX9Driver(target).screenshot(wait=1)
        self.assertEqual(caught.exception.kind, "auth")

    def test_web_fingerprint_spots_aten(self):
        web = FakeAtenWeb()
        self.addCleanup(web.close)
        result = detect.web_fingerprint("127.0.0.1", base=web.base)
        self.assertEqual((result["vendor"], result["firmware"]), ("supermicro", "aten"))


class ScreenTest(unittest.TestCase):
    def test_cursor_addressed_bios_screen(self):
        screen = sol.Screen()
        screen.feed("\x1b[2J\x1b[1;1H\x1b[0;37;44mAptio Setup Utility\x1b[0m\x1b[3;3HMain  Advanced"
                    "\x1b[25;1HF10: Save & Exit\x1b[3;9H\x1b[K")
        lines = screen.text().splitlines()
        self.assertEqual(lines[0], "Aptio Setup Utility")
        self.assertEqual(lines[2], "  Main")
        self.assertEqual(lines[24], "F10: Save & Exit")

    def test_scrolling_text(self):
        screen = sol.Screen(columns=20, rows=3)
        screen.feed("one\r\ntwo\r\nthree\r\nfour")
        self.assertEqual(screen.text(), "two\nthree\nfour")

    def test_unknown_key_is_refused(self):
        with self.assertRaises(ipmi.IpmiError):
            sol.encode_input(["hyper"])

    def test_line_start_tilde_escape_is_refused(self):
        for keys, text in ((["enter"], "~."), (["enter"], "~B"), ([], "~."), ([], "~B")):
            with self.subTest(keys=keys, text=text):
                with self.assertRaises(ipmi.IpmiError) as caught:
                    sol.encode_input(keys, text)
                self.assertEqual(caught.exception.kind, "invalid")

    def test_tilde_after_an_embedded_newline_is_refused(self):
        with self.assertRaises(ipmi.IpmiError) as caught:
            sol.encode_input(text="echo hi\n~.")
        self.assertEqual(caught.exception.kind, "invalid")

    def test_tilde_after_ordinary_text_is_allowed(self):
        self.assertEqual(sol.encode_input(["enter"], "echo hi~."), [b"\r", b"echo hi~."])


class SolSessionTest(unittest.TestCase):
    class Ipmitool:
        def __init__(self):
            self.runs = []

        def run(self, *args, timeout=None):
            self.runs.append(args)
            return ""

        def argv(self, *args):
            return ["ipmitool", *args], {}

    class Exited:
        pid = -1

        def poll(self):
            return 1

    def spawn_refused(self, argv, env):
        read_end, write_end = os.pipe()
        os.write(write_end, b"Info: SOL payload already active on another session\n")
        os.close(write_end)
        return self.Exited(), read_end

    def test_busy_payload_is_left_alone_without_takeover(self):
        # serial_console is a read tool: finding someone else's SOL session must not end it.
        ipmitool = self.Ipmitool()
        with self.assertRaises(ipmi.IpmiError) as caught:
            sol.session(ipmitool, seconds=0.1, settle=0.2, spawn=self.spawn_refused)
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn("takeover=true", str(caught.exception))
        self.assertNotIn(("sol", "deactivate"), ipmitool.runs)

    def test_delayed_refusal_does_not_send_input_or_deactivate(self):
        class LateExit:
            polls = 0

            def poll(self):
                self.polls += 1
                return None if self.polls == 1 else 1

        def delayed(argv, env):
            _, fd = self.spawn_refused(argv, env)
            return LateExit(), fd

        for keys in ([], ["enter"]):
            tool = self.Ipmitool()
            with self.assertRaises(ipmi.IpmiError) as error:
                sol.session(tool, keys=keys, seconds=0.1, settle=0, spawn=delayed)
            self.assertEqual(error.exception.kind, "busy")
            self.assertEqual(tool.runs, [])

    def test_takeover_ends_the_other_session(self):
        ipmitool = self.Ipmitool()
        with self.assertRaises(ipmi.IpmiError):
            sol.session(ipmitool, seconds=0.1, settle=0.2, takeover=True, spawn=self.spawn_refused)
        self.assertIn(("sol", "deactivate"), ipmitool.runs)

    def test_output_stops_at_the_byte_cap_and_closes_once(self):
        class Running:
            pid = 42
            waits = 0

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.waits += 1
                return 0

        process = Running()

        def spawn(argv, env):
            read_fd, write_fd = os.pipe()
            os.write(write_fd, b"[SOL Session operational.]\n" + b"A" * 128)
            os.close(write_fd)
            return process, read_fd

        tool = self.Ipmitool()
        with patch.object(sol.os, "killpg") as kill:
            result = sol.session(tool, settle=0, seconds=0.01, max_bytes=64, spawn=spawn)
        self.assertEqual(result["bytes"], 64)
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["text"]), 64)
        kill.assert_called_once()
        self.assertEqual(process.waits, 1)
        self.assertEqual(tool.runs, [("sol", "deactivate")])

    def test_partial_writes_are_resent_until_each_chunk_is_complete(self):
        class Running:
            pid = 44
            waits = 0

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.waits += 1
                return 0

        process = Running()
        read_fd, write_fd = os.pipe()
        os.write(write_fd, b"[SOL Session operational.]\n")
        os.close(write_fd)
        write_calls = []

        def short_write(fd, data):
            write_calls.append(bytes(data))
            return 1 if data else 0

        tool = self.Ipmitool()
        with patch.object(sol.os, "write", side_effect=short_write), patch.object(sol.os, "killpg"):
            sol.session(tool, keys=["enter"], text="abc", settle=0, seconds=0.01,
                        spawn=lambda argv, env: (process, read_fd))
        self.assertEqual(len(write_calls), len(b"\rabc"))
        self.assertEqual(process.waits, 1)
        self.assertEqual(tool.runs, [("sol", "deactivate")])

    def test_timeout_without_activation_closes_once_and_sends_nothing(self):
        class Running:
            pid = 43
            waits = 0

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.waits += 1
                return 0

        process = Running()
        read_fd, write_fd = os.pipe()
        tool = self.Ipmitool()
        try:
            with patch.object(sol.os, "killpg") as kill:
                with self.assertRaises(ipmi.IpmiError):
                    sol.session(tool, keys=["enter"], settle=0.01, seconds=0.01,
                                spawn=lambda argv, env: (process, read_fd))
            kill.assert_called_once()
        finally:
            os.close(write_fd)
        self.assertEqual(process.waits, 1)
        self.assertEqual(tool.runs, [])


class TargetsTest(unittest.TestCase):
    def test_ini_with_hub_section_and_password_file(self):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, "secret").write_text("s3cret\n")
            path = Path(temp, "targets.ini")
            path.write_text("[hub]\naudit_log = /tmp/a.jsonl\n\n[x9-lab]\nhost = 192.168.67.10\nuser = ADMIN\n"
                            "password_file = secret\naccess = control ; agent may power-cycle\n")
            path.chmod(0o600)
            config = targets.load_ini(path)
        target = config["targets"]["x9-lab"]
        self.assertEqual((target["password"], target["access"], target["driver"]), ("s3cret", "control", "auto"))
        self.assertNotIn("password", targets.public(target))

    def test_password_file_folder_and_reader_hooks(self):
        # kvm-bmc-video reads the real ini as its dynamic user: password_file is still relative
        # to /etc/kvm, and the file comes through its own validating reader.
        values = {"host": "192.168.67.10", "user": "ADMIN", "password_file": "secrets/x9-lab"}
        asked = []

        def reader(path):
            asked.append(path)
            return "s3cret\n"

        target = targets.make_target("x9-lab", values, base_dir="/etc/kvm", read_file=reader)
        self.assertEqual((target["password"], asked), ("s3cret", [Path("/etc/kvm/secrets/x9-lab")]))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "targets.ini")
            path.write_text("[x9-lab]\nhost = 192.168.67.10\nuser = ADMIN\npassword_file = secrets/x9-lab\n")
            path.chmod(0o600)
            asked.clear()
            config = targets.load_ini(path, base_dir="/etc/kvm", read_file=reader)
        self.assertEqual((config["targets"]["x9-lab"]["password"], asked),
                         ("s3cret", [Path("/etc/kvm/secrets/x9-lab")]))

        def unreadable(path):
            raise OSError("no copy")

        def refused(path):
            raise targets.ConfigError("password files must be in /etc/kvm/secrets")

        with self.assertRaisesRegex(targets.ConfigError, r"^\[x9-lab\] cannot read password_file$"):
            targets.make_target("x9-lab", values, read_file=unreadable)
        # The reader's own reason, named after the target.
        with self.assertRaisesRegex(targets.ConfigError,
                                    r"^\[x9-lab\] password files must be in /etc/kvm/secrets$"):
            targets.make_target("x9-lab", values, read_file=refused)

    @unittest.skipIf(os.name != "posix", "POSIX permission bits")
    def test_ini_mode_warning_allows_group_read_but_not_group_write_or_other_access(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "targets.ini")
            path.write_text("[x9-lab]\nhost = 192.168.67.10\nuser = ADMIN\npassword = s3cret\n")
            for mode, warned in ((0o600, False), (0o640, False), (0o660, True), (0o644, True)):
                with self.subTest(mode=oct(mode)):
                    path.chmod(mode)
                    output = io.StringIO()
                    with contextlib.redirect_stderr(output):
                        targets.load_ini(path)
                    self.assertEqual("chmod 640" in output.getvalue(), warned)

    def test_rejects_option_like_hosts_and_bad_access(self):
        with self.assertRaises(targets.ConfigError):
            targets.make_target("a", {"host": "-oProxyCommand=x"})
        with self.assertRaises(targets.ConfigError):
            targets.make_target("a", {"host": "10.0.0.1", "access": "root"})
        target = targets.make_target("a", {"host": "10.0.0.1", "user": "é" * 8})
        self.assertEqual(target["user"], "é" * 8)  # 16 UTF-8 bytes: the IPMI limit exactly
        with self.assertRaisesRegex(targets.ConfigError, "user names are at most 16 bytes"):
            targets.make_target("a", {"host": "10.0.0.1", "user": "é" * 9})  # 9 characters, 18 bytes
        target = targets.make_target("a", {"host": "10.0.0.1", "inventory_id": "target-01"})
        self.assertEqual(target["inventory_id"], "target-01")
        with self.assertRaisesRegex(targets.ConfigError, "inventory_id"):
            targets.make_target("a", {"host": "10.0.0.1", "inventory_id": "../other"})

    def test_legacy_sidecar_config(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "bmc.conf")
            path.write_text("ENABLED=1\nHOST=192.168.67.10\nUSER=ADMIN\nPASSWORD=ADMIN\nPOWER_ACTIONS=1\n")
            path.chmod(0o600)
            config = targets.load_legacy(path)
        self.assertEqual(config["targets"]["default"]["access"], "control")


class HubDetectionTest(unittest.TestCase):
    def setUp(self):
        self.work = Workspace(self)
        os.environ["KVM_IPMITOOL"] = str(self.work.ipmitool)
        self.addCleanup(os.environ.pop, "KVM_IPMITOOL", None)
        self.now = 1000.0

    def hub(self, config_targets, probes):
        return server.Hub({"targets": config_targets, "hub": {"audit_log": str(self.work.audit)}},
                          probes=probes, clock=lambda: self.now)

    def test_a_bmc_that_was_still_booting_is_detected_on_a_later_call(self):
        # After a power cut the hub can boot before the BMC: the first detection finds nothing.
        answers = [None, {"ipmi_supported": True}]
        probes = {"rmcp_ping": lambda host, port: answers.pop(0) if len(answers) > 1 else answers[0],
                  "channel_auth": lambda host, port: None, "identify": lambda target, runner: {}}
        hub = self.hub({"x9": self.work.target(redfish="off")}, probes)
        with self.assertRaises(server.ToolError) as caught:
            hub.call("server_overview", {"server": "x9"})
        self.assertIn("no BMC detected", str(caught.exception))
        self.now += hub.DETECT_RETRY_S
        overview, _ = hub.call("server_overview", {"server": "x9"})
        self.assertEqual(overview["bmc"], "ipmi")
        self.assertEqual(overview["chassis"]["power"], "on")

    def test_a_slow_detection_does_not_hold_up_other_servers(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def ping(host, port):
            if port == 9:
                entered.set()
                release.wait(20)
                return None
            return {"ipmi_supported": True}

        probes = {"rmcp_ping": ping, "channel_auth": lambda host, port: None, "identify": lambda target, runner: {}}
        hub = self.hub({"dead": self.work.target(redfish="off", ipmi_port=9),
                        "live": self.work.target(redfish="off")}, probes)
        dead = threading.Thread(target=lambda: hub.detection("dead"), daemon=True)
        dead.start()
        self.assertTrue(entered.wait(10))
        results = []
        live = threading.Thread(target=lambda: results.append(hub.call("server_overview", {"server": "live"})),
                                daemon=True)
        live.start()
        live.join(10)
        self.assertFalse(live.is_alive(), "a call to another server waited for the slow detection")
        self.assertEqual(results[0][0]["chassis"]["power"], "on")
        release.set()
        dead.join(10)

    def test_an_unreadable_audit_log_is_not_an_empty_one(self):
        hub = self.hub({}, {})
        self.assertEqual(hub.call("recent_actions", {})[0], {"actions": []})  # nothing audited yet
        self.work.audit.mkdir()
        with self.assertRaisesRegex(server.ToolError, "cannot read the audit log"):
            hub.call("recent_actions", {})


class PlanImpactTest(unittest.TestCase):
    """A plan's impact comes from every step and its arguments, not from a label (review A11)."""

    def test_any_power_change_makes_a_plan_destructive(self):
        repair = [{"tool": "set_boot_device", "args": {"server": "x9", "device": "pxe"}},
                  {"tool": "power", "args": {"server": "x9", "action": "cycle"}},
                  {"wait": {"expect_label": "userspace_login", "timeout_s": 180}}]
        self.assertEqual(server.plan_impact(repair), {"level": "control", "destructive": True})
        self.assertEqual(server.plan_impact(repair[:1] + repair[2:]), {"level": "control", "destructive": False})
        for action in server.POWER_ACTIONS:
            self.assertTrue(server.plan_impact([{"tool": "power", "arguments": {"server": "x9", "action": action}}])
                            ["destructive"], action)

    def test_arguments_and_unknown_steps_count(self):
        self.assertEqual(server.plan_impact([{"tool": "get_sensors", "args": {"server": "x9"}}]),
                         {"level": "read", "destructive": False})
        self.assertEqual(server.plan_impact([]), {"level": "read", "destructive": False})
        typed = [{"tool": "serial_console", "args": {"server": "x9", "keys": ["enter"]}}]
        self.assertEqual(server.plan_impact(typed), {"level": "control", "destructive": True})
        persistent = [{"tool": "set_boot_device", "args": {"server": "x9", "device": "disk", "persistent": True}}]
        self.assertTrue(server.plan_impact(persistent)["destructive"])
        for unknown in ([{"tool": "cmos_clear"}], [{"tool": "power", "args": "cycle"}], ["power"]):
            self.assertEqual(server.plan_impact(unknown), {"level": "full", "destructive": True}, unknown)


class McpProtocolTest(unittest.TestCase):
    """The real server.py over stdio, detecting and driving the fake X9."""

    def setUp(self):
        self.work = Workspace(self)
        self.udp = FakeUdpBmc()
        self.addCleanup(self.udp.close)
        self.web = FakeAtenWeb()
        self.addCleanup(self.web.close)
        config = self.work.dir / "targets.ini"
        config.write_text(
            f"[hub]\naudit_log = {self.work.audit}\n\n"
            f"[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\npassword = ADMIN\naccess = control\n"
            f"ipmi_port = {self.udp.port}\nweb = {self.web.base}\n\n"
            f"[ro]\nhost = 127.0.0.1\nuser = ADMIN\npassword = ADMIN\naccess = read\ndriver = supermicro-x9\n"
            f"web = off\n")
        config.chmod(0o600)
        # The fan write tools probe the sidecar's ownership evidence on loopback; a reachable
        # idle controller is what lets the writes below proceed at all.
        self.sidecar = FakeSidecar()
        self.addCleanup(self.sidecar.close)
        env = dict(os.environ, KVM_IPMITOOL=str(self.work.ipmitool), KVM_BMC_TARGETS=str(config),
                   KVM_BMC_SIDECAR_URL=self.sidecar.base)
        self.proc = subprocess.Popen([sys.executable, str(SERVICE / "server.py")], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        self.addCleanup(self.stop)
        self.next_id = 0

    def stop(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()
        self.proc.stderr.close()

    def rpc(self, method, params=None, notify=False):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notify:
            self.next_id += 1
            message["id"] = self.next_id
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        response = json.loads(self.proc.stdout.readline())
        self.assertEqual(response["id"], self.next_id)
        return response

    def call(self, name, **arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments})["result"]

    def test_session(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "test", "version": "1"}})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["capabilities"])
        self.rpc("notifications/initialized", notify=True)
        tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertTrue(tools["power"]["annotations"]["destructiveHint"])
        self.assertTrue(tools["get_sensors"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["get_bmc_users"]["annotations"]["readOnlyHint"])

        detected = self.call("detect_bmc", server="x9-lab")["structuredContent"]
        self.assertEqual(detected["family"], "supermicro-x9")
        self.assertEqual(detected["confidence"], "high")
        self.assertEqual(detected["active_driver"], "supermicro-x9")
        self.assertEqual(detected["web"]["firmware"], "aten")
        self.assertIsNone(detected["redfish"])
        self.assertTrue(detected["capabilities"]["screenshot"])

        overview = self.call("server_overview", server="x9-lab")
        self.assertFalse(overview["isError"])
        content = overview["structuredContent"]
        self.assertEqual(content["chassis"]["power"], "on")
        self.assertIn("FANA is critical", content["attention"])
        self.assertEqual(content["sensors"]["hottest"], {"name": "CPU2 Temp", "value": 41})
        self.assertEqual(len(content["recent_events"]["events"]), 2)

        network = self.call("get_bmc_network", server="x9-lab")["structuredContent"]
        self.assertEqual(network["lan"]["ipv4"]["address"], "192.168.67.10")
        self.assertEqual(network["lan"]["authentication"]["enable"]["admin"], ["MD2", "MD5", "PASSWORD"])
        self.assertNotIn("SNMP Community String", network["lan"]["fields"])
        self.assertNotIn("public", json.dumps(network))
        self.assertEqual(network["users"][1]["name"], "ADMIN")
        self.assertEqual(network["interface_mode"]["mode"], "shared (onboard LAN1)")
        self.assertEqual(network["lan"]["lan_mode"], {"mode": "shared (onboard LAN1)", "code": 1})
        users = self.call("get_bmc_users", server="x9-lab")["structuredContent"]
        self.assertEqual((users["channel"], users["count"]), (1, 2))
        self.assertEqual(users["users"][1]["privilege"], "ADMINISTRATOR")

        boot = self.call("get_boot_device", server="x9-lab")["structuredContent"]
        self.assertEqual((boot["device"], boot["device_label"]), ("pxe", "Force PXE"))
        self.assertEqual((boot["valid"], boot["persistent"], boot["efi"]), (True, False, False))
        armed = self.call("set_boot_device", server="x9-lab", device="pxe", persistent=True, efi=True)
        self.assertFalse(armed["isError"], armed)
        boot = self.call("get_boot_device", server="x9-lab")["structuredContent"]
        self.assertEqual((boot["device"], boot["persistent"], boot["efi"], boot["boot_mode"]),
                         ("pxe", True, True, "efi"))

        read_only_network = self.call("get_bmc_network", server="ro")["structuredContent"]
        self.assertEqual(read_only_network["lan"]["ipv4"]["address_source"], "Static Address")
        self.assertEqual(self.call("get_bmc_users", server="ro")["structuredContent"]["users"][1]["name"], "ADMIN")
        self.assertEqual(self.call("get_boot_device", server="ro")["structuredContent"]["device"], "pxe")
        for name, arguments in (
                ("set_boot_device", {"device": "disk"}),
                ("set_fan_mode", {"mode": "full"}),
                ("set_fan_duty", {"zone": 0, "percent": 50})):
            denied_control = self.call(name, server="ro", **arguments)
            self.assertTrue(denied_control["isError"], name)
            self.assertEqual(denied_control["structuredContent"]["kind"], "denied", name)

        power = self.call("power", server="x9-lab", action="cycle")
        self.assertFalse(power["isError"])
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["ok"]), ("power", True))

        denied = self.call("power", server="ro", action="off")
        self.assertTrue(denied["isError"])
        self.assertEqual(denied["structuredContent"]["kind"], "denied")
        self.assertEqual(self.call("get_inventory", server="ro")["structuredContent"]["fru"]["Board Mfg"],
                         "Supermicro")

        bad = self.call("power", server="x9-lab", action="explode")
        self.assertTrue(bad["isError"])
        unknown = self.rpc("tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertEqual(self.rpc("bogus/method")["error"]["code"], -32601)

        shot = self.call("console_screenshot", server="x9-lab")
        self.assertFalse(shot["isError"], shot)
        image = [item for item in shot["content"] if item["type"] == "image"][0]
        self.assertEqual(image["mimeType"], "image/png")

        fans = self.call("set_fan_mode", server="x9-lab", mode="full")["structuredContent"]
        self.assertEqual(fans["mode_before"], "standard")
        duty = self.call("set_fan_duty", server="x9-lab", zone=0, percent=50)["structuredContent"]
        self.assertEqual((duty["zone"], duty["percent"], duty["raw_duty"]), (0, 50, 128))
        state = self.work.read_state()
        state["no_manual_duty"] = True
        self.work.state.write_text(json.dumps(state))
        refused = self.call("set_fan_duty", server="x9-lab", zone=1, percent=60)
        self.assertTrue(refused["isError"])
        self.assertEqual(refused["structuredContent"]["kind"], "unsupported")
        self.assertIn("rsp=0x82", refused["structuredContent"]["detail"])
        status = self.call("get_fan_status", server="x9-lab")["structuredContent"]
        self.assertEqual(status["mode"], "full")
        self.assertEqual(len(status["fans"]), 3)
        self.assertIn("does not accept manual fan duty", status["zones"][1]["note"])

        console = self.call("serial_console", server="x9-lab", keys=["down"], seconds=1)
        self.assertFalse(console["isError"], console)
        screen = console["structuredContent"]["screen"].splitlines()
        self.assertEqual(screen[0], "Aptio Setup Utility")
        self.assertIn("> Advanced selected", screen[6])
        state = self.work.read_state()
        self.assertEqual(state["sol_input"], ["\x1b[B"])
        self.assertGreaterEqual(state["sol_deactivations"], 1)

        listed = self.call("list_servers")["structuredContent"]["servers"]
        self.assertEqual(listed[1]["board"], "X9DRi-LN4+/X9DR3-LN4+")
        self.assertNotIn("password", json.dumps(listed))
        self.assertEqual(self.call("recent_actions")["structuredContent"]["actions"][-1]["tool"], "serial_console")

    def test_fan_writes_follow_the_sidecars_ownership(self):
        engaged = {"engaged": True, "mode": "auto", "sidecar": {"host": "127.0.0.1", "stale": False}}
        self.sidecar.state = engaged
        for name, arguments in (("set_fan_mode", {"mode": "full"}),
                                ("set_fan_duty", {"zone": 0, "percent": 50})):
            refused = self.call(name, server="x9-lab", **arguments)
            self.assertTrue(refused["isError"], name)
            self.assertEqual(refused["structuredContent"]["kind"], "conflict", name)
            self.assertIn("compete", refused["structuredContent"]["error"], name)
        # Nothing reached the BMC: the mode is still the fake's initial standard.
        self.assertEqual(self.call("get_fan_status", server="x9-lab")["structuredContent"]["mode"], "standard")

        # Damaged ownership evidence blocks just the same, and so does a sidecar that never answers:
        # unknown ownership is never permission.
        self.sidecar.state = dict(engaged, engaged=False, ownership_blocked=True)
        refused = self.call("set_fan_mode", server="x9-lab", mode="full")
        self.assertEqual(refused["structuredContent"]["kind"], "conflict")
        self.assertIn("evidence is damaged", refused["structuredContent"]["error"])
        self.sidecar.state = None  # a non-dict answer is no evidence at all
        refused = self.call("set_fan_duty", server="x9-lab", zone=0, percent=50)
        self.assertEqual(refused["structuredContent"]["kind"], "conflict")
        self.assertIn("ownership is unknown", refused["structuredContent"]["error"])

        # A controller engaged on a DIFFERENT machine makes no claim on this one.
        self.sidecar.state = dict(engaged, sidecar={"host": "192.0.2.9", "stale": False})
        written = self.call("set_fan_mode", server="x9-lab", mode="full")
        self.assertFalse(written["isError"], written)

    def test_fan_write_gate_unit(self):
        target = targets.make_target("x9", {"host": "127.0.0.1", "access": "control"})
        hub = server.Hub({"targets": {"x9": target}, "hub": {"audit_log": str(self.work.audit)}})
        hub.console_audit = None
        idle = {"engaged": False, "sidecar": {"host": "127.0.0.1"}}
        with patch.object(server.fan_control, "fan_sidecar_state", return_value=idle):
            self.assertIs(hub.fan_write_gate("x9")["controlled"], False)
        with patch.object(server.fan_control, "fan_sidecar_state", return_value=None):
            with self.assertRaises(server.ToolError) as caught:
                hub.fan_write_gate("x9")
        self.assertEqual(caught.exception.kind, "conflict")
        self.assertIn("ownership is unknown", str(caught.exception))
        engaged = {"engaged": True, "sidecar": {"host": "127.0.0.1"}}
        with patch.object(server.fan_control, "fan_sidecar_state", return_value=engaged):
            with self.assertRaises(server.ToolError) as caught:
                hub.fan_write_gate("x9")
        self.assertIn("compete", str(caught.exception))


class VgaKeyboardMcpTest(unittest.TestCase):
    def test_access_audit_and_known_target(self):
        with tempfile.TemporaryDirectory() as root:
            target = targets.make_target("one", {"host": "127.0.0.1", "access": "control"})
            read_only = targets.make_target("two", {"host": "127.0.0.2", "access": "read"})
            path = Path(root) / "audit.jsonl"
            hub = server.Hub({"targets": {"one": target, "two": read_only},
                              "hub": {"audit_log": str(path)}})
            hub.console_audit = None
            args = {"server": "one", "text": "sensitive-typed-text", "keys": ["enter"]}
            with patch.object(server.vga_input, "request", return_value={
                    "delivered": True, "events_sent": 21, "verified": False}) as request:
                with self.assertRaises(server.ToolError):
                    hub.call("vga_console_input", args, caller={"name": "reader", "access": "read"})
                with self.assertRaises(server.ToolError):
                    hub.call("vga_console_input", {**args, "server": "two"})
                request.assert_not_called()
                result, _ = hub.call("vga_console_input", args, caller={"name": "operator", "access": "control"})
                request.assert_called_once_with("one", "127.0.0.1", args["text"], ["enter"])
            self.assertTrue(result["delivered"])
            self.assertFalse(result["verified"])
            audit = path.read_text()
            self.assertNotIn(args["text"], audit)
            record = json.loads(audit)
            self.assertEqual(record["arguments"]["text"], "(redacted)")
            self.assertEqual(record["result"]["events_sent"], 21)

    def test_tool_is_control_non_idempotent_and_destructive(self):
        spec = server.TOOLS_BY_NAME["vga_console_input"]
        self.assertEqual(spec["level"], "control")
        self.assertTrue(spec["annotations"]["destructiveHint"])
        self.assertFalse(spec["annotations"]["idempotentHint"])
        self.assertFalse(spec["annotations"]["readOnlyHint"])


if __name__ == "__main__":
    unittest.main()
