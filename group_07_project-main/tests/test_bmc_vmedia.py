"""BMC virtual media: image URLs and the allow list, the Supermicro X9 ATEN CGI, Redfish
VirtualMedia, the MCP tools' gating and audit, and the hub's SMB share script, all on fakes.

The fake X9 web server answers the virtual media CGIs the way Supermicro's GPL SDK for X9
firmware 3.17 shows them (vmstatus.cgi XML, uisopin.cgi's VMCOMCODE reply); nothing here has
been compared with a real BMC yet.
"""

import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services/kvm-mcp"
SCRIPT = ROOT / "scripts/bmc_vmedia_share.sh"
sys.path.insert(0, str(SERVICE))

import ipmi  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import redfish  # noqa: E402
import server  # noqa: E402
import supermicro  # noqa: E402
import targets  # noqa: E402
import vmedia  # noqa: E402

SHARE = "smb://192.168.50.2/vmedia/"
IMAGE = "smb://192.168.50.2/vmedia/ubuntu-live.iso"


# --- image URLs and the allow list ------------------------------------------------

class ImageUrlTest(unittest.TestCase):
    def test_smb_and_unc_forms(self):
        image = vmedia.parse_image(IMAGE)
        self.assertEqual((image["scheme"], image["protocol"], image["host"], image["path"]),
                         ("smb", "CIFS", "192.168.50.2", "/vmedia/ubuntu-live.iso"))
        self.assertEqual(vmedia.parse_image("\\\\192.168.50.2\\vmedia\\ubuntu-live.iso")["url"], IMAGE)
        self.assertEqual(vmedia.parse_image("cifs://h/s/a.iso")["scheme"], "smb")
        self.assertEqual(vmedia.parse_image("https://h/i/a.iso?x=1")["protocol"], "HTTPS")

    def test_refused_urls(self):
        for url in ("smb://user:pw@192.168.50.2/vmedia/a.iso", "\\\\u:p@h\\s\\a.iso", "ftp://h/a.iso",
                    "smb://h/vmedia/../etc/a.iso", "smb://h/vmedia/%2e%2e/a.iso", "smb://h/vmedia/a.txt",
                    "smb://h/vmedia/a.iso?x", "smb:///vmedia/a.iso", "", "smb://h/a\nb.iso", "x" * 600,
                    "smb://h/vmedia\\a.iso", "http://10.0.0.1:99999/vmedia/a.iso",
                    "http://10.0.0.1:notaport/vmedia/a.iso", "http://10.0.0.1/vmedia/a%00b.iso",
                    "http://10.0.0.1/vmedia/a%0ab.iso", "smb://[bad/x.iso", "smb://h:abc/x.iso",
                    "nfs://[::1/x.img"):
            with self.subTest(url=url), self.assertRaises(vmedia.ImageError):
                vmedia.parse_image(url)
        with self.assertRaises(vmedia.ImageError):
            vmedia.parse_sources("http://10.0.0.1:99999/vmedia/")

    def test_sources_match_folders_on_segment_boundaries(self):
        sources = vmedia.parse_sources(SHARE + " http://10.0.0.5:8001/boot-images/one.iso")
        allowed = lambda url: vmedia.allowed(vmedia.parse_image(url), sources)  # noqa: E731
        self.assertTrue(allowed(IMAGE))
        self.assertTrue(allowed("smb://192.168.50.2/vmedia/sub/a.iso"))
        self.assertTrue(allowed("\\\\192.168.50.2\\vmedia\\a.iso"))
        self.assertTrue(allowed("http://10.0.0.5:8001/boot-images/one.iso"))
        self.assertFalse(allowed("smb://192.168.50.2/vmedia2/a.iso"))
        self.assertFalse(allowed("smb://192.168.50.3/vmedia/a.iso"))
        self.assertFalse(allowed("http://192.168.50.2/vmedia/a.iso"))
        self.assertFalse(allowed("http://10.0.0.5:8001/boot-images/two.iso"))
        self.assertFalse(allowed("http://10.0.0.5/boot-images/one.iso"))
        self.assertFalse(vmedia.allowed(vmedia.parse_image(IMAGE), []))
        with self.assertRaises(vmedia.ImageError):
            vmedia.parse_sources("smb://u:p@h/x/")

    def test_target_config(self):
        base = {"host": "192.168.50.11", "user": "ADMIN", "password": "x"}
        self.assertEqual(targets.make_target("x9", base)["vmedia_sources"], [])
        target = targets.make_target("x9", {**base, "vmedia_sources": f"{SHARE}  https://h/isos/"})
        self.assertEqual(target["vmedia_sources"], [SHARE, "https://h/isos/"])
        with self.assertRaisesRegex(targets.ConfigError, r"\[x9\] vmedia_sources"):
            targets.make_target("x9", {**base, "vmedia_sources": "ftp://h/x/"})

    def test_memtest_image_config_validation(self):
        base = {"host": "192.168.50.11", "user": "ADMIN", "password": "x"}
        self.assertEqual(targets.make_target("x9", base)["memtest_image"], "")
        memtest = SHARE + "memtest86plus.iso"
        target = targets.make_target("x9", {**base, "vmedia_sources": SHARE, "memtest_image": memtest})
        self.assertEqual(target["memtest_image"], memtest)
        with self.assertRaisesRegex(targets.ConfigError, r"\[x9\] memtest_image must lie under vmedia_sources"):
            targets.make_target("x9", {**base, "memtest_image": memtest})
        with self.assertRaisesRegex(targets.ConfigError, r"\[x9\] memtest_image must lie under vmedia_sources"):
            targets.make_target("x9", {**base, "vmedia_sources": SHARE, "memtest_image": "smb://192.168.50.2/other/memtest.iso"})
        with self.assertRaisesRegex(targets.ConfigError, r"\[x9\] memtest_image:"):
            targets.make_target("x9", {**base, "vmedia_sources": SHARE, "memtest_image": "smb://u:p@192.168.50.2/vmedia/memtest.iso"})
        with self.assertRaisesRegex(targets.ConfigError, r"\[x9\] memtest_image:"):
            targets.make_target("x9", {**base, "vmedia_sources": SHARE, "memtest_image": SHARE + "memtest.efi"})

    def test_aten_share_form(self):
        self.assertEqual(vmedia.aten_share(vmedia.parse_image(IMAGE)), ("192.168.50.2", "\\vmedia\\ubuntu-live.iso"))
        self.assertEqual(vmedia.aten_share(vmedia.parse_image("smb://10.1.2.3/isos/deb ian/x_1$.ISO"))[1],
                         "\\isos\\deb ian\\x_1$.ISO")
        for url in ("http://10.1.2.3/isos/a.iso", "smb://hub.local/isos/a.iso", "smb://10.1.2.3/a.iso",
                    "smb://10.1.2.3/isos/a+b.iso", "smb://10.1.2.3/isos/a.img", "smb://10.1.2.3:139/isos/a.iso",
                    "smb://10.1.2.3/isos/sub//a.iso", "smb://10.1.2.3/isos/.iso"):
            with self.subTest(url=url), self.assertRaises(vmedia.ImageError):
                vmedia.aten_share(vmedia.parse_image(url))
        # Long non-.iso paths must fail immediately without catastrophic regex backtracking.
        long_img = vmedia.parse_image("smb://10.1.2.3/isos/" + "a" * 80 + ".img")
        started = time.monotonic()
        with self.assertRaises(vmedia.ImageError):
            vmedia.aten_share(long_img)
        with self.assertRaises(vmedia.ImageError):
            vmedia.x10_share(long_img)
        self.assertLess(time.monotonic() - started, 0.2)

    def test_inserted_state_normalization(self):
        self.assertEqual(vmedia.insertion_state(True, IMAGE), (True, None, None))
        self.assertEqual(vmedia.insertion_state(False, None), (False, None, None))
        inserted, state, reason = vmedia.insertion_state(False, IMAGE)
        self.assertEqual((inserted, state), (None, "contradictory"))
        self.assertIn("image", reason)
        inserted, state, reason = vmedia.insertion_state(None, None, inserted_present=False)
        self.assertEqual((inserted, state), (None, "uncertain"))
        self.assertIn("missing", reason)
        inserted, state, _ = vmedia.insertion_state("yes", None)
        self.assertEqual((inserted, state), (None, "uncertain"))
        # Supermicro's OEM CD<n> member is itself evidence of media: it exists only while mounted.
        # An explicitly empty image field contradicts that evidence instead of proving the drive empty.
        self.assertEqual(vmedia.insertion_state(None, IMAGE, inserted_present=False,
                                                presence_implies_inserted=True, image_field_present=True),
                         (True, None, None))
        inserted, state, _ = vmedia.insertion_state(None, None, inserted_present=False,
                                                    presence_implies_inserted=True, image_field_present=True)
        self.assertEqual((inserted, state), (None, "contradictory"))

    def test_aten_replies(self):
        status = '<?xml version="1.0" ?>\n<VM>\n<CODE NO="1"/>\n<DEVICE ID="1" STATUS="255"/>\n' \
                 '<DEVICE ID="2" STATUS="1"/>\n</VM>'
        self.assertEqual(vmedia.aten_status(status), {1: 255, 2: 1})
        live_x9 = '<?xml version="1.0" ?>\n<VM>\n<CODE NO="1"/>\n' \
                  '<DEVICE ID="0" STATUS="255"/>\n<DEVICE ID="1" STATUS="255"/>\n</VM>'
        self.assertEqual(vmedia.aten_status(live_x9), {0: 255, 1: 255})
        self.assertEqual(vmedia.aten_device_ids(vmedia.aten_status(live_x9)), (0, 1))
        self.assertEqual(vmedia.aten_device_ids(vmedia.aten_status(status)), (1, 2))
        for text in ('<?xml version="1.0" ?><VM><CODE NO="2"/></VM>', "<html>login</html>", "",
                     '<VM><CODE NO="1"/><DEVICE ID="1" STATUS="255"/></VM>'):
            with self.subTest(text=text), self.assertRaises(vmedia.ImageError):
                vmedia.aten_status(text)
        config = vmedia.aten_config('<?xml version="1.0"?><IPMI><VM HOST="10.1.2.3" PATH="\\isos\\a.iso" '
                                    'USER="bob" PWD="secret"/></IPMI>')
        self.assertEqual(config, {"host": "10.1.2.3", "path": "\\isos\\a.iso", "user_set": True})
        self.assertIsNone(vmedia.aten_config("<html></html>"))


