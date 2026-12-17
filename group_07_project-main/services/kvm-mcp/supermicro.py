"""Supermicro BMC drivers: X10 and later, and the X9 generation.

X9 boards carry a Nuvoton WPCM450 BMC running ATEN firmware. It has no Redfish
API, so everything goes over IPMI-over-LAN plus the ATEN web CGI. Its quirks:

- It accepts RMCP+ cipher suites 0-3 only. ipmitool 1.8.19 and later default
  to suite 17 and then fail with "Unable to establish IPMI v2 / RMCP+ session",
  so the X9 driver pins suite 3 (HMAC-SHA1 + AES-128) unless the target sets one.
- Fan duty uses the OEM command 0x30 0x91 0x5A 0x03 <zone register> <0-255>,
  not the X10+ 0x30 0x70 0x66 command. Zone 0 (FAN1-FANn, CPU) is register
  0x10 and zone 1 (FANA-, peripheral) is 0x11. Duty only sticks in Full mode.
  Some X9 firmware (3.19 on the hub's test board) refuses that write with
  completion code 0x82 and offers only the preset fan modes; the driver then
  reports duty as unsupported for that BMC.
- The web server speaks plain HTTP or TLS 1.0 and serves a console preview
  image through /cgi/CapturePreview.cgi, which gives the agent a screenshot
  without the hub's capture hardware.
- The web UI and iKVM hang after long uptimes; `mc reset cold` restarts the
  BMC without touching the host.
- It serves one iKVM session at a time, and while the hub's browser console holds it the
  preview CGI returns nothing. The console page then shares the frames it decodes with the hub
  (POST /hub/api/console/frame), and the screenshot uses the latest one.
- Virtual media without the Java console: the web page "Virtual Media > CD-ROM Image" stores
  an SMB share host and image path on the BMC (virtual_media_share_img.cgi), and uisopin.cgi /
  uisopout.cgi insert and eject it; vmstatus.cgi reports the drives. The BMC mounts the share
  itself with its Linux 2.6.17 CIFS client (SMB1, NTLMv1), so the image must come from an SMB1
  share; there is no HTTP or NFS option. See docs/BMC-VIRTUAL-MEDIA.md.
"""

import os
from pathlib import Path
import re
import socket
import struct
import time
import zlib
from urllib.parse import quote
import xml.etree.ElementTree as ET

from ipmi import IpmiDriver, IpmiError
import vmedia
import web

def local_ikvm_sessions(host, port=5900, proc_net_tcp="/proc/net/tcp"):
    """How many established TCP connections this machine has to host:port (the iKVM port).

    The hub's own browser console bridge (kvm-bmc-video) holds one while someone views the
    console, and an X9 then refuses console previews."""
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return 0
    wanted = "%08X:%04X" % (struct.unpack("<I", packed)[0], port)
    try:
        lines = Path(proc_net_tcp).read_text().splitlines()[1:]
    except OSError:
        return 0
    return sum(1 for line in lines if len(line.split()) > 3 and line.split()[2] == wanted
               and line.split()[3] == "01")


# The browser console shares a frame every 4 s while it is open, and one older than
# CONSOLE_FRAME_MAX_AGE is never used: keep them in RAM (tmpfs) rather than write the SD card.
CONSOLE_FRAMES = "/run/kvm/console-frames"  # KVM_CONSOLE_FRAMES overrides
CONSOLE_FRAME_MAX_AGE = 30.0


def console_frame_path(host, directory=None):
    """Where the hub keeps the latest frame the browser console decoded for the BMC at host."""
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", host or ""):
        raise ValueError("bad BMC host")
    directory = directory or os.environ.get("KVM_CONSOLE_FRAMES") or CONSOLE_FRAMES
    return Path(directory) / (host.replace(":", "_") + ".jpg")


def shared_console_frame(host, max_age=CONSOLE_FRAME_MAX_AGE, directory=None):
    """(image bytes, mime type, age in seconds) of a recent browser console frame, or None."""
    try:
        path = console_frame_path(host, directory)
        age = time.time() - path.stat().st_mtime
        if age > max_age:
            return None
        data = path.read_bytes()
    except (OSError, ValueError):
        return None
    kind = _image_type(data)
    if kind not in ("jpeg", "png"):
        return None
    return data, "image/jpeg" if kind == "jpeg" else "image/png", max(0.0, age)


