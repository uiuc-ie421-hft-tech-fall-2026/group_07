"""Virtual media (a virtual CD/DVD from the BMC): image addresses, the allow list, ATEN replies.

A BMC can present an ISO image to the host as a USB CD-ROM. Where the image comes from
depends on the BMC:

- Supermicro X9 (ATEN firmware, Nuvoton WPCM450) mounts it from an SMB share itself, with
  the Linux 2.6.17 kernel CIFS client: SMB1 only, NTLMv1 (see docs/BMC-VIRTUAL-MEDIA.md).
  Its web CGI takes a share host and a path such as \\vmedia\\ubuntu.iso.
- Supermicro X10 takes the same host and path, through Redfish's OEM VM1/CfgCD where the
  firmware has it, else through its web CGI /cgi/op.cgi (aten_web.py).
- Redfish BMCs take a URL (HTTP, HTTPS, CIFS or NFS, depending on the BMC) through the
  standard VirtualMedia resource.

The agent passes one URL either way: smb://HOST/SHARE/FILE.iso, http(s)://..., nfs://....
A mount is refused unless the URL starts with one of the target's `vmedia_sources`
(bmc-targets.ini), so an agent cannot point a server at an arbitrary image.
"""

import ipaddress
import re
import urllib.parse

SCHEMES = {"smb": "CIFS", "cifs": "CIFS", "http": "HTTP", "https": "HTTPS", "nfs": "NFS"}
IMAGE_SUFFIXES = (".iso", ".img")
MAX_URL = 512


class ImageError(ValueError):
    pass


