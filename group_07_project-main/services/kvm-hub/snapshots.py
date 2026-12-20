"""Screen snapshots for the home page's dashboard: the latest picture of each server's screen.

A snapshot only grabs an image; it never asks the screen model (that costs money). The image
comes the same way the screen reader's does (ScreenReader.grab: the BMC preview, the hub's
browser console frame while that holds an X9's only iKVM session, or the hub's capture for a
server wired to it), at most once per server every MIN_INTERVAL_S, whether the last try worked
or not: X9 BMCs allow few web sessions. Between tries, and when a try fails, the newest frame
the hub already holds is served with its age and source:

- the last snapshot taken here (kept in memory only, so nothing is written to the SD card);
- the frame behind the server's last screen reading (screen-frames/, screen_read.py), and any frame
  a screen reading grabbed since (one the rate limit kept from the model is not saved there);
- the browser BMC console's last shared frame (/run/kvm/console-frames, supermicro.py), which kvm-hub
  also hands over by server name as it stores it (note()).

docs/RACK.md describes the routes (GET /hub/api/snapshots...).
"""

import calendar
import hashlib
import os
import threading
import time

MIN_INTERVAL_S = 60
MAX_ERROR_CHARS = 200
CONSOLE_FRAME_DRIVERS = ("supermicro-x9", "supermicro", "auto")


