"""The ATEN web CGI that Supermicro X9 and X10 BMCs share: the logged-in session, form posts, the
console preview (screenshot), and virtual media through /cgi/op.cgi on X10 firmware.

Both generations run ATEN firmware. Their web interfaces share the login (/cgi/login.cgi and the
SID cookie), the console preview and the stored CD-ROM image settings. Virtual media differs:

- X9 (Nuvoton WPCM450): virtual_media_share_img.cgi, uisopin.cgi, uisopout.cgi and vmstatus.cgi.
  SupermicroX9Driver in supermicro.py drives those, through `session` and `post` here.
- X10 (ASPEED AST2400): /cgi/op.cgi with op=config_iso, mount_iso, umount_iso and vm_status. On
  the hub's X10DRU-XLL (BMC firmware 3.27, Redfish 1.0.0) Redfish has no virtual media at all:
  /redfish/v1/Managers/1/VM1/CfgCD and the standard VirtualMedia are 404. SupermicroDriver
  therefore tries Redfish first and falls back to op.cgi (`virtual_media` below).

The op.cgi sequence that mounted and booted an ISO on that X10 on 2026-12-16, each a form POST:

1. op=umount_iso, then about 3 s;
2. op=config_iso with host (the SMB server's IPv4 address), path (\\SHARE\\FILE.iso), user and pwd
   (both empty for a guest share), then about 2 s;
3. op=mount_iso, which answers VMCOMCODE=001 when the BMC takes it;
4. op=vm_status: device 0 (the CD-ROM image) reports status 255 while empty and 4 once mounted.

The X10 boots that virtual CD in legacy (BIOS) mode, even after set_boot_device cdrom efi=true, so an
image for it needs a BIOS El Torito entry.
"""

import contextlib
import re
import struct
import time

from ipmi import IpmiError
import vmedia
import web

# The `method` a result reports when it went through the web CGI rather than Redfish.
METHOD = "aten-web-cgi"


# --- the session and form posts ---------------------------------------------------------

@contextlib.contextmanager
def session(driver):
    """A web session logged in with the driver's BMC credentials (driver._web_session), logged out
    afterwards. A web error inside the block becomes IpmiError kind `unreachable`."""
    logged_in = driver._web_session()
    try:
        yield logged_in
    except web.WebError as error:
        raise IpmiError(str(error), "unreachable") from error
    finally:
        try:
            logged_in.request("/cgi/logout.cgi", timeout=5)
        except web.WebError:
            pass


def post(web_session, path, data, headers=None):
    """POST a form and return the reply text. A dict is form-encoded; a str goes out as it is, as the
    X9's own pages send it (unencoded backslashes). A refusal for lack of privilege raises kind
    `privilege`."""
    body = data.encode("latin-1") if isinstance(data, str) else data
    try:
        status, _, reply = web_session.request(path, body, headers=headers)
    except web.WebError as error:
        raise IpmiError(str(error), "unreachable") from error
    if status != 200:
        raise IpmiError(f"the BMC answered HTTP {status} to {path}", "failed")
    text = reply.decode("latin-1", "replace").strip()
    if "infficient priv" in text or "insufficient priv" in text:
        raise IpmiError("the BMC user lacks the privilege for virtual media (it needs an "
                        "administrator account on the BMC)", "privilege", text[:200])
    return text


def stamp():
    return str(int(time.time() * 1000))


FORM = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "X-Requested-With": "XMLHttpRequest"}


def stored_share(web_session):
    """The CD-ROM image share host and path stored on the BMC (ipmi.cgi VIRTUAL_MEDIA_SHARE_IMAGE.XML),
    or None when the BMC does not say. Its password is never returned."""
    try:
        text = post(web_session, "/cgi/ipmi.cgi", "VIRTUAL_MEDIA_SHARE_IMAGE.XML=(0,0)&time_stamp=" + stamp(),
                    FORM)
    except IpmiError as error:
        if error.kind == "privilege":
            raise
        return None
    return vmedia.aten_config(text)


def share_url(config):
    """smb://HOST/SHARE/FILE.iso from a stored share, or None."""
    if not config or not config.get("host") or not config.get("path"):
        return None
    return "smb://" + config["host"] + config["path"].replace("\\", "/")