def parse_image(url):
    """Check an image URL and return its parts: {url, scheme, protocol, host, path}.

    Credentials in the URL are refused: tool arguments go to the audit log."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise ImageError(f"image must be a URL of at most {MAX_URL} characters")
    if any(ord(ch) < 0x21 and ch != " " or ord(ch) == 0x7F for ch in url):
        raise ImageError("image URL contains control characters")
    if url.startswith("\\\\"):
        # A Windows UNC path, \\host\share\file.iso, is the same as smb://host/share/file.iso.
        url = "smb://" + url[2:].replace("\\", "/")
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        # A malformed bracketed host (smb://[bad/x.iso) makes urlsplit itself raise a bare
        # ValueError; callers only except ImageError, so the contract requires wrapping it here.
        raise ImageError("image URL is malformed") from None
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES:
        raise ImageError("image must be an smb://, http://, https:// or nfs:// URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ImageError("put no user name or password in the image URL (the share must allow the BMC "
                         "as a guest); tool arguments are written to the audit log")
    if parts.query or parts.fragment:
        if scheme in ("smb", "cifs", "nfs"):
            raise ImageError("an smb:// or nfs:// image URL takes no query or fragment")
    host = parts.hostname or ""
    if not host:
        raise ImageError("image URL has no host")
    try:
        port = parts.port
    except ValueError:
        raise ImageError("image URL has an invalid port") from None
    path = urllib.parse.unquote(parts.path)
    if any(ord(ch) < 0x21 and ch != " " or ord(ch) == 0x7F for ch in path):
        raise ImageError("image URL contains control characters")
    segments = path.split("/")
    if not path.startswith("/") or any(segment in (".", "..") for segment in segments) or "\\" in path:
        raise ImageError("image path must be absolute, without '.', '..' or backslashes")
    if not path.lower().endswith(IMAGE_SUFFIXES):
        raise ImageError("image must be an .iso or .img file")
    return {"url": urllib.parse.urlunsplit((scheme, parts.netloc, parts.path, parts.query, "")),
            "scheme": "smb" if scheme == "cifs" else scheme, "protocol": SCHEMES[scheme],
            "host": host.lower(), "port": port, "path": path}


def parse_sources(value):
    """`vmedia_sources` from bmc-targets.ini: space-separated URL prefixes -> list of parsed prefixes.

    A prefix names a folder (ends with /) or one image file."""
    sources = []
    for item in (value or "").split():
        try:
            if item.endswith("/"):
                parsed = parse_image(item + "x.iso")
                parsed["path"] = parsed["path"][:-len("x.iso")]
                parsed["url"] = parsed["url"][:-len("x.iso")]
            else:
                parsed = parse_image(item)
        except ImageError as error:
            raise ImageError(f"vmedia_sources entry {item!r}: {error}") from None
        sources.append(parsed)
    return sources


def allowed(image, sources):
    """Whether a parsed image lies under one of the parsed source prefixes."""
    for source in sources:
        if (image["scheme"], image["host"], image["port"]) != (source["scheme"], source["host"], source["port"]):
            continue
        if source["path"].endswith("/") and image["path"].startswith(source["path"]) or \
                image["path"] == source["path"]:
            return True
    return False


def insertion_state(inserted, image=None, *, inserted_present=True, presence_implies_inserted=False,
                    image_field_present=False):
    """Normalize insertion evidence to (inserted, state, reason).

    `inserted` is True/False only for an exact answer. Missing or malformed evidence has state
    "uncertain", and evidence that cannot agree with itself has state "contradictory"; both use
    None rather than guessing that the drive is empty. Some interfaces (Supermicro's VM1) expose
    a device member only while media is attached: for those, `presence_implies_inserted` makes
    the member's existence positive inserted evidence unless an explicitly empty image field
    contradicts it."""
    if isinstance(inserted, bool):
        if inserted is False and image:
            return None, "contradictory", "Inserted is false while an image is still reported"
        return inserted, None, None
    if inserted_present:
        return None, "uncertain", "Inserted is present but not a boolean"
    if presence_implies_inserted:
        if image_field_present and not image:
            return None, "contradictory", "the device member exists but its image field is empty while Inserted is missing"
        return True, None, None
    return None, "uncertain", "Inserted is missing"


# --- Supermicro X9 (ATEN web CGI) ---------------------------------------------

# The X9 web page's own check of the image path (js/utils.js CheckPath in Supermicro's GPL SDK
# for X9 firmware 3.17): \share\[folder\]file.iso, letters, digits, _ $ . - and spaces.
ATEN_PATH_RE = re.compile(r"^\\[a-zA-Z0-9_$.\- ]+(?:\\[a-zA-Z0-9_$.\- ]+)*\\[a-zA-Z0-9_$.\- ]+\.[iI][sS][oO]$")
ATEN_NO_DISK = 0xFF


def aten_share(image):
    """(host, path) for the X9's CD-ROM image form, from a parsed smb:// image."""
    if image["scheme"] != "smb":
        raise ImageError("Supermicro X9 BMCs read images from an SMB share only: use "
                         "smb://HOST/SHARE/FILE.iso (scripts/bmc_vmedia_share.sh sets one up on the hub)")
    if image["port"] not in (None, 445):
        raise ImageError("the X9 BMC always connects to SMB port 445")
    try:
        ipaddress.IPv4Address(image["host"])
    except ValueError:
        raise ImageError("give the SMB host as an IPv4 address: the X9 BMC may not resolve names") from None
    path = image["path"].replace("/", "\\")
    if not ATEN_PATH_RE.fullmatch(path):
        raise ImageError("the X9 BMC accepts only \\SHARE\\[FOLDER\\]FILE.iso, with letters, digits, "
                         "spaces and _ $ . - in the names")
    return image["host"], path


def x10_share(image):
    """(Host, Path) for a Supermicro X10's image settings, from a parsed smb:// image: Host is the
    share's IPv4 address, Path is \\SHARE\\[FOLDER\\]FILE.iso. Used for the Redfish 1.0 OEM
    VM1/CfgCD and for the web CGI's op=config_iso (aten_web.py).

    The web CGI took exactly this form on the X10DRU-XLL (firmware 3.27, 2026-12-16). For VM1/CfgCD,
    Supermicro FAQ 32432 says only that it holds the image's "host, path, username and password";
    that its Path takes the same form is an ASSUMPTION carried over from the ATEN firmware both
    generations share, as are the X9's path character rules for both."""
    if image["scheme"] != "smb":
        raise ImageError("the Supermicro X10 BMC reads virtual media images from an SMB share only: "
                         "use smb://HOST/SHARE/FILE.iso")
    if image["port"] not in (None, 445):
        raise ImageError("the X10 BMC's image settings take no SMB port; the share must answer on 445")
    try:
        ipaddress.IPv4Address(image["host"])
    except ValueError:
        raise ImageError("give the SMB host as an IPv4 address: the X10 BMC may not resolve names") from None
    path = image["path"].replace("/", "\\")
    if not ATEN_PATH_RE.fullmatch(path):
        raise ImageError("the X10 BMC image path must be \\SHARE\\[FOLDER\\]FILE.iso, with letters, digits, "
                         "spaces and _ $ . - in the names")
    return image["host"], path


def aten_status(text):
    """vmstatus.cgi's XML -> {device id: status code}. Raises ImageError for anything else.

    CODE 1 is success; STATUS 255 means no disk. Firmware 3.17 numbers the floppy and CD
    1 and 2; the live X9 firmware 3.19 numbers them 0 and 1."""
    code = re.search(r'<CODE\s+NO="(\d+)"', text or "")
    if not code:
        raise ImageError("the BMC's virtual media status is not the expected XML (session expired?)")
    if code.group(1) != "1":
        raise ImageError(f"the BMC reports virtual media error code {code.group(1)}")
    devices = {int(number): int(status)
               for number, status in re.findall(r'<DEVICE\s+ID="(\d+)"\s+STATUS="(\d+)"', text)}
    if not ({1, 2} <= devices.keys() or {0, 1} <= devices.keys()):
        raise ImageError("the BMC's virtual media status lists no CD-ROM device")
    return devices


def aten_device_ids(devices):
    """Return the firmware's (floppy, CD) IDs after aten_status validates the pair."""
    return (1, 2) if 2 in devices else (0, 1)


def aten_config(text):
    """ipmi.cgi VIRTUAL_MEDIA_SHARE_IMAGE.XML -> {host, path, user_set}; never the password."""
    match = re.search(r"<VM\b([^>]*)>", text or "")
    if not match:
        return None
    attributes = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1)))
    return {"host": attributes.get("HOST") or None, "path": attributes.get("PATH") or None,
            "user_set": bool(attributes.get("USER"))}
