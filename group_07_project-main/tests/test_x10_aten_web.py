"""Supermicro X10 over the ATEN web CGI (services/kvm-mcp/aten_web.py), and detecting an X10, on fakes.

The fake X10 web server answers /cgi/op.cgi the way the X10DRU-XLL (BMC firmware 3.27) did on
2026-12-16: config_iso stores the share, mount_iso answers VMCOMCODE=001, and vm_status reports
device 0 (the CD-ROM image) as 255 while empty and 4 once mounted. vm_status's exact markup was not
captured; the fake uses the X9's vmstatus.cgi XML form, which aten_web.op_devices reads.
"""

import http.server
import json
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest import mock
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import aten_web  # noqa: E402
import detect  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import redfish  # noqa: E402
import supermicro  # noqa: E402
import targets  # noqa: E402
import vmedia  # noqa: E402
import web  # noqa: E402
from test_bmc_mcp import make_bmp  # noqa: E402
from test_bmc_vmedia import CFGCD, FakeX10Session, x10_tree  # noqa: E402

IMAGE = "smb://192.168.50.2/vmedia/ubuntu-live.iso"
OTHER = "smb://192.168.50.2/vmedia/hello-x10.iso"
FAST = {"after_unmount": 0, "after_config": 0, "mount": 0.5, "unmount": 0.5, "poll": 0.01}