def iso(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def parse_iso(text):
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return None


def image_mime(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    return None


def console_frame(target):
    """(bytes, mime, mtime) of the browser console's last frame for this target's BMC, any age, or None."""
    if target.get("driver") not in CONSOLE_FRAME_DRIVERS or target.get("web") == "off":
        return None
    try:
        import supermicro  # kvm-mcp; on sys.path in kvm-hub
        path = supermicro.console_frame_path(target.get("host"))
        with path.open("rb") as stream:
            taken = os.fstat(stream.fileno()).st_mtime
            data = stream.read()
    except (ImportError, OSError, ValueError):
        return None
    mime = image_mime(data)
    return (data, mime, taken) if mime else None


class Snapshots:
    """Latest screen image per server for the dashboard (attached to kvm-hub as service.snapshots)."""

    def __init__(self, hub, screen, clock=time.time, min_interval_s=MIN_INTERVAL_S, console_frame=console_frame):
        self.hub = hub
        self.screen = screen          # ScreenReader: grab(), frame() and last(); never read()
        self.clock = clock
        self.min_interval_s = min_interval_s
        self.console_frame = console_frame
        self.lock = threading.Lock()
        self.locks = {}               # server -> lock held while its BMC is asked
        self.held = {}                # server -> {image, mime, taken, source, sha256}
        self.noted = {}               # server -> {kept_by: (taken, image, mime, source)} from note()
        self.tries = {}               # server -> {at, error, kind}
        listeners = getattr(screen, "frame_listeners", None)
        if listeners is not None:  # every frame a screen reading grabs
            listeners.append(self._read_frame)

    def _read_frame(self, server, image, mime, source, taken):
        self.note(server, image, mime, source, "screen reading", taken)

    def note(self, server, image, mime, source, kept_by, taken=None):
        """A frame of server's screen made elsewhere (a screen reading, the browser console), now.
        mime None: from the image's own bytes."""
        if image_mime(image) is None:
            return
        mime = mime or image_mime(image)
        with self.lock:
            self.noted.setdefault(server, {})[kept_by] = (self.clock() if taken is None else taken, image, mime, source)

    def _server_lock(self, server):
        with self.lock:
            return self.locks.setdefault(server, threading.Lock())

    def _due(self, server):
        last = self.tries.get(server)
        return last is None or self.clock() - last["at"] >= self.min_interval_s

    def refresh(self, server):
        """Take a new snapshot when the last try is at least min_interval_s old. Never raises: a failed
        try is kept as the server's error, and the frames held before stay."""
        with self._server_lock(server):
            if not self._due(server):
                return False
            started = self.clock()
            error = kind = None
            try:
                image, mime, info = self._grab(server)
                if image is None:
                    # No preview at all: the host has no video signal or another iKVM session holds
                    # the console (aten_web.py cannot tell which). The dashboard composes the short
                    # power-aware caption for this kind; the screen reading keeps the long version.
                    error = "the BMC made no preview image"
                    kind = "no_preview"
                else:
                    taken = self.clock() - (info or {}).get("age_seconds", 0)
                    with self.lock:
                        self.held[server] = {"image": image, "mime": mime, "taken": taken,
                                             "source": (info or {}).get("source") or "bmc preview",
                                             "sha256": hashlib.sha256(image).hexdigest()}
            except Exception as error_:  # a BMC, driver or capture failure; the dashboard shows it
                error = str(error_) or type(error_).__name__
                # "busy": an iKVM viewer holds the X9's only console session, so it makes no preview.
                kind = getattr(error_, "kind", None)
            with self.lock:
                self.tries[server] = {"at": started, "error": error[:MAX_ERROR_CHARS] if error else None,
                                      "kind": kind if isinstance(kind, str) else None}
            return error is None

    def _grab(self, server):
        try:
            driver = self.hub.driver(server)
        except Exception:
            # No BMC answer: a server wired to the hub's capture can still be shown. Otherwise the
            # BMC's own error says why (not grab()'s "no screen source", which reads as a config fault).
            if not (self.hub.targets.get(server) or {}).get("capture"):
                raise
            driver = None
        return self.screen.grab(server, "auto", driver)

    def _candidates(self, server):
        """Every frame the hub holds for the server: (taken, image, mime, source, kept_by)."""
        found = []
        with self.lock:
            held = self.held.get(server)
            noted = dict(self.noted.get(server) or {})
        if held:
            found.append((held["taken"], held["image"], held["mime"], held["source"], "snapshot"))
        for kept_by, (taken, image, mime, source) in noted.items():
            found.append((taken, image, mime, source, kept_by))
        try:
            frame = self.screen.frame(server)
            reading = self.screen.last(server) or {}
        except Exception:
            frame, reading = None, {}
        if frame:
            details = reading.get("frame") or {}
            taken = parse_iso(details.get("taken_at") or reading.get("read_at"))
            if taken is not None and not details.get("taken_at"):
                taken -= details.get("age_seconds", 0)
            if taken is not None:
                found.append((taken, frame[0], frame[1], reading.get("source") or "bmc preview", "screen reading"))
        target = self.hub.targets.get(server) or {}
        shared = self.console_frame(target)
        if shared:
            found.append((shared[2], shared[0], shared[1], "hub browser console", "browser console"))
        return found

    def latest(self, server):
        """The newest frame held for the server as (taken, image, mime, source, kept_by), or None."""
        found = self._candidates(server)
        return max(found, key=lambda entry: entry[0]) if found else None

    def image(self, server):
        newest = self.latest(server)
        return (newest[1], newest[2]) if newest else None

    def meta(self, server):
        """What the dashboard shows beside the picture. stored: the frame is not from this hub's own
        last try (it failed, or it was older than the newest frame kept elsewhere)."""
        now = self.clock()
        newest = self.latest(server)
        with self.lock:
            last = dict(self.tries.get(server) or {})
            held = self.held.get(server)
        out = {"server": server, "has_frame": newest is not None, "min_interval_s": self.min_interval_s}
        if newest:
            taken, image, mime, source, kept_by = newest
            out.update(taken_at=iso(taken), age_s=round(max(0.0, now - taken)), source=source, kept_by=kept_by,
                       mime=mime, bytes=len(image), sha256=hashlib.sha256(image).hexdigest(),
                       stored=kept_by != "snapshot" or bool(last.get("error")))
        if last:
            out["last_try"] = {"at": iso(last["at"]), "ok": not last.get("error")}
            if last.get("error"):
                out["error"] = last["error"]
                if last.get("kind"):
                    out["error_kind"] = last["kind"]
            out["next_try_s"] = max(0, round(self.min_interval_s - (now - last["at"])))
        elif held is None:
            out["next_try_s"] = 0
        return out

    def snapshot(self, server):
        """GET /hub/api/snapshots/<server>: a new snapshot if one is due, then its meta."""
        self.refresh(server)
        return self.meta(server)

    def overview(self):
        """GET /hub/api/snapshots: every configured server's meta, without asking any BMC."""
        return {"servers": [self.meta(name) for name in sorted(self.hub.targets)],
                "min_interval_s": self.min_interval_s}