# --- Supermicro X9 ------------------------------------------------------------------

class FakeAtenVirtualMedia(http.server.ThreadingHTTPServer):
    """The X9 web CGIs for virtual media. The CD-ROM reports a disk `delay` status polls after
    uisopin.cgi, and only when `share_ok` (the BMC could mount the share)."""

    def __init__(self):
        self.requests = []
        self.devices = {1: 255, 2: 255}
        self.config = {"host": "", "path": "", "user": "", "pwd": ""}
        self.share_ok = True
        self.delay = 2
        self.pending = None
        self.privilege = True
        super().__init__(("127.0.0.1", 0), self.Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def posts(self, path):
        return [request[2] for request in self.requests if request[0] == "POST" and request[1] == path]

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body=b"", headers=None):
            self.send_response(200)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.server.requests.append(("GET", self.path))
            self.reply(b"bye")

        def do_POST(self):
            fake = self.server
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("latin-1")
            fake.requests.append(("POST", self.path, body))
            if self.path == "/cgi/login.cgi":
                if body == "name=ADMIN&pwd=ADMIN":
                    return self.reply(b"<script></script>", {"Set-Cookie": "SID=vmsid; path=/"})
                return self.reply(b"<html>login failed</html>")
            if "SID=vmsid" not in (self.headers.get("Cookie") or ""):
                return self.reply(b"<html><body>Please login</body></html>")
            if self.path == "/cgi/vmstatus.cgi":
                if fake.pending is not None:
                    fake.pending -= 1
                    if fake.pending <= 0:
                        fake.devices[max(fake.devices)], fake.pending = 1, None
                devices = "".join(f'<DEVICE ID="{n}" STATUS="{s}"/>\n' for n, s in sorted(fake.devices.items()))
                return self.reply(f'<?xml version="1.0" ?>\n<VM>\n<CODE NO="1"/>\n{devices}</VM>\n'.encode(),
                                  {"Content-Type": "text/xml"})
            if self.path == "/cgi/ipmi.cgi" and body.startswith("VIRTUAL_MEDIA_SHARE_IMAGE.XML=(0,0)&"):
                c = fake.config
                return self.reply(f'<?xml version="1.0"?>\n<IPMI>\n<VM HOST="{c["host"]}" PATH="{c["path"]}" '
                                  f'USER="{c["user"]}" PWD="{c["pwd"]}"/>\n</IPMI>\n'.encode("latin-1"))
            if self.path == "/cgi/virtual_media_share_img.cgi":
                fake.config = dict(field.split("=", 1) for field in body.split("&"))
                return self.reply(b"ok")
            if self.path == "/cgi/uisopin.cgi":
                if not fake.privilege:
                    return self.reply(b"the action is not allowed due to infficient priv 2!")
                if fake.share_ok and fake.config.get("path"):
                    fake.pending = fake.delay
                return self.reply(b"VMCOMCODE=001")
            if self.path == "/cgi/uisopout.cgi":
                fake.devices[max(fake.devices)], fake.pending = 255, None
                return self.reply(b"VMCOMCODE=001")
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


class X9VirtualMediaTest(unittest.TestCase):
    def setUp(self):
        self.web = FakeAtenVirtualMedia()
        self.addCleanup(self.web.close)
        self.driver = self.make_driver(self.web.base)

    def make_driver(self, web):
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "ADMIN", "web": web})
        driver = supermicro.SupermicroX9Driver(target)
        driver.VMEDIA_POLL_S = 0.01
        return driver

    def test_capability_follows_the_web_setting(self):
        self.assertTrue(self.driver.capabilities()["virtual_media"])
        self.assertFalse(self.make_driver("off").capabilities()["virtual_media"])

    def test_status_with_no_disk(self):
        status = self.driver.virtual_media_status()
        self.assertEqual(status["method"], "aten-smb")
        self.assertEqual(status["devices"][0], {"id": "2", "device": 2, "media_types": ["CD"], "inserted": False,
                                                "status_code": 255})
        self.assertIsNone(status["share"]["image"])
        paths = [request[1] for request in self.web.requests]
        self.assertEqual(paths[0], "/cgi/login.cgi")
        self.assertEqual(paths[-1], "/cgi/logout.cgi")

    def test_mount_stores_the_share_as_a_guest_inserts_and_waits(self):
        result = self.driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(result, {"method": "aten-smb", "image": IMAGE, "inserted": True, "bmc_reply": "VMCOMCODE=001"})
        # Exactly the form the BMC's own page sends: unencoded backslashes, no user or password.
        self.assertEqual(self.web.posts("/cgi/virtual_media_share_img.cgi"),
                         ["host=192.168.50.2&path=\\vmedia\\ubuntu-live.iso&user=&pwd="])
        self.assertEqual(len(self.web.posts("/cgi/uisopin.cgi")), 1)
        self.assertGreaterEqual(len(self.web.posts("/cgi/vmstatus.cgi")), 3)
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")
        status = self.driver.virtual_media_status()
        self.assertTrue(status["devices"][0]["inserted"])
        self.assertEqual(status["share"], {"image": IMAGE, "user_set": False})

        again = self.driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(again["note"], "this image was already inserted")
        self.assertEqual(len(self.web.posts("/cgi/uisopin.cgi")), 1)
        with self.assertRaises(IpmiError) as caught:
            self.driver.mount_virtual_media(vmedia.parse_image("smb://192.168.50.2/vmedia/other.iso"))
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn(IMAGE, str(caught.exception))
        # The refusal is not a state change: the exact original attachment is still visible afterwards.
        status = self.driver.virtual_media_status()
        self.assertTrue(status["devices"][0]["inserted"])
        self.assertEqual(status["share"]["image"], IMAGE)

    def test_unmount(self):
        self.assertEqual(self.driver.unmount_virtual_media()["note"], "nothing was inserted")
        self.assertEqual(self.web.posts("/cgi/uisopout.cgi"), [])
        self.driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        result = self.driver.unmount_virtual_media()
        self.assertEqual((result["inserted"], result["ejected"]), (False, IMAGE))
        self.assertEqual(len(self.web.posts("/cgi/uisopout.cgi")), 1)
        self.assertFalse(self.driver.virtual_media_status()["devices"][0]["inserted"])

    def test_live_x9_zero_based_device_numbers(self):
        self.web.devices = {0: 255, 1: 255}
        status = self.driver.virtual_media_status()
        self.assertEqual([device["device"] for device in status["devices"]], [1, 0])
        self.assertFalse(status["devices"][0]["inserted"])
        self.assertTrue(self.driver.mount_virtual_media(vmedia.parse_image(IMAGE))["inserted"])
        self.assertTrue(self.driver.virtual_media_status()["devices"][0]["inserted"])
        self.assertFalse(self.driver.unmount_virtual_media()["inserted"])

    def test_x9_native_device_numbers_survive_normalization(self):
        # Firmware 3.17 numbers floppy/CD 1/2; the live 3.19 numbers them 0/1. Build the
        # same empty and attached states in each numbering and keep the BMC's own slot IDs.
        for devices, (floppy, cd), attached_code in (({1: 255, 2: 255}, (1, 2), 1),
                                                     ({0: 255, 1: 255}, (0, 1), 4)):
            with self.subTest(devices=devices):
                self.web.devices = dict(devices)
                self.web.requests.clear()
                empty = self.driver.virtual_media_status()
                self.assertEqual(empty["method"], "aten-smb")
                self.assertEqual([(device["id"], device["device"], device["inserted"])
                                  for device in empty["devices"]],
                                 [(str(cd), cd, False), (str(floppy), floppy, False)])
                self.web.devices[cd] = attached_code
                attached = self.driver.virtual_media_status()
                self.assertEqual((attached["devices"][0]["id"], attached["devices"][0]["device"],
                                  attached["devices"][0]["inserted"], attached["devices"][0]["status_code"]),
                                 (str(cd), cd, True, attached_code))
                mutating = {"/cgi/virtual_media_share_img.cgi", "/cgi/uisopin.cgi", "/cgi/uisopout.cgi"}
                self.assertFalse(mutating & {request[1] for request in self.web.requests})

    def test_a_share_the_bmc_cannot_mount_is_reported(self):
        self.web.share_ok = False
        with self.assertRaises(IpmiError) as caught:
            self.driver.mount_virtual_media(vmedia.parse_image(IMAGE), wait=0.2)
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("SMB1", str(caught.exception))
        self.assertEqual(caught.exception.detail, "VMCOMCODE=001")
        self.assertEqual(self.web.requests[-1][1], "/cgi/logout.cgi")

    def test_insufficient_bmc_privilege(self):
        self.web.privilege = False
        with self.assertRaises(IpmiError) as caught:
            self.driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(caught.exception.kind, "privilege")

    def test_images_the_x9_cannot_use_are_refused_before_logging_in(self):
        for url in ("http://192.168.50.2:8001/boot-images/a.iso", "smb://hub.lan/vmedia/a.iso",
                    "smb://192.168.50.2/vmedia/a+b.iso"):
            with self.subTest(url=url), self.assertRaises(IpmiError) as caught:
                self.driver.mount_virtual_media(vmedia.parse_image(url))
            self.assertEqual(caught.exception.kind, "invalid")
        self.assertEqual(self.web.requests, [])

    def test_bad_login(self):
        target = targets.make_target("x9", {"host": "127.0.0.1", "user": "ADMIN", "password": "nope",
                                            "web": self.web.base})
        with self.assertRaises(IpmiError) as caught:
            supermicro.SupermicroX9Driver(target).virtual_media_status()
        self.assertEqual(caught.exception.kind, "auth")