FAN_MODES = {"standard": 0x00, "full": 0x01, "optimal": 0x02, "pue": 0x03, "heavy_io": 0x04}
LAN_MODES = {0x00: "dedicated", 0x01: "shared (onboard LAN1)", 0x02: "failover"}


def _part(value):
    text = (value or "").strip()
    if not text or len(text) > 128 or text.lower() in {
            "to be filled by o.e.m.", "default string", "unknown", "n/a", "none", "not specified"}:
        return None
    return text


def parse_smbios(body):
    """ATEN sys_smbios. Keep only explicit inventory fields, never serials or raw XML."""
    if len(body) > 512 * 1024 or b"<!" in body or b"\0" in body:
        raise ValueError("unexpected SMBIOS document")
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, LookupError) as error:
        raise ValueError("invalid SMBIOS document") from error
    if root.tag != "IPMI":
        raise ValueError("not an IPMI inventory")
    info = {}
    for tag, attr, key in (("SYSTEM", "PN", "system_model"), ("BIOS", "VER", "bios_version")):
        node = root.find(tag)
        if node is not None and _part(node.get(attr)):
            info[key] = _part(node.get(attr))
    cpus, dimms, supplies = {}, {}, {}
    for node in root.findall("CPU"):
        socket_name = _part(node.get("SOCKET"))
        model = _part(node.get("VER"))
        if socket_name and model and len(cpus) < 8:
            cpus[socket_name.upper()] = model
    for node in root.findall("DIMM"):
        location = _part(node.get("LOCATION"))
        size = re.fullmatch(r"([1-9]\d{0,6})\s*(MB|GB)", node.get("SIZE", "").strip(), re.I)
        if location and size and len(dimms) < 96:
            dimms[location.upper()] = int(size[1]) * (1024 if size[2].upper() == "GB" else 1)
    if cpus:
        info["cpus"] = cpus
    if dimms:
        info["dimms_mb"] = dimms
    for node in root.findall("PowerSupply"):
        name = node.get("LOCATION", "").strip().upper()
        if not re.fullmatch(r"PSU[1-8]", name):
            continue
        present = {"YES": True, "NO": False}.get(node.get("PRESENT", "").strip().upper())
        row = {"name": name, "present": present}
        if present:
            model = _part(node.get("PN")) or _part(node.get("NAME"))
            watts = re.fullmatch(r"(\d{1,5})\s*Watts?", node.get("MAXPOWER", "").strip(), re.I)
            if model:
                row["model"] = model
            if watts and 0 < int(watts[1]) < 32768:
                row["capacity_w"] = int(watts[1])
            row["unplugged"] = {"YES": True, "NO": False}.get(node.get("UNPLUGGED", "").strip().upper())
            row["health"] = _part(node.get("STATUS"))
        supplies[name] = row
    if supplies:
        info["supplies"] = [supplies[key] for key in sorted(supplies)]
        # Only a complete numbered sequence supports a count. A lone populated PSU
        # may come from firmware that omits all the other bays.
        if (set(supplies) == {f"PSU{i + 1}" for i in range(len(supplies))}
                and (len(supplies) > 1 or supplies["PSU1"]["present"] is False)):
            info["psu_expected"] = len(supplies)
    if not info:
        raise ValueError("no SMBIOS records")
    return info