def alert_inventory(driver):
    """Read ATEN SMTP and alert-table state without changing or testing alerts."""
    import alert_inventory as inventory
    errors = {}
    with session(driver) as web_session:
        try:
            config_text = post(web_session, "/cgi/ipmi.cgi", "CONFIG_INFO.XML=(0,0)&time_stamp=" + stamp(), FORM)
        except IpmiError as error:
            config_text = None
            errors["smtp"] = error.kind
        try:
            alert_text = post(web_session, "/cgi/ipmi.cgi", "ALERT_INFO.XML=(0,0)&time_stamp=" + stamp(), FORM)
        except IpmiError as error:
            alert_text = None
            errors["aten_alert_info"] = error.kind
    smtp = None
    destinations = []
    alert_valid = alert_text is not None
    if alert_text is not None:
        try:
            destinations = inventory.parse_aten_alert_info(alert_text)
        except ValueError:
            alert_valid = False
            errors["aten_alert_info"] = "malformed_response"
    if config_text is not None:
        try:
            smtp = inventory.parse_aten_smtp_config(config_text, alert_text if alert_valid else None)
        except ValueError:
            errors["smtp"] = "malformed_response"
    sources = []
    if smtp is not None:
        sources.append("aten-web-smtp")
    if alert_valid:
        sources.append("aten-web-alert-info")
    return {"smtp": smtp, "destinations": destinations, "source_errors": errors, "sources": sources}

def network_config(driver):
    """Read the ATEN network form and optional IPv6 form without changing settings."""
    import network_inventory
    with session(driver) as web_session:
        config_text = post(web_session, "/cgi/ipmi.cgi", "CONFIG_INFO.XML=(0,0)&time_stamp=" + stamp(), FORM)
        try:
            ipv6_text = post(web_session, "/cgi/ipmi.cgi", "CONFIG_IPV6.XML=(0,0)&time_stamp=" + stamp(), FORM)
        except IpmiError:
            # X9 firmware and some X10 builds do not expose the IPv6 form. The primary
            # CONFIG_INFO reply still carries hostname, IPv4, VLAN, RMCP port and link data.
            ipv6_text = None
        try:
            return network_inventory.parse_aten_network_config(config_text, ipv6_text)
        except ValueError:
            if ipv6_text is None:
                raise
            # The IPv6 form is optional on these firmware generations. A malformed optional
            # reply must not erase the primary IPv4/hostname/link inventory.
            return network_inventory.parse_aten_network_config(config_text, None)


# --- console preview ----------------------------------------------------------------------

def screenshot(driver, wait=6.0):
    """Ask the BMC to capture the host's screen and return (image bytes, mime type).

    `driver.screenshot_source` says where the image came from: the BMC's preview, or the hub's
    browser console while that holds the BMC's only iKVM session. Works on X9 and X10 firmware."""
    import supermicro  # the console-frame and image helpers live beside the drivers
    host = driver.target["host"]
    driver.screenshot_source = {"source": "bmc preview", "method": METHOD}
    if supermicro.local_ikvm_sessions(host):
        frame = supermicro.shared_console_frame(host)
        if frame:
            image, mime, age = frame
            driver.screenshot_source = {"source": "hub browser console", "age_seconds": round(age, 1)}
            return image, mime
    with session(driver) as web_session:
        # ATEN firmware variants: X9 uses CapturePreview.cgi; later ones use op.cgi sys_preview.
        triggers = (("/cgi/CapturePreview.cgi?IKVM_PREVIEW_XML=(0,0)&time_stamp=" + stamp(), None),
                    ("/cgi/op.cgi", {"op": "sys_preview", "_": ""}))
        fetch = "/cgi/url_redirect.cgi?url_name=Snapshot&url_type=img&time_stamp="
        deadline = time.monotonic() + wait
        for trigger, data in triggers:
            status, _, _ = web_session.request(trigger, data)
            if status != 200:
                continue
            while True:
                time.sleep(0.5)
                status, headers, body = web_session.request(fetch + stamp())
                image = supermicro._image_type(body)
                if status == 200 and image:
                    try:
                        if image == "bmp" and len(body) >= 26:
                            width, height = struct.unpack_from("<ii", body, 18)
                            if width < 320 or abs(height) < 200:
                                raise ValueError("BMC returned a preview placeholder")
                        return supermicro._to_png(body, image), "image/png" if image != "jpeg" else "image/jpeg"
                    except ValueError:
                        # Some X9 firmware serves the preview while it is still being written.
                        # Keep polling until the image is complete or the deadline expires.
                        pass
                if time.monotonic() > deadline:
                    break
        if supermicro.local_ikvm_sessions(host):
            raise IpmiError("the BMC did not produce a console preview: this hub's browser BMC console "
                            "(kvm-bmc-video) is connected to the BMC's iKVM, and the BMC serves one console "
                            "session at a time. That page shares its frames with the hub while it is open "
                            "and visible, but none arrived in the last %d s: bring the console tab to the "
                            "front (or reload it), or close it, and try again" % supermicro.CONSOLE_FRAME_MAX_AGE,
                            "busy")
        raise IpmiError("the BMC did not produce a console preview (the host may have no video "
                        "signal, or another iKVM session holds the console)", "unsupported")