# --- Redfish ------------------------------------------------------------------------

def tree(actions=True, inserted=None, where="manager"):
    owner = "/redfish/v1/Managers/1" if where == "manager" else "/redfish/v1/Systems/1"
    cd = {"@odata.id": owner + "/VirtualMedia/CD1", "Id": "CD1", "Name": "Virtual CD", "MediaTypes": ["CD", "DVD"],
          "Image": inserted, "Inserted": bool(inserted), "WriteProtected": True, "ConnectedVia": "NotConnected"}
    if actions:
        cd["Actions"] = {"#VirtualMedia.InsertMedia": {"target": cd["@odata.id"] + "/Actions/VirtualMedia.InsertMedia"},
                         "#VirtualMedia.EjectMedia": {"target": cd["@odata.id"] + "/Actions/VirtualMedia.EjectMedia"}}
    usb = {"@odata.id": owner + "/VirtualMedia/USB1", "Id": "USB1", "MediaTypes": ["USBStick"], "Image": None,
           "Inserted": False}
    resources = {
        "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
        "/redfish/v1/Managers/1": {"@odata.id": "/redfish/v1/Managers/1"},
        "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
        "/redfish/v1/Systems/1": {"@odata.id": "/redfish/v1/Systems/1"},
        owner + "/VirtualMedia": {"Members": [{"@odata.id": usb["@odata.id"]}, {"@odata.id": cd["@odata.id"]}]},
        usb["@odata.id"]: usb, cd["@odata.id"]: cd,
    }
    resources[owner]["VirtualMedia"] = {"@odata.id": owner + "/VirtualMedia"}
    return resources


class VirtualMediaSession:
    """A Redfish service that acts on InsertMedia, EjectMedia and PATCH like a BMC would.
    `reject_options` answers 400 to an InsertMedia with more than Image."""

    def __init__(self, resources, reject_options=False, ignore_actions=False):
        self.tree = resources
        self.reject_options = reject_options
        self.ignore_actions = ignore_actions
        self.writes = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is None:
            if path not in self.tree:
                return 404, {}, b"{}"
            return 200, {}, json.dumps(self.tree[path]).encode()
        body = json.loads(data)
        self.writes.append((method or "POST", path, body))
        if path.endswith("/Actions/VirtualMedia.InsertMedia"):
            if self.reject_options and set(body) != {"Image"}:
                return 400, {}, json.dumps({"error": {"message": "Unknown property TransferProtocolType"}}).encode()
            if not self.ignore_actions:
                member = self.tree[path.rsplit("/Actions/", 1)[0]]
                member.update(Image=body["Image"], Inserted=True)
        elif path.endswith("/Actions/VirtualMedia.EjectMedia"):
            if not self.ignore_actions:
                self.tree[path.rsplit("/Actions/", 1)[0]].update(Image=None, Inserted=False)
        elif method == "PATCH":
            self.tree[path].update(body)
        return 204, {}, b""


class RedirectingVirtualMediaSession(VirtualMediaSession):
    """Firmware whose canonical resource spellings carry a trailing slash."""

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is None and method in (None, "GET"):
            if path == "/redfish/v1/":
                return super().request(path, data, headers=headers, timeout=timeout, method=method)
            if not path.endswith("/"):
                return 301, {"Location": "https://10.0.0.9" + path + "/"}, b""
            return super().request(path[:-1] or "/", data, headers=headers, timeout=timeout, method=method)
        if method == "PATCH":
            body = json.loads(data)
            self.writes.append((method, path, body))
            if not path.endswith("/"):
                return 301, {"Location": "https://10.0.0.9" + path + "/"}, b""
            self.tree[path[:-1]].update(body)
            return 204, {}, b""
        return super().request(path, data, headers=headers, timeout=timeout, method=method)


def rf_client(session):
    return redfish.RedfishClient({"host": "10.0.0.9", "user": "a", "password": "b"}, session=session,
                                 base="https://10.0.0.9")