class FakeX10Web(http.server.ThreadingHTTPServer):
    """The X10's ATEN web CGI: login, /cgi/op.cgi virtual media and console preview, and the stored
    share (ipmi.cgi). mount_iso answers `mount_code`; the CD reports a disk `delay` vm_status polls
    later, when `share_ok` and the stored path is one of `files`."""

    def __init__(self):
        self.requests = []
        self.cd = 255
        self.other = 255
        self.config = {"host": "", "path": "", "user": "", "pwd": ""}
        self.files = {"\\vmedia\\ubuntu-live.iso", "\\vmedia\\hello-x10.iso"}
        self.share_ok = True
        self.mount_code = "001"
        self.mount_echo = ""
        self.delay = 2
        self.pending = None
        self.status_xml = True
        self.capture_preview = False  # X10 3.27: the X9's CapturePreview.cgi is not there
        self.ipv6_malformed = False
        self.preview_bmp = make_bmp(512, 384)
        self.preview_requested = False
        super().__init__(("127.0.0.1", 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def ops(self):
        return [request[2].get("op") for request in self.requests if request[1] == "/cgi/op.cgi"]

    def op_forms(self, name):
        return [request[2] for request in self.requests if request[1] == "/cgi/op.cgi" and request[2].get("op") == name]

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body=b"", status=200, headers=None):
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authed(self):
            return "SID=x10sid" in (self.headers.get("Cookie") or "")

        def do_GET(self):
            fake = self.server
            fake.requests.append(("GET", self.path.split("?")[0], {}))
            if self.path == "/cgi/logout.cgi":
                return self.reply(b"bye")
            if self.path.startswith("/cgi/CapturePreview.cgi") and self.authed() and fake.capture_preview:
                fake.preview_requested = True
                return self.reply(b"<?xml version='1.0'?><IPMI></IPMI>")
            if self.path.startswith("/cgi/url_redirect.cgi?url_name=Snapshot") and self.authed():
                return self.reply(fake.preview_bmp if fake.preview_requested else b"",
                                  headers={"Content-Type": "image/bmp"})
            self.reply(status=404)

        def do_POST(self):
            fake = self.server
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("latin-1")
            form = dict(urllib.parse.parse_qsl(raw, keep_blank_values=True)) if "=" in raw else {}
            fake.requests.append(("POST", self.path, form))
            if self.path == "/cgi/login.cgi":
                if form == {"name": "ADMIN", "pwd": "ADMIN"}:
                    return self.reply(b"<script></script>", headers={"Set-Cookie": "SID=x10sid; path=/"})
                return self.reply(b"<html>login failed</html>")
            if not self.authed():
                return self.reply(b"<html><body>Please login</body></html>")
            if self.path == "/cgi/ipmi.cgi" and raw.startswith("VIRTUAL_MEDIA_SHARE_IMAGE.XML=(0,0)&"):
                c = fake.config
                return self.reply(f'<?xml version="1.0"?>\n<IPMI>\n<VM HOST="{c["host"]}" PATH="{c["path"]}" '
                                  f'USER="{c["user"]}" PWD="{c["pwd"]}"/>\n</IPMI>\n'.encode("latin-1"))
            if self.path == "/cgi/ipmi.cgi" and raw.startswith("CONFIG_INFO.XML=(0,0)&"):
                fixture = Path(__file__).resolve().parent / "fixtures" / "aten_network_config.xml"
                return self.reply(fixture.read_bytes())
            if self.path == "/cgi/ipmi.cgi" and raw.startswith("CONFIG_IPV6.XML=(0,0)&"):
                if fake.ipv6_malformed:
                    return self.reply(b"<IPMI><BMC_IPV6>")
                fixture = Path(__file__).resolve().parent / "fixtures" / "aten_network_ipv6.xml"
                return self.reply(fixture.read_bytes())
            if self.path != "/cgi/op.cgi":
                return self.reply(status=404)
            op = form.get("op")
            if op == "vm_status":
                if fake.pending is not None:
                    fake.pending -= 1
                    if fake.pending <= 0:
                        fake.cd, fake.pending = aten_web.OP_MOUNTED, None
                if not fake.status_xml:
                    return self.reply(b'{"status": "ok"}')
                return self.reply(f'<?xml version="1.0"?>\n<IPMI>\n<VM>\n<DEVICE ID="0" STATUS="{fake.cd}"/>\n'
                                  f'<DEVICE ID="1" STATUS="{fake.other}"/>\n</VM>\n</IPMI>\n'.encode())
            if op == "umount_iso":
                fake.cd, fake.pending = 255, None
                return self.reply(b"VMCOMCODE=001")
            if op == "config_iso":
                fake.config = {key: form.get(key, "") for key in ("host", "path", "user", "pwd")}
                return self.reply(b"ok")
            if op == "mount_iso":
                if fake.mount_code == "001" and fake.share_ok and fake.config["path"] in fake.files:
                    fake.pending = fake.delay
                return self.reply(f"VMCOMCODE={fake.mount_code}{fake.mount_echo}".encode("latin-1"))
            if op == "sys_preview":
                fake.preview_requested = True
                return self.reply(b"ok")
            self.reply(status=404)


class RecordingSession(FakeX10Session):
    """The fake X10 Redfish service, counting the GETs it answers."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gets = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is None and method in (None, "GET"):
            self.gets.append(path)
        return super().request(path, data, headers=headers, timeout=timeout, method=method)


def no_redfish_vmedia():
    """The live X10DRU-XLL's Redfish 1.0.0: systems and managers, but 404 for VM1/CfgCD and VirtualMedia."""
    resources = x10_tree(model="X10DRU-XLL", version="1.0.0")
    for path in (CFGCD, "/redfish/v1/Managers/1/VM1"):
        resources.pop(path)
    return resources


class X10WebCgiTest(unittest.TestCase):
    def setUp(self):
        self.web = FakeX10Web()
        self.addCleanup(self.web.close)
        patcher = mock.patch.dict(aten_web.OP_WAITS, FAST)
        patcher.start()
        self.addCleanup(patcher.stop)

    def target(self, **extra):
        return targets.make_target("x10", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                           "web": self.web.base, **extra})

    def driver(self, resources=None, **extra):
        """A SupermicroDriver with the fake web CGI and, unless resources is False, the fake Redfish."""
        target = self.target(**extra)
        client = None
        if resources is not False:
            self.redfish = RecordingSession(no_redfish_vmedia() if resources is None else resources)
            client = redfish.RedfishClient(target, session=self.redfish, base="https://127.0.0.1")
        return supermicro.SupermicroDriver(target, runner=lambda *args: None, redfish=client)

    def test_redfish_404_falls_back_to_the_web_cgi(self):
        driver = self.driver()
        self.assertTrue(driver.capabilities()["virtual_media"])
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "aten-web-cgi")
        self.assertIn("VM1/CfgCD", status["fallback_reason"])
        self.assertEqual(status["devices"][0], {"id": "0", "device": 0, "media_types": ["CD"], "inserted": False,
                                                "status_code": 255})
        self.assertEqual(self.web.ops(), ["vm_status"], "a status call must not mount, unmount or configure media")
        self.assertEqual(self.web.requests[0][1], "/cgi/login.cgi")
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")
        probes = len(self.redfish.gets)

        result = driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(result, {"method": "aten-web-cgi", "image": IMAGE, "inserted": True, "status_code": 4,
                                  "user_set": False, "bmc_reply": "VMCOMCODE=001",
                                  "fallback_reason": status["fallback_reason"]})
        # The sequence that booted the live X10: umount_iso, config_iso, mount_iso, then vm_status.
        self.assertEqual(self.web.ops()[1:5], ["vm_status", "umount_iso", "config_iso", "mount_iso"])
        self.assertEqual(set(self.web.ops()[5:]), {"vm_status"})
        self.assertEqual(self.web.op_forms("config_iso"), [{"op": "config_iso", "host": "192.168.50.2",
                                                             "path": "\\vmedia\\ubuntu-live.iso", "user": "",
                                                             "pwd": "", "_": ""}])
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")
        # Redfish was asked once; the driver now knows it has no virtual media.
        self.assertEqual(len(self.redfish.gets), probes)
        self.assertEqual(self.redfish.writes, [])

        status = driver.virtual_media_status()
        self.assertEqual((status["devices"][0]["id"], status["devices"][0]["device"],
                          status["devices"][0]["inserted"], status["devices"][0]["status_code"],
                          status["devices"][0]["image"]), ("0", 0, True, 4, IMAGE))
        self.assertEqual(status["share"], {"image": IMAGE, "user_set": False})
        self.assertEqual((status["devices"][1]["id"], status["devices"][1]["device"]), ("1", 1))

        ejected = driver.unmount_virtual_media()
        self.assertEqual((ejected["method"], ejected["ejected"], ejected["inserted"]), ("aten-web-cgi", IMAGE, False))
        self.assertEqual(len(self.web.op_forms("umount_iso")), 2)
        self.assertFalse(driver.virtual_media_status()["devices"][0]["inserted"])
        self.assertEqual(driver.unmount_virtual_media()["note"], "nothing was inserted")
        self.assertEqual(len(self.web.op_forms("umount_iso")), 2)

    def test_lan_config_uses_working_web_inventory_when_ipmi_is_unavailable(self):
        def failing_ipmi(argv, env, timeout, stdin):
            return types.SimpleNamespace(returncode=1, stdout="",
                                         stderr="Unable to establish IPMI v2 / RMCP+ session")

        driver = supermicro.SupermicroDriver(self.target(), runner=failing_ipmi, redfish=None)
        result = driver.lan_config()
        self.assertEqual(result["ipv4"]["address"], "192.0.2.10")
        self.assertEqual(result["hostname"], "bmc-example")
        self.assertEqual(result["management_ports"]["rmcp"], 623)
        self.assertEqual(result["IP Address"], "192.0.2.10")
        self.assertEqual(result["Subnet Mask"], "255.255.255.0")
        self.assertIn("aten-web-config", result["sources"])
        self.assertNotIn("ipmi-lan-print", result["sources"])
        self.assertEqual(self.web.ops(), [])

    def test_network_config_reads_the_aten_forms_without_mutating_network_state(self):
        driver = self.driver(resources=False)
        result = aten_web.network_config(driver)
        self.assertEqual(result["hostname"], "bmc-example")
        self.assertEqual(result["management_ports"]["rmcp"], 623)
        self.assertEqual(result["lan_mode"], {"mode": "unknown (9)", "code": 9})
        self.assertEqual(result["ipv6"]["addresses"], ["2001:db8::10/64"])
        posts = [request[2] for request in self.web.requests if request[1] == "/cgi/ipmi.cgi"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(self.web.ops(), [])
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")
        self.assertNotIn("PAR03_COMMUNITY_SENTINEL", json.dumps(result))

    def test_a_malformed_optional_ipv6_form_does_not_discard_the_primary_network_inventory(self):
        self.web.ipv6_malformed = True
        result = aten_web.network_config(self.driver(resources=False))
        self.assertEqual(result["ipv4"]["address"], "192.0.2.10")
        self.assertEqual(result["hostname"], "bmc-example")
        self.assertEqual(result["ipv6"]["addresses"], [])
        self.assertIsNone(result["ipv6"]["autoconf"])

    def test_no_redfish_at_all_goes_straight_to_the_web_cgi(self):
        driver = self.driver(resources=False)
        self.assertTrue(driver.capabilities()["virtual_media"])
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "aten-web-cgi")
        self.assertIn("no Redfish service", status["fallback_reason"])
        self.assertTrue(driver.mount_virtual_media(vmedia.parse_image(IMAGE))["inserted"])

    def test_redfish_virtual_media_still_wins_when_the_bmc_has_it(self):
        driver = self.driver(resources=x10_tree())
        self.assertEqual(driver.virtual_media_status()["method"], "redfish-smc-oem")
        self.assertEqual(self.web.requests, [])

    def test_other_redfish_errors_are_reported_without_the_web_cgi(self):
        # Only "Redfish has no virtual media" moves to the web CGI; a refused login or a timeout is reported
        # as it is, and Redfish is asked again next time.
        class Unreachable(RecordingSession):
            def request(self, path, data=None, headers=None, timeout=None, method=None):
                if path.startswith(CFGCD):
                    raise web.WebError("timed out")
                return super().request(path, data, headers=headers, timeout=timeout, method=method)

        for kind, session in (("auth", RecordingSession(no_redfish_vmedia(), errors={("GET", CFGCD): 401})),
                              ("unreachable", Unreachable(no_redfish_vmedia()))):
            with self.subTest(kind=kind):
                driver = self.driver(resources=False)
                driver.redfish = redfish.RedfishClient(driver.target, session=session, base="https://127.0.0.1")
                for _ in range(2):
                    with self.assertRaises(IpmiError) as caught:
                        driver.virtual_media_status()
                    self.assertEqual(caught.exception.kind, kind)
                self.assertIsNone(getattr(driver, "redfish_vmedia_missing", None))
                self.assertEqual(self.web.requests, [])

    def test_already_inserted_and_busy(self):
        driver = self.driver()
        driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        mounts = len(self.web.op_forms("mount_iso"))
        self.assertEqual(driver.mount_virtual_media(vmedia.parse_image(IMAGE))["note"], "this image was already inserted")
        with self.assertRaises(IpmiError) as caught:
            driver.mount_virtual_media(vmedia.parse_image(OTHER))
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn(IMAGE, str(caught.exception))
        self.assertEqual(len(self.web.op_forms("mount_iso")), mounts)

    def test_a_refused_mount_reports_the_code(self):
        self.web.mount_code = "004"
        driver = self.driver()
        with self.assertRaises(IpmiError) as caught:
            driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("VMCOMCODE=004", str(caught.exception))
        self.assertIn("not VMCOMCODE=001", str(caught.exception))
        self.assertEqual(caught.exception.detail, "VMCOMCODE=004")
        self.assertEqual(self.web.ops()[-1], "mount_iso", "no waiting for a disk after a refusal")
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")

    def test_a_share_the_bmc_cannot_mount_is_reported(self):
        self.web.share_ok = False
        with self.assertRaises(IpmiError) as caught:
            self.driver().mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("still reports no disk", str(caught.exception))

    def test_share_password_goes_to_the_bmc_only(self):
        secret = "s3cret-share-pw"
        self.web.mount_code, self.web.mount_echo = "002", f" pwd={secret}"
        driver = self.driver(vmedia_user="isoreader", vmedia_password=secret)
        with self.assertRaises(IpmiError) as caught:
            driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(self.web.config["pwd"], secret)
        self.assertNotIn(secret, str(caught.exception) + str(caught.exception.detail))
        self.assertIn("(removed)", caught.exception.detail)

    def test_an_unexpected_status_reply_is_reported(self):
        self.web.status_xml = False
        with self.assertRaises(IpmiError) as caught:
            self.driver().virtual_media_status()
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("device 0", str(caught.exception))
        self.assertEqual(caught.exception.detail, '{"status": "ok"}')

    def test_images_the_x10_cannot_use_are_refused_before_logging_in(self):
        driver = self.driver()
        for url in ("http://192.168.50.2:8001/boot-images/a.iso", "smb://hub.lan/vmedia/a.iso"):
            with self.subTest(url=url), self.assertRaises(IpmiError) as caught:
                driver.mount_virtual_media(vmedia.parse_image(url))
            self.assertEqual(caught.exception.kind, "invalid")
        self.assertEqual(self.web.requests, [])

    def test_web_off_without_redfish_virtual_media_is_unsupported(self):
        driver = self.driver(web="off")
        self.assertFalse(driver.capabilities()["screenshot"])
        with self.assertRaises(IpmiError) as caught:
            driver.virtual_media_status()
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertIn("web = off", str(caught.exception))
        self.assertEqual(self.web.requests, [])

    def test_bmc_errors(self):
        driver = self.driver(password="nope")
        with self.assertRaises(IpmiError) as caught:
            driver.virtual_media_status()
        self.assertEqual(caught.exception.kind, "auth")

    def test_screenshot_through_the_shared_preview_code(self):
        driver = self.driver()
        self.assertTrue(driver.capabilities()["screenshot"])
        with mock.patch.object(supermicro, "local_ikvm_sessions", return_value=0):
            image, mime = driver.screenshot(wait=2)
        self.assertEqual(mime, "image/png")
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.assertEqual(driver.screenshot_source, {"source": "bmc preview", "method": "aten-web-cgi"})
        self.assertIn("sys_preview", self.web.ops())
        self.assertEqual(self.web.requests[0][1], "/cgi/login.cgi")
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")

    def test_the_x9_uses_the_same_preview_and_session_code(self):
        self.web.capture_preview = True
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN",
                                            "web": self.web.base})
        driver = supermicro.SupermicroX9Driver(target)
        with mock.patch.object(supermicro, "local_ikvm_sessions", return_value=0), \
                mock.patch.object(aten_web, "screenshot", wraps=aten_web.screenshot) as shared:
            image, mime = driver.screenshot(wait=2)
        shared.assert_called_once_with(driver, 2)
        self.assertEqual(mime, "image/png")
        self.assertNotIn("sys_preview", self.web.ops(), "the X9's CapturePreview.cgi is tried first")

    def test_explicit_supermicro_driver_without_detection_offers_screenshot_and_vmedia(self):
        driver = detect.make_driver(self.target(driver="supermicro"), None, runner=lambda *args: None)
        self.assertIsInstance(driver, supermicro.SupermicroDriver)
        self.assertNotIsInstance(driver, supermicro.SupermicroX9Driver)
        caps = driver.capabilities()
        self.assertTrue(caps["virtual_media"] and caps["screenshot"])
        self.assertEqual(driver.virtual_media_status()["method"], "aten-web-cgi")