# --- X10 virtual media through /cgi/op.cgi ------------------------------------------------------

# Seconds between the op.cgi steps: the pauses that worked live, then how long to poll vm_status
# for the CD to show up or go. Tests set them to 0.
OP_WAITS = {"after_unmount": 3.0, "after_config": 2.0, "mount": 30.0, "unmount": 30.0, "poll": 1.0}
OP_CD = 0          # vm_status's device 0 is the CD-ROM image (X10 firmware 3.27)
OP_MOUNTED = 4     # its status once an image is mounted; 255 (vmedia.ATEN_NO_DISK) while empty


def op(web_session, name, **fields):
    """One /cgi/op.cgi call, form-encoded as the X10's own page sends it; returns the reply text."""
    return post(web_session, "/cgi/op.cgi", {"op": name, **fields, "_": ""})


def op_devices(text):
    """vm_status's reply -> {device id: status code}. Raises IpmiError for a reply without device 0.

    Read as the X9's vmstatus.cgi XML (<DEVICE ID="0" STATUS="255"/>, with an optional
    <CODE NO="1"/>); the live X10 reported device 0 as 255 empty and 4 mounted."""
    code = re.search(r'<CODE\s+NO="(\d+)"', text or "", re.IGNORECASE)
    if code and code.group(1) != "1":
        raise IpmiError(f"the BMC reports virtual media error code {code.group(1)}", "failed", (text or "")[:200])
    devices = {}
    for attributes in re.findall(r"<DEVICE\b([^>]*)>", text or "", re.IGNORECASE):
        values = {key.upper(): value for key, value in re.findall(r'(\w+)\s*=\s*"(\d+)"', attributes)}
        if "ID" in values and "STATUS" in values:
            devices[int(values["ID"])] = int(values["STATUS"])
    if OP_CD not in devices:
        raise IpmiError("the BMC's vm_status reply does not list the CD-ROM image (device 0); the reply is in "
                        "the error detail", "failed", (text or "")[:200])
    return devices


def _op_wait(web_session, inserted, wait):
    deadline = time.monotonic() + wait
    while True:
        devices = op_devices(op(web_session, "vm_status"))
        if (devices[OP_CD] != vmedia.ATEN_NO_DISK) == inserted or time.monotonic() >= deadline:
            return devices
        time.sleep(OP_WAITS["poll"])


def _op_report(devices, config):
    image = share_url(config)
    cd = devices[OP_CD]
    entry = {"id": str(OP_CD), "device": OP_CD, "media_types": ["CD"], "inserted": cd != vmedia.ATEN_NO_DISK,
             "status_code": cd}
    if entry["inserted"] and image:
        entry["image"] = image
    others = [{"id": str(number), "device": number, "media_types": [],
               "inserted": status != vmedia.ATEN_NO_DISK, "status_code": status}
              for number, status in sorted(devices.items()) if number != OP_CD]
    return {"method": METHOD, "devices": [entry, *others],
            "share": {"image": image, "user_set": config.get("user_set")} if config else None}


def _scrub(error, secret):
    """The same IpmiError without `secret` in its message or detail (a BMC may echo a request back)."""
    if not secret or (secret not in str(error) and secret not in str(error.detail or "")):
        return error
    return IpmiError(str(error).replace(secret, "(removed)"), error.kind,
                     str(error.detail).replace(secret, "(removed)") if error.detail else error.detail)


def op_status(driver):
    with session(driver) as web_session:
        return _op_report(op_devices(op(web_session, "vm_status")), stored_share(web_session))