class RedfishVirtualMediaTest(unittest.TestCase):
    def test_accepted_actions_must_reach_the_requested_state(self):
        session = VirtualMediaSession(tree(), ignore_actions=True)
        client = rf_client(session)
        with self.assertRaises(IpmiError) as caught:
            redfish.insert_media(client, vmedia.parse_image("https://10.0.0.5/a.iso"), wait=0)
        self.assertEqual(caught.exception.kind, "failed")

        member = session.tree["/redfish/v1/Managers/1/VirtualMedia/CD1"]
        member.update(Image="https://10.0.0.5/a.iso", Inserted=True)
        with self.assertRaises(IpmiError) as caught:
            redfish.eject_media(client, wait=0)
        self.assertEqual(caught.exception.kind, "failed")

    def test_an_acknowledged_action_without_boolean_final_state_is_not_success(self):
        class UncertainAfterInsert(VirtualMediaSession):
            def request(self, path, data=None, headers=None, timeout=None, method=None):
                if data is not None and path.endswith("/Actions/VirtualMedia.InsertMedia"):
                    body = json.loads(data)
                    self.writes.append((method or "POST", path, body))
                    member = self.tree[path.rsplit("/Actions/", 1)[0]]
                    member.update(Image=body["Image"])
                    member.pop("Inserted", None)
                    return 204, {}, b""
                return super().request(path, data, headers=headers, timeout=timeout, method=method)

        session = UncertainAfterInsert(tree())
        with self.assertRaises(IpmiError) as caught:
            redfish.insert_media(rf_client(session), vmedia.parse_image("https://10.0.0.5/a.iso"), wait=0)
        self.assertEqual(caught.exception.kind, "unavailable")
        self.assertIn("uncertain", str(caught.exception))
        self.assertEqual(len(session.writes), 1, "the accepted write is not retried while its outcome is uncertain")

    def test_status_lists_every_device(self):
        status = redfish.virtual_media_status(rf_client(VirtualMediaSession(tree())))
        self.assertEqual(status["method"], "redfish")
        self.assertEqual([device["id"] for device in status["devices"]], ["USB1", "CD1"])
        self.assertEqual(status["devices"][1]["media_types"], ["CD", "DVD"])
        self.assertFalse(status["devices"][1]["inserted"])
        self.assertEqual([device["resource"] for device in status["devices"]],
                         ["/redfish/v1/Managers/1/VirtualMedia/USB1",
                          "/redfish/v1/Managers/1/VirtualMedia/CD1"])

    def test_missing_malformed_or_contradictory_inserted_state_is_unknown(self):
        cases = []
        missing = tree()
        missing["/redfish/v1/Managers/1/VirtualMedia/CD1"].pop("Inserted")
        cases.append(("missing", missing, "uncertain"))
        malformed = tree()
        malformed["/redfish/v1/Managers/1/VirtualMedia/CD1"]["Inserted"] = "yes"
        cases.append(("malformed", malformed, "uncertain"))
        contradictory = tree(inserted=IMAGE)
        contradictory["/redfish/v1/Managers/1/VirtualMedia/CD1"]["Inserted"] = False
        cases.append(("contradictory", contradictory, "contradictory"))
        for name, resources, expected in cases:
            with self.subTest(name=name):
                session = VirtualMediaSession(resources)
                client = rf_client(session)
                status = redfish.virtual_media_status(client)
                cd = next(device for device in status["devices"] if device["id"] == "CD1")
                self.assertIsNone(cd["inserted"])
                self.assertEqual(cd["state"], expected)
                self.assertTrue(cd["state_reason"])
                for operation in (lambda: redfish.insert_media(client, vmedia.parse_image(IMAGE), wait=0),
                                  lambda: redfish.eject_media(client, wait=0)):
                    with self.assertRaises(IpmiError) as caught:
                        operation()
                    self.assertEqual(caught.exception.kind, "unavailable")
                self.assertEqual(session.writes, [])

    def test_a_linked_member_that_cannot_be_read_is_unavailable_not_empty(self):
        resources = tree()
        cd_path = "/redfish/v1/Managers/1/VirtualMedia/CD1"
        del resources[cd_path]
        session = VirtualMediaSession(resources)
        client = rf_client(session)
        status = redfish.virtual_media_status(client)
        cd = next(device for device in status["devices"] if device["id"] == "CD1")
        self.assertEqual((cd["resource"], cd["state"]), (cd_path, "unavailable"))
        self.assertIsNone(cd["inserted"])
        self.assertIn(cd_path, cd["state_reason"])
        for operation in (lambda: redfish.insert_media(client, vmedia.parse_image(IMAGE), wait=0),
                          lambda: redfish.eject_media(client, wait=0)):
            with self.assertRaises(IpmiError) as caught:
                operation()
            self.assertEqual(caught.exception.kind, "unavailable")
        self.assertEqual(session.writes, [])

        class ErroringMember(VirtualMediaSession):
            def request(self, path, data=None, headers=None, timeout=None, method=None):
                if data is None and path == cd_path:
                    return 500, {}, json.dumps({"error": {"message": "member backend failed"}}).encode()
                return super().request(path, data, headers=headers, timeout=timeout, method=method)

        status = redfish.virtual_media_status(rf_client(ErroringMember(tree())))
        cd = next(device for device in status["devices"] if device["id"] == "CD1")
        self.assertEqual((cd["inserted"], cd["state"]), (None, "unavailable"))
        self.assertIn("member backend failed", cd["state_reason"])

    def test_insert_and_eject_through_the_actions(self):
        session = VirtualMediaSession(tree())
        client = rf_client(session)
        url = "https://10.0.0.5/isos/a.iso"
        result = redfish.insert_media(client, vmedia.parse_image(url))
        self.assertEqual((result["device"], result["image"], result["inserted"]), ("CD1", url, True))
        self.assertEqual(session.writes[-1], ("POST", "/redfish/v1/Managers/1/VirtualMedia/CD1/Actions/"
                                              "VirtualMedia.InsertMedia",
                                              {"Image": url, "Inserted": True, "WriteProtected": True,
                                               "TransferProtocolType": "HTTPS"}))
        self.assertEqual(redfish.insert_media(client, vmedia.parse_image(url))["note"],
                         "this image was already inserted")
        with self.assertRaises(IpmiError) as caught:
            redfish.insert_media(client, vmedia.parse_image("https://10.0.0.5/isos/b.iso"))
        self.assertEqual(caught.exception.kind, "busy")
        status = redfish.virtual_media_status(client)
        cd = next(device for device in status["devices"] if device["id"] == "CD1")
        self.assertEqual((cd["inserted"], cd["image"]), (True, url))
        ejected = redfish.eject_media(client)
        self.assertEqual((ejected["ejected"], ejected["inserted"]), (url, False))
        self.assertEqual(session.writes[-1][1:], ("/redfish/v1/Managers/1/VirtualMedia/CD1/Actions/"
                                                  "VirtualMedia.EjectMedia", {}))
        self.assertEqual(redfish.eject_media(client)["note"], "nothing was inserted")

    def test_older_services_get_the_image_alone_or_a_patch(self):
        session = VirtualMediaSession(tree(), reject_options=True)
        result = redfish.insert_media(rf_client(session), vmedia.parse_image("smb://10.0.0.5/isos/a.iso"))
        self.assertTrue(result["inserted"])
        self.assertEqual(session.writes[-1][2], {"Image": "smb://10.0.0.5/isos/a.iso"})

        session = VirtualMediaSession(tree(actions=False))
        client = rf_client(session)
        redfish.insert_media(client, vmedia.parse_image("http://10.0.0.5/a.iso"))
        self.assertEqual(session.writes[-1], ("PATCH", "/redfish/v1/Managers/1/VirtualMedia/CD1",
                                              {"Image": "http://10.0.0.5/a.iso", "Inserted": True}))
        redfish.eject_media(client)
        self.assertEqual(session.writes[-1], ("PATCH", "/redfish/v1/Managers/1/VirtualMedia/CD1",
                                              {"Image": None, "Inserted": False}))

    def test_patch_uses_the_same_origin_resource_found_through_a_get_redirect(self):
        session = RedirectingVirtualMediaSession(tree(actions=False))
        client = rf_client(session)
        image = "http://10.0.0.5/a.iso"
        redfish.insert_media(client, vmedia.parse_image(image))
        original = "/redfish/v1/Managers/1/VirtualMedia/CD1"
        self.assertEqual(session.writes[-2:], [
            ("PATCH", original, {"Image": image, "Inserted": True}),
            ("PATCH", original + "/", {"Image": image, "Inserted": True})])
        redfish.eject_media(client)
        self.assertEqual(session.writes[-2:], [
            ("PATCH", original, {"Image": None, "Inserted": False}),
            ("PATCH", original + "/", {"Image": None, "Inserted": False})])
        status = redfish.virtual_media_status(client)
        cd = next(device for device in status["devices"] if device["id"] == "CD1")
        self.assertEqual(cd["resource"], "/redfish/v1/Managers/1/VirtualMedia/CD1")

    def test_virtual_media_under_the_system(self):
        status = redfish.virtual_media_status(rf_client(VirtualMediaSession(tree(where="system"))))
        self.assertEqual(status["devices"][1]["id"], "CD1")

    def test_no_virtual_media(self):
        resources = tree()
        del resources["/redfish/v1/Managers/1"]["VirtualMedia"]
        with self.assertRaises(IpmiError) as caught:
            redfish.virtual_media_status(rf_client(VirtualMediaSession(resources)))
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_drivers(self):
        target = {"host": "10.0.0.9", "user": "a", "password": "b"}
        self.assertTrue(redfish.RedfishDriver(target, client=rf_client(VirtualMediaSession(tree())))
                        .capabilities()["virtual_media"])
        bare = ipmi.IpmiDriver(target, runner=lambda *args: None)
        self.assertFalse(bare.capabilities()["virtual_media"])
        with self.assertRaises(IpmiError) as caught:
            bare.virtual_media_status()
        self.assertEqual(caught.exception.kind, "unsupported")
        beside = ipmi.IpmiDriver(target, runner=lambda *args: None, redfish=rf_client(VirtualMediaSession(tree())))
        self.assertTrue(beside.capabilities()["virtual_media"])
        self.assertTrue(beside.mount_virtual_media(vmedia.parse_image("http://h/a.iso"))["inserted"])
        self.assertFalse(beside.unmount_virtual_media()["inserted"])


# --- Supermicro X10: the OEM VM1/CfgCD interface (Redfish 1.0 firmware) -------------------

SHARE_PASSWORD = "s3cret-share-pw"
CFGCD = "/redfish/v1/Managers/1/VM1/CfgCD"
MOUNT = CFGCD + "/Actions/IsoConfig.Mount"
UNMOUNT = CFGCD + "/Actions/IsoConfig.UnMount"


def x10_tree(standard=False, actions=True, model="X10DRU-i+", version="1.0.1"):
    """An X10's Redfish 1.0 tree: VM1/CfgCD and no VirtualMedia (FAQ 33539), or both with `standard`.
    The CfgCD fields and the CD1 member are this code's assumptions, not a capture from a real X10."""
    resources = tree() if standard else {
        "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
        "/redfish/v1/Managers/1": {"@odata.id": "/redfish/v1/Managers/1"},
        "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
        "/redfish/v1/Systems/1": {"@odata.id": "/redfish/v1/Systems/1"}}
    resources["/redfish/v1"] = {"RedfishVersion": version}
    resources["/redfish/v1/Systems/1"]["Model"] = model
    resources["/redfish/v1/Managers/1/VM1"] = {"Members": [{"@odata.id": CFGCD}]}
    resources[CFGCD] = {"@odata.id": CFGCD, "Id": "Config CD", "Host": "", "Path": "", "Username": "",
                        "Password": ""}
    if actions:
        resources[CFGCD]["Actions"] = {"#IsoConfig.Mount": {"target": MOUNT}, "#IsoConfig.UnMount": {"target": UNMOUNT}}
    return resources


def x10_cd(resources, member=None, resource=True):
    """Link VM1/CD1 in the fake X10's collection, optionally with the member resource itself."""
    cd = "/redfish/v1/Managers/1/VM1/CD1"
    link = {"@odata.id": cd}
    if link not in resources["/redfish/v1/Managers/1/VM1"]["Members"]:
        resources["/redfish/v1/Managers/1/VM1"]["Members"].append(link)
    if resource:
        resources[cd] = {"@odata.id": cd, "Id": "CD1", "Name": "Virtual CD"} if member is None else member
    return cd