class SupermicroDriver(IpmiDriver):
    """Supermicro X10/X11/H11/H12 boards (ASPEED BMC, ATEN or later firmware)."""

    family = "supermicro"
    description = "Supermicro BMC (X10 and later)"
    fan_modes = FAN_MODES
    fan_zones = (0, 1)

    def capabilities(self):
        caps = super().capabilities()
        caps.update({"fan_mode": True, "fan_duty": True, "lan_interface_mode": True})
        return caps

    def _web_session(self):
        base = self.target.get("web")
        if base == "off":
            raise IpmiError("the web interface is disabled for this target (web = off)", "unsupported")
        if base in (None, "", "auto"):
            # The login carries the BMC password: never send it in clear text just because the
            # landing page answered on http://. Plain HTTP needs an explicit http:// web URL.
            host = self.target["host"]
            base = f"https://[{host}]" if ":" in host and not host.startswith("[") else f"https://{host}"
        try:
            session = web.Session(base, verify_tls=self.target.get("verify_tls", False), timeout=15,
                                  cert_sha256=self.target.get("web_cert_sha256", ""))
        except web.WebError as error:
            raise IpmiError(str(error), "invalid") from error
        try:
            status, _, body = session.request("/cgi/login.cgi",
                                              {"name": self.target["user"], "pwd": self.target["password"]})
        except web.WebError as error:
            raise IpmiError(str(error), "unreachable") from error
        sid = session.cookie("SID")
        if status != 200 or not sid:
            raise IpmiError("the BMC web interface rejected the login (or allows too few sessions; "
                            "a BMC cold reset clears stuck sessions)", "auth",
                            body[:200].decode("latin-1", "replace"))
        return session

    def smbios_inventory(self):
        """Read the same SMBIOS inventory as the Supermicro web console."""
        session = self._web_session()
        try:
            page = "/cgi/url_redirect.cgi?url_name=sys_smbios"
            stamp = time.strftime("%a %b %d %Y %H:%M:%S GMT%z (%Z)")
            form = "SMBIOS_INFO.XML=(0%2C0)&time_stamp=" + quote(stamp, safe="()") + "&_="
            headers = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                       "Referer": session.base_url + page, "X-Requested-With": "XMLHttpRequest"}
            status, _, body = session.request("/cgi/ipmi.cgi", form.encode("ascii"), headers=headers)
            if status != 200:
                raise IpmiError(f"SMBIOS inventory returned HTTP {status}", "unavailable")
            return parse_smbios(body)
        except (ValueError, web.WebError) as error:
            raise IpmiError("BMC SMBIOS inventory unavailable", "unavailable") from error
        finally:
            try:
                session.request("/cgi/logout.cgi", timeout=5)
            except web.WebError:
                pass

    # --- fans ----------------------------------------------------------------

    # A duty write checks the fan mode first. Within this many seconds of reading or setting it, the
    # known mode is used instead of another IPMI round trip (1-2 s each on an X9).
    FAN_MODE_FRESH_S = 10

    def fan_mode(self, max_age=0):
        seen = getattr(self, "_fan_mode_seen", None)
        if max_age and seen and time.monotonic() - seen[0] <= max_age:
            code = seen[1]
        else:
            data = self.ipmi.raw(0x30, 0x45, 0x00)
            if not data:
                raise IpmiError("the BMC returned no fan mode", "invalid")
            code = data[-1]
            self._fan_mode_seen = (time.monotonic(), code)
        names = {number: name for name, number in self.fan_modes.items()}
        return {"mode": names.get(code, f"unknown (0x{code:02x})"), "code": code,
                "modes": list(self.fan_modes)}

    def set_fan_mode(self, mode):
        if mode not in self.fan_modes:
            raise IpmiError(f"fan mode must be one of {', '.join(self.fan_modes)}", "invalid")
        before = self.fan_mode()["mode"]
        self._fan_mode_seen = None
        self.ipmi.raw(0x30, 0x45, 0x01, self.fan_modes[mode])
        self._fan_mode_seen = (time.monotonic(), self.fan_modes[mode])
        return {"mode": mode, "mode_before": before}

    def _check_duty(self, zone, percent, force_low):
        if zone not in self.fan_zones:
            raise IpmiError(f"fan zone must be one of {', '.join(map(str, self.fan_zones))}", "invalid")
        if not 0 <= percent <= 100:
            raise IpmiError("fan duty must be 0 to 100 percent", "invalid")
        floor = self.target.get("min_fan_duty", 25)
        if percent < floor and not force_low:
            raise IpmiError(f"refusing {percent}% (below this target's min_fan_duty of {floor}%); "
                            "pass force_low to override", "invalid")
        mode = self.fan_mode(max_age=self.FAN_MODE_FRESH_S)["mode"]
        if mode != "full":
            raise IpmiError(f"the BMC fan mode is {mode}; set it to full first or the BMC overrides the duty",
                            "invalid")

    def fan_duty(self, zone):
        data = self.ipmi.raw(0x30, 0x70, 0x66, 0x00, zone)
        return {"zone": zone, "percent": data[-1] if data else None}

    def set_fan_duty(self, zone, percent, force_low=False):
        self._check_duty(zone, percent, force_low)
        self.ipmi.raw(0x30, 0x70, 0x66, 0x01, zone, int(percent))
        return {"zone": zone, "percent": int(percent)}

    # --- network -------------------------------------------------------------

    def lan_interface_mode(self):
        data = self.ipmi.raw(0x30, 0x70, 0x0C, 0x00)
        code = data[-1] if data else None
        return {"mode": LAN_MODES.get(code, f"unknown ({code})"), "code": code}

    # --- virtual media: standard Redfish VirtualMedia, else the OEM VM1/CfgCD (X10) ----

    # Set by detect.make_driver from what detection found: the FRU board name and the Redfish
    # service root's RedfishVersion. None means unknown; redfish.smc_prefers_oem then reads Redfish.
    board = None
    redfish_version = None

    def _smc_vmedia(self, operation):
        import redfish
        client = self._virtual_media_client()
        prefer_oem = redfish.smc_prefers_oem(client, self.board, self.redfish_version)
        return redfish.smc_virtual_media(client, operation, prefer_oem)

    def virtual_media_status(self):
        return self._smc_vmedia("status")

    def mount_virtual_media(self, image):
        return self._smc_vmedia(("insert", image))

    def unmount_virtual_media(self):
        return self._smc_vmedia("eject")