# --- detection: the X10 must come out as `supermicro`, the X9 as `supermicro-x9` -------------------

SMC = {"manufacturer_id": 10876, "manufacturer": "Super Micro Computer Inc.", "firmware": "3.27"}
ATEN = {"vendor": "supermicro", "firmware": "aten", "base": "http://10.0.0.12"}
X10_ROOT = {"version": "1.0.0", "vendor": None, "product": None, "oem": []}  # the live X10's: no Vendor


def probes(redfish=None, board=None, system=None, system_called=None):
    def redfish_system(target):
        if system_called is not None:
            system_called.append(target["host"])
        return system
    return {"rmcp_ping": lambda host, port: {"ipmi_supported": True}, "channel_auth": lambda host, port: None,
            "web": lambda *args: dict(ATEN), "redfish": lambda host, verify, base=None: redfish,
            "identify": lambda target, runner: {"bmc": dict(SMC), "board": board, "cipher_suite": 3,
                                                "interface": "lanplus", "fru": {}},
            "redfish_system": redfish_system}


TARGET = {"host": "10.0.0.12", "user": "ADMIN", "password": "x", "web": "auto", "redfish": "auto"}


class DetectX10Test(unittest.TestCase):
    def test_x10_with_its_board_name_in_the_fru(self):
        called = []
        result = detect.detect(TARGET, probes=probes(board="X10DRU-XLL", system_called=called))
        self.assertEqual((result["driver"], result["confidence"], result["generation"]), ("supermicro", "high", 10))
        self.assertEqual(called, [], "the FRU settles it; no extra Redfish call")

    def test_x10_without_a_fru_board_whose_slow_root_answered(self):
        called = []
        result = detect.detect(TARGET, probes=probes(redfish=dict(X10_ROOT), system_called=called))
        self.assertEqual((result["driver"], result["confidence"]), ("supermicro", "medium"))
        self.assertIn("Redfish 1.0.0 service root", result["evidence"])
        self.assertEqual(called, [])

    def test_the_root_probe_waits_long_enough_and_tries_again(self):
        # The live X10's root took 1.4-3.2 s; the old 4 s timeout missed it now and then.
        self.assertGreaterEqual(detect.REDFISH_TIMEOUT, 6)
        server = SlowRedfishRoot(first_delay=1.5)
        self.addCleanup(server.close)
        root = detect.redfish_root("127.0.0.1", timeout=0.5, base=server.base)
        self.assertEqual(root, {"version": "1.0.0", "vendor": None, "product": None, "oem": []})
        self.assertEqual(server.hits, 2)
        # An HTTP answer (here a 404) is final: no second try.
        missing = SlowRedfishRoot(first_delay=0, status=404)
        self.addCleanup(missing.close)
        self.assertIsNone(detect.redfish_root("127.0.0.1", timeout=0.5, base=missing.base))
        self.assertEqual(missing.hits, 1)

    def test_a_silent_host_gets_one_short_root_probe(self):
        calls = []

        def root(host, verify_tls=False, timeout=detect.REDFISH_TIMEOUT, base=None, attempts=2):
            calls.append((timeout, attempts))

        silent = {"rmcp_ping": lambda host, port: None, "channel_auth": lambda host, port: None,
                  "web": lambda *args: None}
        answering = {**probes(), "redfish": None}
        with mock.patch.object(detect, "redfish_root", root):
            detect.detect(TARGET, probes=silent)
            detect.detect(TARGET, probes=answering)
        self.assertEqual(calls, [(4, 1), (detect.REDFISH_TIMEOUT, 2)])

    def test_x10_whose_root_timed_out_but_authenticated_redfish_works(self):
        for system, confidence in (({"model": "X10DRU-XLL", "sku": None, "manufacturer": "Supermicro"}, "high"),
                                   ({"model": "Super Server", "sku": None, "manufacturer": "Supermicro"}, "medium")):
            with self.subTest(model=system["model"]):
                called = []
                result = detect.detect(TARGET, probes=probes(system=system, system_called=called))
                self.assertEqual((result["driver"], result["confidence"]), ("supermicro", confidence))
                self.assertEqual(called, ["10.0.0.12"])
                self.assertTrue(any("authenticated Redfish answered" in item for item in result["evidence"]))
                driver = detect.make_driver(targets.make_target("x10", {**TARGET, "password": "x"}), result,
                                            runner=lambda *args: None)
                self.assertEqual(driver.family, "supermicro")
                self.assertIsNotNone(driver.redfish, "the Redfish client is kept for reads and virtual media")

    def test_redfish_system_reads_systems_1(self):
        resources = x10_tree(model="X10DRU-XLL")
        resources["/redfish/v1/Systems/1/"] = {**resources["/redfish/v1/Systems/1"], "SKU": "Default string"}
        session = FakeX10Session(resources)
        factory = lambda target, timeout=None: redfish.RedfishClient(target, session=session,  # noqa: E731
                                                                     base="https://10.0.0.12")
        with mock.patch.object(detect, "RedfishClient", factory):
            self.assertEqual(detect.redfish_system(TARGET),
                             {"model": "X10DRU-XLL", "sku": "Default string", "manufacturer": None})
            # An empty or non-Redfish 200 (as an X9's web server might give) is not a Redfish answer.
            for body in ({}, {"Model": "X10DRU-XLL"}):
                session.tree["/redfish/v1/Systems/1/"] = body
                self.assertIsNone(detect.redfish_system(TARGET))
            session.tree.pop("/redfish/v1/Systems/1/")
            self.assertIsNone(detect.redfish_system(TARGET))

    def test_x9_is_unchanged(self):
        called = []
        result = detect.detect(TARGET, probes=probes(board="X9DRi-LN4+/X9DR3-LN4+", system_called=called))
        self.assertEqual((result["driver"], result["confidence"], result["generation"]), ("supermicro-x9", "high", 9))
        self.assertEqual(called, [])
        self.assertIn("no Redfish service", result["evidence"])
        # Without a FRU board, an X9 has no Redfish to answer either: still X9.
        result = detect.detect(TARGET, probes=probes(system=None, system_called=called))
        self.assertEqual((result["driver"], result["confidence"]), ("supermicro-x9", "medium"))
        self.assertEqual(called, ["10.0.0.12"])
        # No credentials or redfish = off: no authenticated call at all.
        for target in ({**TARGET, "user": ""}, {**TARGET, "redfish": "off"}):
            called.clear()
            detect.detect(target, probes=probes(system={"model": "X10DRU-XLL"}, system_called=called))
            self.assertEqual(called, [])