class FakeX10Session:
    """A Redfish 1.0 Supermicro BMC's VM1: PATCH stores the share, IsoConfig.Mount adds a VM1/CD1 member
    when the file is on its share, IsoConfig.UnMount removes it. `errors` maps (method, path) to an HTTP
    status (and optional body) the BMC answers instead; `require_if_match` answers a PATCH without
    If-Match with 428, as X11 firmware does."""

    def __init__(self, resources, files=("/vmedia/ubuntu-live.iso",), errors=None, require_if_match=False):
        self.tree = resources
        self.files = set(files)
        self.errors = dict(errors or {})
        self.require_if_match = require_if_match
        self.writes = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        verb = method or ("POST" if data is not None else "GET")
        if (verb, path) in self.errors:
            error = self.errors[(verb, path)]
            status, body = error if isinstance(error, tuple) else (error, {})
            return status, {}, json.dumps(body).encode()
        if data is None:
            if path not in self.tree:
                return 404, {}, b"{}"
            return 200, {"ETag": '"1"'}, json.dumps(self.tree[path]).encode()
        body = json.loads(data)
        self.writes.append((verb, path, body, dict(headers or {})))
        if path not in self.tree and verb == "PATCH" or path not in (MOUNT, UNMOUNT) and verb == "POST":
            return 404, {}, b"{}"
        if verb == "PATCH":
            if self.require_if_match and "If-Match" not in (headers or {}):
                return 428, {}, b"{}"
            self.tree[path].update(body)
            return 200, {}, b"{}"
        members = self.tree["/redfish/v1/Managers/1/VM1"]["Members"]
        cd = "/redfish/v1/Managers/1/VM1/CD1"
        if path == MOUNT:
            config = self.tree[CFGCD]
            if config["Path"].replace("\\", "/") in self.files and config["Host"]:
                self.tree[cd] = {"@odata.id": cd, "Id": "CD1", "Name": "Virtual CD"}
                if {"@odata.id": cd} not in members:
                    members.append({"@odata.id": cd})
        else:
            self.tree.pop(cd, None)
            members[:] = [member for member in members if member["@odata.id"] != cd]
        return 204, {}, b""