class SupermicroX9Driver(SupermicroDriver):
    """Supermicro X9 boards: WPCM450 BMC, ATEN firmware, IPMI + web CGI only."""

    family = "supermicro-x9"
    description = "Supermicro X9 BMC (Nuvoton WPCM450, ATEN firmware, no Redfish)"
    default_cipher = 3
    fan_modes = {"standard": 0x00, "full": 0x01, "optimal": 0x02, "heavy_io": 0x04}
    ZONE_REGISTERS = {0: 0x10, 1: 0x11}
    DUTY_REFUSED = ("this X9 BMC does not accept manual fan duty; use set_fan_mode instead "
                    "(full runs the fans at 100%; heavy_io, standard and optimal are automatic)")

    def __init__(self, target, runner=None, ipmitool=None, http=None, web_base=None, redfish=None):
        super().__init__(target, runner=runner, ipmitool=ipmitool, http=http, redfish=redfish)
        self.web_base = web_base
        self.last_duty = {}
        self.duty_refused = None  # the BMC's reply, once it has refused a duty write

    def capabilities(self):
        caps = super().capabilities()
        caps["screenshot"] = self.target.get("web") != "off"
        caps["virtual_media"] = self.target.get("web") != "off"
        if self.duty_refused:
            caps["fan_duty"] = False
        return caps

    def capability_notes(self):
        """Why a capability this family normally has is off for this BMC."""
        return {"fan_duty": self.DUTY_REFUSED} if self.duty_refused else {}

    def fan_duty(self, zone):
        # X9 firmware has no documented duty read-back; report what this hub last set.
        if zone not in self.fan_zones:
            raise IpmiError("fan zone must be 0 or 1", "invalid")
        if self.duty_refused:
            return {"zone": zone, "percent": None, "note": self.DUTY_REFUSED}
        return {"zone": zone, "percent": self.last_duty.get(zone),
                "note": "X9 BMCs cannot report the duty; this is the last value this hub set, if any"}

    def set_fan_duty(self, zone, percent, force_low=False):
        if self.duty_refused:
            raise IpmiError(self.DUTY_REFUSED, "unsupported", self.duty_refused)
        self._check_duty(zone, percent, force_low)
        raw_duty = round(percent * 255 / 100)
        try:
            self.ipmi.raw(0x30, 0x91, 0x5A, 0x03, self.ZONE_REGISTERS[zone], raw_duty)
        except IpmiError as error:
            if not re.search(r"rsp=0x(82|c1|cc)\b", error.detail or ""):
                raise
            self.duty_refused = error.detail
            raise IpmiError(self.DUTY_REFUSED, "unsupported", error.detail) from error
        self.last_duty[zone] = int(percent)
        return {"zone": zone, "percent": int(percent), "register": f"0x{self.ZONE_REGISTERS[zone]:02x}",
                "raw_duty": raw_duty}

    # --- web console preview -------------------------------------------------

    def screenshot(self, wait=6.0):
        """Ask the BMC to capture the host's screen and return (image bytes, mime type).

        `screenshot_source` says where the image came from: the BMC's preview, or the hub's
        browser console when that holds the X9's only iKVM session."""
        host = self.target["host"]
        self.screenshot_source = {"source": "bmc preview"}
        if local_ikvm_sessions(host):
            frame = shared_console_frame(host)
            if frame:
                image, mime, age = frame
                self.screenshot_source = {"source": "hub browser console", "age_seconds": round(age, 1)}
                return image, mime
        session = self._web_session()
        try:
            stamp = str(int(time.time() * 1000))
            # ATEN firmware variants: X9 uses CapturePreview.cgi; later ones use op.cgi sys_preview.
            triggers = (("/cgi/CapturePreview.cgi?IKVM_PREVIEW_XML=(0,0)&time_stamp=" + stamp, None),
                        ("/cgi/op.cgi", {"op": "sys_preview", "_": ""}))
            fetch = "/cgi/url_redirect.cgi?url_name=Snapshot&url_type=img&time_stamp="
            deadline = time.monotonic() + wait
            for trigger, data in triggers:
                status, _, _ = session.request(trigger, data)
                if status != 200:
                    continue
                while True:
                    time.sleep(0.5)
                    status, headers, body = session.request(fetch + str(int(time.time() * 1000)))
                    image = _image_type(body)
                    if status == 200 and image:
                        try:
                            if image == "bmp" and len(body) >= 26:
                                width, height = struct.unpack_from("<ii", body, 18)
                                if width < 320 or abs(height) < 200:
                                    raise ValueError("BMC returned a preview placeholder")
                            return _to_png(body, image), "image/png" if image != "jpeg" else "image/jpeg"
                        except ValueError:
                            # Some X9 firmware serves the preview while it is still being written.
                            # Keep polling until the image is complete or the deadline expires.
                            pass
                    if time.monotonic() > deadline:
                        break
            if local_ikvm_sessions(host):
                raise IpmiError("the BMC did not produce a console preview: this hub's browser BMC console "
                                "(kvm-bmc-video) is connected to the BMC's iKVM, and an X9 serves one console "
                                "session at a time. That page shares its frames with the hub while it is open "
                                "and visible, but none arrived in the last %d s: bring the console tab to the "
                                "front (or reload it), or close it, and try again" % CONSOLE_FRAME_MAX_AGE,
                                "busy")
            raise IpmiError("the BMC did not produce a console preview (the host may have no video "
                            "signal, or another iKVM session holds the console)", "unsupported")
        except web.WebError as error:
            raise IpmiError(str(error), "unreachable") from error
        finally:
            try:
                session.request("/cgi/logout.cgi", timeout=5)
            except web.WebError:
                pass


    # --- virtual media: CD-ROM image from an SMB share ------------------------------

    # The BMC mounts the share in the background after uisopin.cgi answers; give it this long.
    VMEDIA_WAIT_S = 30
    VMEDIA_POLL_S = 1.0
    FORM = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest"}

    def _vm_post(self, session, path, body):
        """POST a form body exactly as the BMC's own page sends it, and return the reply text."""
        try:
            status, _, reply = session.request(path, body.encode("latin-1"), headers=self.FORM)
        except web.WebError as error:
            raise IpmiError(str(error), "unreachable") from error
        if status != 200:
            raise IpmiError(f"the BMC answered HTTP {status} to {path}", "failed")
        text = reply.decode("latin-1", "replace").strip()
        if "infficient priv" in text or "insufficient priv" in text:
            raise IpmiError("the BMC user lacks the privilege for virtual media (it needs an "
                            "administrator account on the BMC)", "privilege", text[:200])
        return text

    @staticmethod
    def _stamp():
        return str(int(time.time() * 1000))

    def _vm_devices(self, session):
        text = self._vm_post(session, "/cgi/vmstatus.cgi", "time_stamp=" + self._stamp())
        try:
            return vmedia.aten_status(text)
        except vmedia.ImageError as error:
            raise IpmiError(str(error), "failed", text[:200]) from error

    def _vm_config(self, session):
        """The share host and path stored on the BMC (its password is never returned)."""
        try:
            text = self._vm_post(session, "/cgi/ipmi.cgi",
                                 "VIRTUAL_MEDIA_SHARE_IMAGE.XML=(0,0)&time_stamp=" + self._stamp())
        except IpmiError as error:
            if error.kind == "privilege":
                raise
            return None
        return vmedia.aten_config(text)

    @staticmethod
    def _vm_url(config):
        if not config or not config.get("host") or not config.get("path"):
            return None
        return "smb://" + config["host"] + config["path"].replace("\\", "/")

    def _vm_wait(self, session, inserted, wait):
        deadline = time.monotonic() + (self.VMEDIA_WAIT_S if wait is None else wait)
        while True:
            devices = self._vm_devices(session)
            _, cd_id = vmedia.aten_device_ids(devices)
            if (devices[cd_id] != vmedia.ATEN_NO_DISK) == inserted or time.monotonic() >= deadline:
                return devices
            time.sleep(self.VMEDIA_POLL_S)

    def _vm_session(self, action):
        session = self._web_session()
        try:
            return action(session)
        except web.WebError as error:
            raise IpmiError(str(error), "unreachable") from error
        finally:
            try:
                session.request("/cgi/logout.cgi", timeout=5)
            except web.WebError:
                pass

    def _vm_report(self, devices, config):
        floppy_id, cd_id = vmedia.aten_device_ids(devices)
        cd = devices[cd_id]
        return {"method": "aten-smb",
                "devices": [{"id": "cd", "device": cd_id, "media_types": ["CD"], "inserted": cd != vmedia.ATEN_NO_DISK,
                             "status_code": cd},
                            {"id": "floppy", "device": floppy_id, "media_types": ["Floppy", "USBStick"],
                             "inserted": devices[floppy_id] != vmedia.ATEN_NO_DISK,
                             "status_code": devices[floppy_id]}],
                "share": {"image": self._vm_url(config), "user_set": (config or {}).get("user_set")}
                if config else None}

    def virtual_media_status(self):
        return self._vm_session(lambda session: self._vm_report(self._vm_devices(session), self._vm_config(session)))

    def mount_virtual_media(self, image, wait=None):
        """Store the share and image on the BMC (as a guest: no user or password), insert it, and
        wait until the CD-ROM device reports a disk."""
        try:
            host, path = vmedia.aten_share(image)
        except vmedia.ImageError as error:
            raise IpmiError(str(error), "invalid") from error
        wanted = "smb://" + host + path.replace("\\", "/")

        def mount(session):
            devices = self._vm_devices(session)
            config = self._vm_config(session)
            if devices[vmedia.aten_device_ids(devices)[1]] != vmedia.ATEN_NO_DISK:
                current = self._vm_url(config)
                if current == wanted:
                    return {"method": "aten-smb", "image": wanted, "inserted": True,
                            "note": "this image was already inserted"}
                raise IpmiError(f"the BMC's virtual CD already holds {current or 'an image'}; unmount it first",
                                "busy")
            # Path characters are limited to letters, digits, spaces and _ $ . - \ (aten_share), so
            # the form can go out unencoded, as the BMC's own page sends it.
            self._vm_post(session, "/cgi/virtual_media_share_img.cgi", f"host={host}&path={path}&user=&pwd=")
            reply = self._vm_post(session, "/cgi/uisopin.cgi", "time_stamp=" + self._stamp())
            code = re.search(r"VMCOMCODE=(\d+)", reply)
            devices = self._vm_wait(session, True, wait)
            if devices[vmedia.aten_device_ids(devices)[1]] == vmedia.ATEN_NO_DISK:
                raise IpmiError("the BMC took the image but its virtual CD still reports no disk. It mounts the "
                                "share itself over SMB1 as a guest: check that the share answers SMB1 with "
                                "NTLMv1 for the BMC's address (sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh status "
                                "on the hub, and /var/log/kvm/vmedia-smb.log), that the file exists, and that the "
                                "BMC's Virtual Media Attach Mode is not Detach", "failed",
                                code.group(0) if code else reply[:200])
            return {"method": "aten-smb", "image": wanted, "inserted": True,
                    "bmc_reply": code.group(0) if code else reply[:200]}
        return self._vm_session(mount)

    def unmount_virtual_media(self, wait=None):
        def unmount(session):
            devices = self._vm_devices(session)
            config = self._vm_config(session)
            if devices[vmedia.aten_device_ids(devices)[1]] == vmedia.ATEN_NO_DISK:
                return {"method": "aten-smb", "inserted": False, "note": "nothing was inserted"}
            reply = self._vm_post(session, "/cgi/uisopout.cgi", "time_stamp=" + self._stamp())
            code = re.search(r"VMCOMCODE=(\d+)", reply)
            devices = self._vm_wait(session, False, wait)
            if devices[vmedia.aten_device_ids(devices)[1]] != vmedia.ATEN_NO_DISK:
                raise IpmiError("the BMC still reports a disk in its virtual CD after the eject", "failed",
                                code.group(0) if code else reply[:200])
            return {"method": "aten-smb", "ejected": self._vm_url(config), "inserted": False,
                    "bmc_reply": code.group(0) if code else reply[:200]}
        return self._vm_session(unmount)