class SlowRedfishRoot(http.server.ThreadingHTTPServer):
    """Answers /redfish/v1/ like the X10 (RedfishVersion 1.0.0, no Vendor); the first request waits
    `first_delay` seconds first."""

    def __init__(self, first_delay, status=200):
        self.first_delay = first_delay
        self.status = status
        self.hits = 0
        self.stop = threading.Event()
        super().__init__(("127.0.0.1", 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.stop.set()
        self.shutdown()
        self.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            fake = self.server
            fake.hits += 1
            if fake.hits == 1 and fake.first_delay:
                fake.stop.wait(fake.first_delay)
            body = json.dumps({"@odata.id": "/redfish/v1/", "RedfishVersion": "1.0.0"}).encode()
            try:
                self.send_response(fake.status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass


class SupermicroErrorHandlingTest(unittest.TestCase):
    """Truncated BMP previews raise ValueError (so screenshot polling retries) and lan_config keeps
    pre-existing source_errors when the ATEN web read fails."""

    def test_bmp_to_png_raises_value_error_on_truncated_bitfields_and_palette(self):
        import struct
        bitfields_truncated = (
            b"BM" + struct.pack("<IHHI", 60, 0, 0, 54)
            + struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 16, 3, 0, 0, 0, 0, 0)
        )
        with self.assertRaises(ValueError):
            supermicro.bmp_to_png(bitfields_truncated)

        palette_truncated = (
            b"BM" + struct.pack("<IHHI", 60, 0, 0, 54)
            + struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 8, 0, 0, 0, 0, 256, 0)
        )
        with self.assertRaises(ValueError):
            supermicro.bmp_to_png(palette_truncated)

        # 8-bit BMP with a 1-entry palette (4 bytes) and a pixel referencing index 5.
        palette_oob = (
            b"BM" + struct.pack("<IHHI", 62, 0, 0, 58)
            + struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 8, 0, 4, 0, 0, 1, 0)
            + b"\x00\x00\x00\x00" + b"\x05\x00\x00\x00"
        )
        with self.assertRaises(ValueError):
            supermicro.bmp_to_png(palette_oob)

    def test_lan_config_preserves_existing_source_errors_when_web_fails(self):
        target = targets.make_target("x10", {"host": "10.0.0.10", "user": "ADMIN", "password": "pw",
                                             "web": "http://127.0.0.1:1"})
        driver = supermicro.SupermicroDriver(target, runner=lambda *args: None)
        base = {"channel": 1, "sources": ["ipmi-lan-print"], "source_errors": {"ipmi_lan6_print": "unsupported"}}
        with mock.patch("ipmi.IpmiDriver.lan_config", return_value=dict(base)), \
                mock.patch("aten_web.network_config", side_effect=IpmiError("down", "unreachable")):
            result = driver.lan_config(1)
        self.assertEqual(result["source_errors"], {"ipmi_lan6_print": "unsupported", "aten_web_config": "unreachable"})


if __name__ == "__main__":
    unittest.main()