class RedirectingX10Session(FakeX10Session):
    """X10 firmware that redirects every GET once to its trailing-slash URL."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = []

    def request(self, path, data=None, headers=None, timeout=None, method=None):
        if data is None and method in (None, "GET"):
            self.reads.append(path)
            if path != "/" and not path.endswith("/"):
                return 301, {"Location": "https://10.0.0.10" + path + "/"}, b""
            if path.endswith("/"):
                return super().request(path[:-1] or "/", data, headers=headers, timeout=timeout, method=method)
        return super().request(path, data, headers=headers, timeout=timeout, method=method)


def x10_target(**extra):
    return {"host": "10.0.0.10", "user": "ADMIN", "password": "bmc-pw", **extra}


def x10_client(session, **extra):
    return redfish.RedfishClient(x10_target(**extra), session=session, base="https://10.0.0.10")


def x10_driver(session, board=None, **extra):
    driver = supermicro.SupermicroDriver(x10_target(**extra), runner=lambda *args: None,
                                         redfish=x10_client(session, **extra))
    driver.board = board
    return driver


class X10OemVirtualMediaTest(unittest.TestCase):
    def test_share_form(self):
        self.assertEqual(vmedia.x10_share(vmedia.parse_image(IMAGE)), ("192.168.50.2", "\\vmedia\\ubuntu-live.iso"))
        self.assertEqual(vmedia.x10_share(vmedia.parse_image("smb://10.0.0.5/isos/sub/a b.iso"))[1],
                         "\\isos\\sub\\a b.iso")
        for url in ("https://10.0.0.5/isos/a.iso", "nfs://10.0.0.5/isos/a.iso", "smb://filer/isos/a.iso",
                    "smb://10.0.0.5:4455/isos/a.iso", "smb://10.0.0.5/a.iso", "smb://10.0.0.5/isos/a.img",
                    "smb://10.0.0.5/isos/a%26b.iso"):
            with self.subTest(url=url), self.assertRaises(vmedia.ImageError):
                vmedia.x10_share(vmedia.parse_image(url))

    def test_status_mount_and_unmount(self):
        session = FakeX10Session(x10_tree())
        driver = x10_driver(session)
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "redfish-smc-oem")
        self.assertFalse(status["devices"][0]["inserted"])
        self.assertEqual(status["share"], {"image": None, "user_set": False})

        result = driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual((result["image"], result["inserted"], result["user_set"]), (IMAGE, True, False))
        patch, mount = session.writes
        self.assertEqual(patch[:3], ("PATCH", CFGCD, {"Host": "192.168.50.2", "Path": "\\vmedia\\ubuntu-live.iso",
                                                      "Username": "", "Password": ""}))
        self.assertEqual(mount[:3], ("POST", MOUNT, {}))

        status = driver.virtual_media_status()
        self.assertEqual([(device["id"], device["inserted"]) for device in status["devices"]], [("CD1", True)])
        self.assertEqual(status["share"]["image"], IMAGE)

        ejected = driver.unmount_virtual_media()
        self.assertEqual((ejected["ejected"], ejected["inserted"]), (IMAGE, False))
        self.assertEqual(session.writes[-1][:3], ("POST", UNMOUNT, {}))
        self.assertEqual(driver.unmount_virtual_media()["note"], "nothing was inserted")
        self.assertEqual(len(session.writes), 3)

    def test_action_targets_default_to_the_faq_paths(self):
        session = FakeX10Session(x10_tree(actions=False))
        driver = x10_driver(session)
        driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        driver.unmount_virtual_media()
        self.assertEqual([write[1] for write in session.writes], [CFGCD, MOUNT, UNMOUNT])

    def test_already_mounted(self):
        session = FakeX10Session(x10_tree(), files=("/vmedia/ubuntu-live.iso", "/vmedia/other.iso"))
        driver = x10_driver(session)
        driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        writes = len(session.writes)
        self.assertEqual(driver.mount_virtual_media(vmedia.parse_image(IMAGE))["note"],
                         "this image was already inserted")
        with self.assertRaises(IpmiError) as caught:
            driver.mount_virtual_media(vmedia.parse_image("smb://192.168.50.2/vmedia/other.iso"))
        self.assertEqual(caught.exception.kind, "busy")
        self.assertIn(IMAGE, str(caught.exception))
        self.assertEqual(len(session.writes), writes)
        # The X10 OEM status must still expose the exact original image after the refusal.
        status = driver.virtual_media_status()
        self.assertEqual([(device["id"], device["inserted"]) for device in status["devices"]], [("CD1", True)])
        self.assertEqual(status["share"]["image"], IMAGE)

    def test_oem_sparse_member_omits_fields_but_keeps_collection_identity(self):
        resources = x10_tree()
        cd = x10_cd(resources, member={"Name": "Virtual CD"})
        session = FakeX10Session(resources)
        status = x10_driver(session).virtual_media_status()
        self.assertEqual(status["method"], "redfish-smc-oem")
        self.assertEqual(len(status["devices"]), 1)
        device = status["devices"][0]
        # VM1/CD<n> exists only while mounted, so its presence is positive inserted evidence even
        # when this sparse firmware reply omits Id, Inserted and Image. The collection link remains
        # the identifier a later read or write uses, whether or not the member repeats @odata.id.
        self.assertEqual((device["id"], device["resource"]), ("CD1", cd))
        self.assertEqual((device["inserted"], device["image"]), (True, None))
        self.assertNotIn("state", device)
        self.assertEqual(session.writes, [])

    def test_oem_inserted_empty_and_contradictory_states_are_distinct(self):
        resources = x10_tree()
        cd = x10_cd(resources, member={"@odata.id": "/redfish/v1/Managers/1/VM1/CD1", "Id": "CD1",
                                       "Inserted": False, "Image": None})
        session = FakeX10Session(resources)
        status = x10_driver(session).virtual_media_status()
        self.assertEqual((status["devices"][0]["inserted"], status["devices"][0].get("state")), (False, None))

        resources = x10_tree()
        x10_cd(resources, member={"@odata.id": cd, "Id": "CD1", "Inserted": False, "Image": IMAGE})
        session = FakeX10Session(resources)
        driver = x10_driver(session)
        status = driver.virtual_media_status()
        device = status["devices"][0]
        self.assertIsNone(device["inserted"])
        self.assertEqual(device["state"], "contradictory")
        self.assertTrue(device["state_reason"])
        for operation in (lambda: driver.mount_virtual_media(vmedia.parse_image(IMAGE)),
                          driver.unmount_virtual_media):
            with self.assertRaises(IpmiError) as caught:
                operation()
            self.assertEqual(caught.exception.kind, "unavailable")
        self.assertEqual(session.writes, [])

    def test_oem_mount_acknowledgement_without_a_usable_final_state_is_not_success(self):
        class ContradictoryAfterMount(FakeX10Session):
            def request(self, path, data=None, headers=None, timeout=None, method=None):
                response = super().request(path, data, headers=headers, timeout=timeout, method=method)
                if data is not None and path == MOUNT and response[0] == 204:
                    cd = "/redfish/v1/Managers/1/VM1/CD1"
                    if cd in self.tree:
                        self.tree[cd].update(Inserted=False, Image=IMAGE)
                return response

        session = ContradictoryAfterMount(x10_tree())
        with self.assertRaises(IpmiError) as caught:
            redfish.smc_insert_media(x10_client(session), vmedia.parse_image(IMAGE), wait=0)
        self.assertEqual(caught.exception.kind, "unavailable")
        self.assertIn("contradictory", str(caught.exception))
        self.assertEqual([write[1] for write in session.writes], [CFGCD, MOUNT],
                         "the accepted mount is not retried while its outcome is contradictory")

    def test_x10_redirected_oem_reads_keep_the_collection_member_path(self):
        resources = x10_tree()
        cd = "/redfish/v1/Managers/1/VM1/CD1"
        x10_cd(resources, member={"@odata.id": cd + "/", "Id": "CD1", "Inserted": True, "Image": IMAGE})
        session = RedirectingX10Session(resources)
        driver = x10_driver(session)
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "redfish-smc-oem")
        device = status["devices"][0]
        self.assertEqual((device["id"], device["resource"]), ("CD1", cd))
        self.assertEqual((device["inserted"], device["image"]), (True, IMAGE))
        # A later status read starts from the same collection member path rather than the
        # redirected spelling in the member body, so it necessarily queries the same device.
        self.assertEqual(driver.virtual_media_status()["devices"][0]["resource"], cd)
        member_reads = [path for path in session.reads if path.startswith(cd)]
        self.assertEqual(member_reads, [cd, cd + "/", cd, cd + "/"])
        self.assertEqual(session.writes, [])

    def test_x10_patch_stays_on_the_collection_path_when_the_bmc_accepts_it(self):
        session = RedirectingX10Session(x10_tree())
        driver = x10_driver(session)
        result = driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertTrue(result["inserted"])
        patch = session.writes[0]
        self.assertEqual(patch[:3], ("PATCH", CFGCD, {"Host": "192.168.50.2", "Path": "\\vmedia\\ubuntu-live.iso",
                                                      "Username": "", "Password": ""}))
        self.assertNotIn(CFGCD + "/", [write[1] for write in session.writes])

    def test_x10_redirect_without_a_final_member_state_is_unavailable_not_empty(self):
        resources = x10_tree()
        cd = x10_cd(resources, resource=False)
        session = RedirectingX10Session(resources)
        driver = x10_driver(session)
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "redfish-smc-oem")
        device = status["devices"][0]
        self.assertEqual((device["id"], device["resource"]), ("CD1", cd))
        self.assertIsNone(device["inserted"])
        self.assertEqual(device["state"], "unavailable")
        self.assertIn("CD1", device["state_reason"])
        self.assertIn(cd + "/", session.reads)
        for operation in (lambda: driver.mount_virtual_media(vmedia.parse_image(IMAGE)),
                          driver.unmount_virtual_media):
            with self.assertRaises(IpmiError) as caught:
                operation()
            self.assertEqual(caught.exception.kind, "unavailable")
        self.assertEqual(session.writes, [])

    def test_absent_oem_device_inventory_is_unavailable_not_empty(self):
        resources = x10_tree()
        del resources["/redfish/v1/Managers/1/VM1"]
        session = FakeX10Session(resources)
        driver = x10_driver(session)
        status = driver.virtual_media_status()
        self.assertEqual(status["method"], "redfish-smc-oem")
        device = status["devices"][0]
        self.assertIsNone(device["inserted"])
        self.assertEqual(device["state"], "unavailable")
        self.assertIn("VM1", device["state_reason"])
        for operation in (lambda: driver.mount_virtual_media(vmedia.parse_image(IMAGE)),
                          driver.unmount_virtual_media):
            with self.assertRaises(IpmiError) as caught:
                operation()
            self.assertEqual(caught.exception.kind, "unavailable")
        self.assertEqual(session.writes, [])

    def test_wrong_path_or_share_is_refused(self):
        session = FakeX10Session(x10_tree())
        driver = x10_driver(session)
        for url in ("https://192.168.50.2/vmedia/a.iso", "smb://fileserver/vmedia/a.iso",
                    "smb://192.168.50.2/a.iso"):
            with self.subTest(url=url), self.assertRaises(IpmiError) as caught:
                driver.mount_virtual_media(vmedia.parse_image(url))
            self.assertEqual(caught.exception.kind, "invalid")
        self.assertEqual(session.writes, [])
        # A file the BMC cannot open: it takes the settings, but no CD appears.
        with self.assertRaises(IpmiError) as caught:
            redfish.smc_insert_media(x10_client(session), vmedia.parse_image("smb://192.168.50.2/vmedia/gone.iso"),
                                     wait=0)
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("reports no mounted CD", str(caught.exception))

    def test_bmc_errors_map_to_error_kinds(self):
        image = vmedia.parse_image(IMAGE)
        for errors, kind in (({("PATCH", CFGCD): (400, {"error": {"message": "Invalid Path"}})}, "invalid"),
                             ({("POST", MOUNT): 500}, "failed"),
                             ({("POST", MOUNT): 405}, "unsupported"),
                             ({("PATCH", CFGCD): 412}, "conflict"),
                             ({("PATCH", CFGCD): 401}, "auth"),
                             ({("GET", "/redfish/v1/Managers/1/VM1"): 503}, "failed")):
            with self.subTest(errors=errors):
                driver = x10_driver(FakeX10Session(x10_tree(), errors=errors))
                with self.assertRaises(IpmiError) as caught:
                    driver.mount_virtual_media(image)
                self.assertEqual(caught.exception.kind, kind)
        # 428 is retried once with If-Match, as on the standard path.
        session = FakeX10Session(x10_tree(), require_if_match=True)
        self.assertTrue(x10_driver(session).mount_virtual_media(image)["inserted"])
        self.assertEqual([write[3].get("If-Match") for write in session.writes if write[0] == "PATCH"],
                         [None, '"1"'])
        # Neither interface and the web interface off: unsupported (with web on, the driver falls back to
        # the web CGI; test_x10_aten_web.py covers that).
        resources = x10_tree()
        del resources[CFGCD]
        with self.assertRaises(IpmiError) as caught:
            x10_driver(FakeX10Session(resources), web="off").virtual_media_status()
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertIn("VM1/CfgCD", str(caught.exception))

    def test_share_credentials_go_to_the_bmc_only(self):
        session = FakeX10Session(x10_tree())
        driver = x10_driver(session, vmedia_user="isoreader", vmedia_password=SHARE_PASSWORD)
        result = driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(session.writes[0][2]["Username"], "isoreader")
        self.assertEqual(session.writes[0][2]["Password"], SHARE_PASSWORD)
        self.assertTrue(result["user_set"])
        status = driver.virtual_media_status()
        self.assertTrue(status["share"]["user_set"])
        for value in (result, status, driver.unmount_virtual_media()):
            self.assertNotIn(SHARE_PASSWORD, json.dumps(value))
        # A BMC that echoes the request in its error message does not leak it either.
        echo = {"error": {"message": f"bad settings Password={SHARE_PASSWORD}"}}
        driver = x10_driver(FakeX10Session(x10_tree(), errors={("PATCH", CFGCD): (400, echo)}),
                            vmedia_password=SHARE_PASSWORD)
        with self.assertRaises(IpmiError) as caught:
            driver.mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertNotIn(SHARE_PASSWORD, str(caught.exception) + str(caught.exception.detail))
        self.assertIn("(removed)", str(caught.exception))

    def test_bmc_spelling_of_the_settings_wins(self):
        resources = x10_tree()
        config = resources[CFGCD]
        config["User"] = config.pop("Username")
        session = FakeX10Session(resources)
        x10_driver(session, vmedia_user="u").mount_virtual_media(vmedia.parse_image(IMAGE))
        self.assertEqual(set(session.writes[0][2]), {"Host", "Path", "User", "Password"})

    def test_interface_order(self):
        # Both interfaces on a board that is not an X10: the standard VirtualMedia wins.
        session = FakeX10Session(x10_tree(standard=True, model="X11DPi-NT", version="1.8.0"))
        client = x10_client(session)
        self.assertFalse(redfish.smc_prefers_oem(client))
        self.assertEqual(redfish.smc_interface(client), "standard")
        self.assertEqual(x10_driver(session).virtual_media_status()["method"], "redfish")
        # The standard collection empty: the OEM one.
        session.tree["/redfish/v1/Managers/1/VirtualMedia"]["Members"] = []
        self.assertEqual(redfish.smc_interface(client), "oem")
        # An X10 (by detection's board name, the Redfish Model, or Redfish 1.0): the OEM one first.
        session = FakeX10Session(x10_tree(standard=True))
        self.assertEqual(x10_driver(session, board="X10DRU-i+").virtual_media_status()["method"], "redfish-smc-oem")
        self.assertTrue(redfish.smc_prefers_oem(x10_client(session)))
        self.assertTrue(redfish.smc_prefers_oem(x10_client(FakeX10Session(x10_tree(model="Super Server")))))
        self.assertFalse(redfish.smc_prefers_oem(x10_client(session), board="X11SPM-F"))
        self.assertFalse(redfish.smc_prefers_oem(
            x10_client(FakeX10Session(x10_tree(model="Super Server", version="1.8.0")))))
        # An X10 whose firmware has only the standard interface still works.
        resources = x10_tree(standard=True)
        del resources[CFGCD]
        self.assertEqual(x10_driver(FakeX10Session(resources), board="X10DRU-i+").virtual_media_status()["method"],
                         "redfish")

    def test_detection_passes_the_board_to_the_driver(self):
        import detect
        target = targets.make_target("x10", {"host": "10.0.0.10", "user": "ADMIN", "password": "x",
                                             "vmedia_user": "u", "vmedia_password": SHARE_PASSWORD})
        self.assertEqual((target["vmedia_user"], target["vmedia_password"]), ("u", SHARE_PASSWORD))
        driver = detect.make_driver(target, {"driver": "supermicro", "redfish": {"version": "1.0.1"},
                                             "identity": {"board": "X10DRU-i+"}}, runner=lambda *args: None)
        self.assertEqual((driver.board, driver.redfish_version), ("X10DRU-i+", "1.0.1"))
        # An empty FRU: the board comes from the BMC product name, so the driver need not read it over Redfish.
        driver = detect.make_driver(target, {"driver": "supermicro", "redfish": {"version": "1.0.0"},
                                             "identity": {"board": None, "bmc": {"product": "X10DRU-XLL"}}},
                                    runner=lambda *args: None)
        self.assertEqual(driver.board, "X10DRU-XLL")
        self.assertTrue(driver.capabilities()["virtual_media"])
        with self.assertRaisesRegex(targets.ConfigError, "vmedia_password"):
            targets.make_target("x10", {"host": "h", "user": "u", "password": "p", "vmedia_password": "a\nb"})


class X10OemToolAuditTest(unittest.TestCase):
    """The MCP tools on a real SupermicroDriver over the fake X10: the share password never reaches the
    audit log, the tool result or the hub's own output."""

    def test_credentials_never_in_audit_or_output(self):
        import contextlib
        import io
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        audit = Path(temp.name) / "audit.jsonl"
        target = targets.make_target("x10", {"host": "10.0.0.10", "user": "ADMIN", "password": "bmc-pw",
                                             "access": "control", "vmedia_sources": SHARE,
                                             "vmedia_user": "isoreader", "vmedia_password": SHARE_PASSWORD})
        hub = server.Hub({"hub": {"audit_log": str(audit)}, "targets": {"x10": target}})
        session = FakeX10Session(x10_tree())
        driver = supermicro.SupermicroDriver(target, runner=lambda *args: None,
                                             redfish=redfish.RedfishClient(target, session=session,
                                                                           base="https://10.0.0.10"))
        hub.drivers["x10"] = driver
        output = io.StringIO()
        results = []
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            mcp = server.McpServer(hub, output=None)
            results.append(mcp.call_tool("mount_virtual_media", {"server": "x10", "image": IMAGE}))
            results.append(mcp.call_tool("virtual_media_status", {"server": "x10"}))
            results.append(mcp.call_tool("unmount_virtual_media", {"server": "x10"}))
            session.errors[("PATCH", CFGCD)] = (400, {"error": {"message": f"echo {SHARE_PASSWORD}"}})
            results.append(mcp.call_tool("mount_virtual_media", {"server": "x10", "image": IMAGE}))
        self.assertEqual([result["isError"] for result in results], [False, False, False, True])
        self.assertEqual(session.writes[0][2]["Password"], SHARE_PASSWORD)
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual([entry["tool"] for entry in entries],
                         ["mount_virtual_media", "unmount_virtual_media", "mount_virtual_media"])
        for text in (audit.read_text(), output.getvalue(), json.dumps(results)):
            self.assertNotIn(SHARE_PASSWORD, text)
            self.assertNotIn("bmc-pw", text)