# --- image helpers -----------------------------------------------------------

def _image_type(data):
    if data.startswith(b"BM"):
        return "bmp"
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    return None


def _to_png(data, kind):
    if kind == "bmp":
        return bmp_to_png(data)
    return data


def bmp_to_png(data):
    """Convert an uncompressed 8/16/24/32-bit BMP to PNG with only the standard library."""
    if data[:2] != b"BM" or len(data) < 54:
        raise ValueError("not a BMP image")
    offset = struct.unpack_from("<I", data, 10)[0]
    header_size, width, height, _, bpp, compression = struct.unpack_from("<IiiHHI", data, 14)
    top_down = height < 0
    height = abs(height)
    if width <= 0 or height <= 0 or width * height > 16_000_000:
        raise ValueError("unreasonable BMP size")
    masks = None
    if compression == 3:  # BI_BITFIELDS
        masks = struct.unpack_from("<III", data, 54)  # right after a 40-byte header, or inside a V4/V5 one
    elif compression != 0:
        raise ValueError("compressed BMP is not supported")
    palette = []
    if bpp <= 8:
        colors = struct.unpack_from("<I", data, 46)[0] or (1 << bpp)
        start = 14 + header_size
        palette = [(data[start + 4 * i + 2], data[start + 4 * i + 1], data[start + 4 * i])
                   for i in range(colors)]
    stride = ((width * bpp + 31) // 32) * 4
    if offset < 54 or len(data) < offset + stride * height:
        raise ValueError("incomplete BMP image")
    if bpp == 16 and masks is None:
        masks = (0x7C00, 0x03E0, 0x001F)

    def channel(value, mask):
        shift = (mask & -mask).bit_length() - 1
        top = mask >> shift
        return ((value & mask) >> shift) * 255 // top if top else 0

    rows = []
    for y in range(height):
        source_row = y if top_down else height - 1 - y
        base = offset + source_row * stride
        out = bytearray(b"\x00")  # PNG filter type: none
        if bpp == 24 or bpp == 32:
            step = bpp // 8
            row = data[base:base + width * step]
            for x in range(0, width * step, step):
                out += bytes((row[x + 2], row[x + 1], row[x]))
        elif bpp == 16:
            for x in range(width):
                value = struct.unpack_from("<H", data, base + 2 * x)[0]
                out += bytes((channel(value, masks[0]), channel(value, masks[1]), channel(value, masks[2])))
        elif bpp == 8:
            for x in range(width):
                out += bytes(palette[data[base + x]])
        else:
            raise ValueError(f"{bpp}-bit BMP is not supported")
        rows.append(bytes(out))

    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))


def board_generation(board):
    """'X9DRi-LN4+' -> ('X', 9). Supermicro boards are X<gen>, H<gen> (AMD) or B<gen> (blade)."""
    match = re.match(r"\s*([XHBMA])(\d{1,2})[A-Z]", board or "", re.IGNORECASE)
    return (match.group(1).upper(), int(match.group(2))) if match else (None, None)