def op_mount(driver, image):
    """Store the share on the BMC, mount it, and wait until the CD-ROM image reports a disk. The share
    login comes from the target's vmedia_user / vmedia_password (empty: a guest), never the URL."""
    try:
        host, path = vmedia.x10_share(image)
    except vmedia.ImageError as error:
        raise IpmiError(str(error), "invalid") from error
    wanted = "smb://" + host + path.replace("\\", "/")
    user = driver.target.get("vmedia_user") or ""
    password = driver.target.get("vmedia_password") or ""

    def mount(web_session):
        devices = op_devices(op(web_session, "vm_status"))
        if devices[OP_CD] != vmedia.ATEN_NO_DISK:
            current = share_url(stored_share(web_session))
            if current == wanted:
                return {"method": METHOD, "image": wanted, "inserted": True, "note": "this image was already inserted"}
            raise IpmiError(f"the BMC's virtual CD already holds {current or 'an image'}; unmount it first", "busy")
        # As in the sequence that worked live: clear any half-finished earlier mount first.
        op(web_session, "umount_iso")
        time.sleep(OP_WAITS["after_unmount"])
        op(web_session, "config_iso", host=host, path=path, user=user, pwd=password)
        time.sleep(OP_WAITS["after_config"])
        reply = op(web_session, "mount_iso")
        code = re.search(r"VMCOMCODE=(\d+)", reply)
        if not code or code.group(1) != "001":
            raise IpmiError("the BMC refused the mount: mount_iso answered "
                            + (code.group(0) if code else "without a VMCOMCODE") + ", not VMCOMCODE=001. Check "
                            "the image on the BMC's own Virtual Media page, and that no other virtual media "
                            "session (a Java or HTML5 iKVM) holds the drive", "failed", reply[:200])
        devices = _op_wait(web_session, True, OP_WAITS["mount"])
        if devices[OP_CD] == vmedia.ATEN_NO_DISK:
            raise IpmiError("the BMC took the image (VMCOMCODE=001) but its virtual CD still reports no disk. It "
                            "mounts the share itself: check that the share lets the BMC's address in (sudo bash "
                            "/opt/pikvm/scripts/bmc_vmedia_share.sh status on the hub, and "
                            "/var/log/kvm/vmedia-smb.log) and that the file exists", "failed", code.group(0))
        return {"method": METHOD, "image": wanted, "inserted": True, "status_code": devices[OP_CD],
                "user_set": bool(user), "bmc_reply": code.group(0)}

    try:
        with session(driver) as web_session:
            return mount(web_session)
    except IpmiError as error:
        raise _scrub(error, password) from None


def op_unmount(driver):
    with session(driver) as web_session:
        devices = op_devices(op(web_session, "vm_status"))
        if devices[OP_CD] == vmedia.ATEN_NO_DISK:
            return {"method": METHOD, "inserted": False, "note": "nothing was inserted"}
        config = stored_share(web_session)
        reply = op(web_session, "umount_iso")
        code = re.search(r"VMCOMCODE=(\d+)", reply)
        devices = _op_wait(web_session, False, OP_WAITS["unmount"])
        if devices[OP_CD] != vmedia.ATEN_NO_DISK:
            raise IpmiError("the BMC still reports a disk in its virtual CD after umount_iso", "failed",
                            code.group(0) if code else reply[:200])
        return {"method": METHOD, "ejected": share_url(config), "inserted": False,
                "bmc_reply": code.group(0) if code else reply[:200]}


# --- SupermicroDriver (X10 and later): Redfish first, else the web CGI ---------------------------

def capabilities(driver, caps):
    """What the web CGI adds to a Supermicro driver's capabilities, unless the target has web = off."""
    web_on = driver.target.get("web") != "off"
    return {"screenshot": web_on, "virtual_media": bool(caps.get("virtual_media")) or web_on}


def virtual_media(driver, operation):
    """Run `operation` ("status", ("insert", image) or "eject") on a Supermicro X10+ BMC: over Redfish
    (standard VirtualMedia or the OEM VM1/CfgCD) when its service has either, else over op.cgi.

    The choice is made before anything changes, so a mount never goes to both. Once Redfish has shown it
    has no virtual media, the driver remembers that and goes straight to the web CGI."""
    import redfish
    name, *args = operation if isinstance(operation, tuple) else (operation,)
    reason = getattr(driver, "redfish_vmedia_missing", None)
    if reason is None and driver.redfish is None:
        reason = "no Redfish service was found for this BMC"
    elif reason is None:
        client = driver.redfish
        try:
            interface = redfish.smc_interface(client, redfish.smc_prefers_oem(client, driver.board,
                                                                               driver.redfish_version))
        except IpmiError as error:
            if error.kind != "unsupported":
                raise
            reason = str(error)
        else:
            return redfish.smc_virtual_media(client, operation, interface=interface)
        driver.redfish_vmedia_missing = reason
    if driver.target.get("web") == "off":
        raise IpmiError(f"no virtual media: {reason}, and this target's web interface is off (web = off), "
                        "which the BMC's web CGI fallback needs", "unsupported")
    result = {"status": op_status, "insert": op_mount, "eject": op_unmount}[name](driver, *args)
    return {**result, "fallback_reason": reason}