# --- MCP tools: gating and audit ----------------------------------------------------

class FakeDriver:
    family = "fake"

    def __init__(self):
        self.mounted = []
        self.status_calls = 0

    def capabilities(self):
        return {"virtual_media": True}

    def virtual_media_status(self):
        self.status_calls += 1
        return {"method": "fake", "devices": []}

    def mount_virtual_media(self, image):
        self.mounted.append(image)
        return {"method": "fake", "image": image["url"], "inserted": True}

    def unmount_virtual_media(self):
        return {"method": "fake", "inserted": False, "ejected": IMAGE}


class VirtualMediaToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.audit = Path(temp.name) / "audit.jsonl"
        base = {"host": "192.168.50.11", "user": "ADMIN", "password": "x"}
        config = {"hub": {"audit_log": str(self.audit)}, "targets": {
            "x9": targets.make_target("x9", {**base, "access": "control", "vmedia_sources": SHARE}),
            "closed": targets.make_target("closed", {**base, "access": "control"}),
            "ro": targets.make_target("ro", {**base, "access": "read", "vmedia_sources": SHARE})}}
        self.hub = server.Hub(config)
        self.drivers = {name: FakeDriver() for name in config["targets"]}
        self.hub.drivers.update(self.drivers)

    def call(self, name, caller=None, **arguments):
        return server.McpServer(self.hub, output=None, caller=caller).call_tool(name, arguments)

    def audit_entries(self):
        return [json.loads(line) for line in self.audit.read_text().splitlines()] if self.audit.exists() else []

    def test_tool_table(self):
        tools = server.TOOLS_BY_NAME
        self.assertEqual(tools["virtual_media_status"]["level"], "read")
        self.assertTrue(tools["virtual_media_status"]["annotations"]["readOnlyHint"])
        for name in ("mount_virtual_media", "unmount_virtual_media"):
            self.assertEqual(tools[name]["level"], "control")
            self.assertTrue(tools[name]["annotations"]["destructiveHint"])
            self.assertTrue(server.is_destructive(name, {}))
            self.assertEqual(server.required_level(name, {}), "control")

    def test_status_is_read_only_and_not_audited(self):
        result = self.call("virtual_media_status", server="ro")
        self.assertFalse(result["isError"], result)
        self.assertEqual(self.audit_entries(), [])

    def test_mount_inside_the_sources_is_audited(self):
        result = self.call("mount_virtual_media", server="x9", image=IMAGE)
        self.assertFalse(result["isError"], result)
        self.assertEqual(self.drivers["x9"].mounted[0]["path"], "/vmedia/ubuntu-live.iso")
        entry = self.audit_entries()[-1]
        self.assertEqual((entry["tool"], entry["ok"], entry["arguments"]["image"]), ("mount_virtual_media", True, IMAGE))
        self.assertEqual(entry["result"], {"image": IMAGE, "inserted": True})
        result = self.call("unmount_virtual_media", server="x9")
        self.assertFalse(result["isError"], result)
        self.assertEqual(self.audit_entries()[-1]["result"], {"inserted": False, "ejected": IMAGE})

    def test_mount_is_refused_outside_the_sources_or_without_any(self):
        for server_name, image, kind in (("closed", IMAGE, "denied"),
                                         ("x9", "smb://192.168.50.2/other/a.iso", "denied"),
                                         ("x9", "smb://192.168.50.9/vmedia/a.iso", "denied"),
                                         ("x9", "smb://192.168.50.2/vmedia/../x/a.iso", "invalid")):
            with self.subTest(server=server_name, image=image):
                result = self.call("mount_virtual_media", server=server_name, image=image)
                self.assertTrue(result["isError"])
                self.assertEqual(result["structuredContent"]["kind"], kind)
        self.assertEqual(self.drivers["x9"].mounted, [])
        self.assertEqual(self.drivers["closed"].mounted, [])
        self.assertEqual(sum(driver.status_calls for driver in self.drivers.values()), 0,
                         "an unapproved image source must be refused before any media read or fetch")
        self.assertTrue(all(not entry["ok"] for entry in self.audit_entries()))

    def test_access_levels(self):
        result = self.call("mount_virtual_media", server="ro", image=IMAGE)
        self.assertEqual(result["structuredContent"]["kind"], "denied")
        result = self.call("mount_virtual_media", caller={"name": "viewer", "access": "read"}, server="x9",
                           image=IMAGE)
        self.assertEqual(result["structuredContent"]["kind"], "denied")
        self.assertEqual(self.drivers["ro"].mounted + self.drivers["x9"].mounted, [])
        tools = server.McpServer(self.hub, output=None, caller={"name": "v", "access": "read"}).dispatch(
            "tools/list", {})["tools"]
        self.assertIn("virtual_media_status", [tool["name"] for tool in tools])
        self.assertNotIn("mount_virtual_media", [tool["name"] for tool in tools])

    def test_credentials_never_reach_the_audit_log(self):
        result = self.call("mount_virtual_media", server="x9", image="smb://bob:hunter2@192.168.50.2/vmedia/a.iso")
        self.assertTrue(result["isError"])
        text = self.audit.read_text()
        self.assertNotIn("hunter2", text)
        self.assertIn("(removed)@192.168.50.2", text)


# --- the hub's SMB share script -----------------------------------------------------

ROUTE = "192.168.50.11 dev end0.10 src 192.168.50.2 uid 0 \\    cache "


class ShareScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="vmedia-share-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.images = self.root / "images"
        self.images.mkdir()
        (self.images / "ubuntu-live.iso").write_bytes(b"x" * 1024)
        (self.images / "bad+name.iso").write_bytes(b"x")
        self.log = self.root / "commands.log"
        self.env = {**os.environ, "PATH": f"{self.bin}:/usr/bin:/bin",
                    "KVM_VMEDIA_ETC_DIR": str(self.root / "etc"), "KVM_VMEDIA_UNIT_DIR": str(self.root / "units"),
                    "KVM_VMEDIA_LIB_DIR": str(self.root / "lib/kvm-vmedia-smb"),
                    "KVM_VMEDIA_RUN_DIR": str(self.root / "run/kvm-vmedia-smb"),
                    "KVM_VMEDIA_LOG": str(self.root / "log/vmedia-smb.log"),
                    "KVM_VMEDIA_POLICY_RC": str(self.root / "policy-rc.d"),
                    "LOG": str(self.log), "FAKE_UID": "0", "FAKE_ROUTE": ROUTE, "FAKE_ACTIVE": "inactive",
                    "FAKE_UNITS": "", "FAKE_DISTRO_ACTIVE": "inactive", "FAKE_DISTRO_ENABLED": "disabled",
                    "FAKE_TESTPARM_FAIL": "0", "FAKE_BIN": str(self.bin)}
        self.fake("id", 'echo "$FAKE_UID"')
        self.fake("ip", '''
echo "ip $*" >> "$LOG"
[ "$*" = "-4 -o route get 192.168.50.11" ] || exit 2
echo "$FAKE_ROUTE"''')
        self.fake("systemctl", '''
echo "systemctl $*" >> "$LOG"
case "$1" in
  cat) case " $FAKE_UNITS " in *" $2 "*) exit 0 ;; *) exit 1 ;; esac ;;
  is-active)
    unit=${@: -1}
    if [ "$unit" = kvm-vmedia-smb.service ]; then state=$FAKE_ACTIVE; else state=$FAKE_DISTRO_ACTIVE; fi
    [ "$2" = --quiet ] || echo "$state"
    [ "$state" = active ] ;;
  is-enabled) echo "$FAKE_DISTRO_ENABLED"; [ "$FAKE_DISTRO_ENABLED" = enabled ] ;;
  *) exit 0 ;;
esac''')
        self.fake("smbd", "exit 0")
        self.fake("testparm", '''
echo "testparm $*" >> "$LOG"
[ "$FAKE_TESTPARM_FAIL" = 0 ] || { echo "Ignoring unknown parameter" >&2; exit 1; }''')
        self.fake("ss", 'echo "LISTEN 0 50 192.168.50.2:445 0.0.0.0:*"')

    def fake(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -u\n" + body + "\n")
        path.chmod(0o755)

    def run_script(self, *args, **env):
        return subprocess.run(["bash", str(SCRIPT), *args], env={**self.env, **env}, capture_output=True, text=True,
                              timeout=60)

    def setup_share(self, **env):
        return self.run_script("setup", "--bmc", "192.168.50.11", "--dir", str(self.images), **env)

    def commands(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    @property
    def conf(self):
        return self.root / "etc/vmedia-smb.conf"

    @property
    def unit(self):
        return self.root / "units/kvm-vmedia-smb.service"

    def test_setup_writes_a_share_for_the_bmc_alone(self):
        result = self.setup_share()
        self.assertEqual(result.returncode, 0, result.stderr)
        conf = self.conf.read_text()
        for line in ("server min protocol = NT1", "ntlm auth = ntlmv1-permitted", "map to guest = Bad User",
                     "interfaces = 192.168.50.2", "bind interfaces only = yes", "hosts allow = 192.168.50.11",
                     "hosts deny = ALL", "smb ports = 445", "[vmedia]", f"path = {self.images}", "read only = yes",
                     "guest only = yes", "follow symlinks = no", "wide links = no", "load printers = no"):
            self.assertIn(f"   {line}\n" if not line.startswith("[") else line + "\n", conf)
        unit = self.unit.read_text()
        self.assertIn(f"ExecStart={self.bin}/smbd --foreground --no-process-group --configfile={self.conf}\n", unit)
        self.assertIn("RuntimeDirectory=kvm-vmedia-smb\n", unit)
        self.assertIn("ExecReload=/bin/kill -HUP $MAINPID\n", unit)
        commands = self.commands()
        self.assertTrue(any(command.startswith("testparm -s ") for command in commands))
        for expected in ("systemctl daemon-reload", "systemctl enable --quiet kvm-vmedia-smb.service",
                         "systemctl restart kvm-vmedia-smb.service"):
            self.assertIn(expected, commands)
        self.assertIn("vmedia_sources = smb://192.168.50.2/vmedia/", result.stdout)
        self.assertIn("smb://192.168.50.2/vmedia/ubuntu-live.iso", result.stdout)
        self.assertIn("bad+name.iso: the X9 refuses this name", result.stdout)
        state = (self.root / "etc/vmedia-smb.state").read_text()
        self.assertIn("INSTALLED_SAMBA=0\nBMC=192.168.50.11\nADDR=192.168.50.2\nIFACE=end0.10\n", state)
        self.assertNotIn("\r", conf + unit + state)

    def test_running_again_changes_nothing(self):
        self.assertEqual(self.setup_share().returncode, 0)
        self.log.unlink()
        result = self.setup_share(FAKE_ACTIVE="active")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing changed", result.stdout)
        self.assertNotIn("systemctl restart kvm-vmedia-smb.service", self.commands())
        self.assertNotIn("systemctl daemon-reload", self.commands())
        # A new BMC address rewrites the config and restarts the share, without a daemon-reload.
        self.log.unlink()
        route = ROUTE.replace("192.168.50.11", "192.168.50.12")
        self.fake("ip", f'echo "{route}"')
        result = self.run_script("setup", "--bmc", "192.168.50.12", "--dir", str(self.images), FAKE_ACTIVE="active")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("hosts allow = 192.168.50.12", self.conf.read_text())
        self.assertIn("systemctl restart kvm-vmedia-smb.service", self.commands())

    def test_refusals_write_nothing(self):
        cases = (
            ({"args": ("--bmc", "192.168.50.300")}, "IPv4"),
            ({"args": ("--bmc", "192.168.50.11", "--name", "a/b")}, "--name"),
            ({"args": ("--bmc", "192.168.50.11", "--name", "IPC$")}, "reserved"),
            ({"args": ("--bmc", "192.168.50.11", "--dir", "relative")}, "--dir"),
            ({"args": ("--bmc", "192.168.50.11", "--iface", "eth9")}, "not eth9"),
            ({"env": {"FAKE_ROUTE": "192.168.50.11 via 100.69.0.1 dev end0 src 100.69.0.120"}}, "gateway"),
            ({"env": {"FAKE_ROUTE": "192.168.50.11 dev tailscale0 src 100.101.1.2"}}, "not the BMC's network"),
            ({"env": {"FAKE_UID": "1000"}}, "run as root"),
            ({"env": {"FAKE_UNITS": "smbd.service", "FAKE_DISTRO_ACTIVE": "active"}}, "already runs Samba"),
            ({"env": {"FAKE_UNITS": "smbd.service", "FAKE_DISTRO_ENABLED": "enabled"}}, "already runs Samba"),
            ({"env": {"FAKE_TESTPARM_FAIL": "1"}}, "testparm rejected"),
        )
        for case, message in cases:
            with self.subTest(message=message):
                args = case.get("args") or ("--bmc", "192.168.50.11")
                if "--dir" not in args:
                    args = (*args, "--dir", str(self.images))
                result = self.run_script("setup", *args, **case.get("env", {}))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.conf.exists())
                self.assertFalse(self.unit.exists())
        self.assertEqual(self.run_script("bogus").returncode, 2)

    def test_installs_samba_quietly_and_undo_removes_it(self):
        (self.bin / "smbd").unlink()
        self.fake("apt-get", '''
echo "apt-get $* policy=$( [ -e "$KVM_VMEDIA_POLICY_RC" ] && cat "$KVM_VMEDIA_POLICY_RC" | tail -1 )" >> "$LOG"
if [ "$1" = install ]; then printf '#!/bin/sh\\nexit 0\\n' > "$FAKE_BIN/smbd"; chmod +x "$FAKE_BIN/smbd"; fi''')
        result = self.setup_share(FAKE_UNITS="smbd.service nmbd.service")
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = self.commands()
        self.assertIn("apt-get install -y --no-install-recommends samba policy=exit 101", commands)
        self.assertFalse((self.root / "policy-rc.d").exists())
        for unit in ("smbd.service", "nmbd.service"):
            self.assertIn(f"systemctl disable --now {unit}", commands)
            self.assertIn(f"systemctl mask {unit}", commands)
        self.assertNotIn("systemctl mask samba-ad-dc.service", commands)
        self.assertIn("INSTALLED_SAMBA=1", (self.root / "etc/vmedia-smb.state").read_text())
        # Run again: Samba is there now, and the masked distro units are not a reason to refuse.
        result = self.setup_share(FAKE_UNITS="smbd.service nmbd.service", FAKE_DISTRO_ENABLED="masked")
        self.assertEqual(result.returncode, 0, result.stderr)

        self.log.unlink()
        result = self.run_script("undo", FAKE_UNITS="kvm-vmedia-smb.service")
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = self.commands()
        self.assertIn("systemctl disable --now kvm-vmedia-smb.service", commands)
        self.assertIn("systemctl unmask smbd.service", commands)
        self.assertLess(commands.index("systemctl unmask smbd.service"),
                        next(i for i, c in enumerate(commands) if c.startswith("apt-get remove -y samba")))
        for path in (self.conf, self.unit, self.root / "etc/vmedia-smb.state", self.root / "lib/kvm-vmedia-smb"):
            self.assertFalse(path.exists(), path)

    def test_undo_keeps_a_samba_it_did_not_install(self):
        self.assertEqual(self.setup_share().returncode, 0)
        self.fake("apt-get", 'echo "apt-get $*" >> "$LOG"')
        result = self.run_script("undo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(command.startswith("apt-get") for command in self.commands()))
        self.assertFalse(any("unmask" in command for command in self.commands()))
        self.assertFalse(self.conf.exists())
        self.assertIn("systemctl daemon-reload", self.commands())
        # Undo twice is harmless.
        self.assertEqual(self.run_script("undo").returncode, 0)

    def test_status(self):
        self.assertEqual(self.run_script("status").returncode, 3)
        self.assertEqual(self.setup_share().returncode, 0)
        result = self.run_script("status", FAKE_ACTIVE="active")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BMC 192.168.50.11; share [vmedia]", result.stdout)
        self.assertIn("listening on 192.168.50.2:445", result.stdout)
        self.assertIn("smb://192.168.50.2/vmedia/ubuntu-live.iso", result.stdout)
        self.assertNotEqual(self.run_script("status", FAKE_ACTIVE="failed").returncode, 0)


if __name__ == "__main__":
    unittest.main()
