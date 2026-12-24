"""Where thermal frames come from.

fake  A synthetic heat map for tests and demos: a warm blob that circles the frame over a slightly
      uneven background, plus an optional fixed hot spot. Deterministic for a given time.
uvc   A radiometric USB (UVC) camera of the Topdon TC001 / InfiRay P2 kind, read through ffmpeg.
      UNVERIFIED: written from public community notes, never run against a camera (see
      docs/THERMAL-CAMERA.md). These cameras send a YUYV frame twice the sensor's height: the top
      half is a picture, the bottom half is one little-endian 16-bit value per pixel in 1/64 kelvin.
"""

import math
import os
import select
import struct
import subprocess
import threading

from camera_frames import Frame


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- fake

class FakeSource:
    paced = False   # the service sleeps between frames

    def __init__(self, width=64, height=48, ambient_c=27.0, blob_c=52.0, hotspot=None, period_s=40.0):
        self.width, self.height = width, height
        self.ambient_c, self.blob_c = ambient_c, blob_c
        self.hotspot = hotspot          # (fx, fy, radius, peak_c) or None
        self.period_s = period_s

    def frame_at(self, t):
        angle = 2 * math.pi * (t % self.period_s) / self.period_s
        blob_x, blob_y = 0.5 + 0.28 * math.cos(angle), 0.5 + 0.22 * math.sin(angle)
        values = []
        for y in range(self.height):
            fy = (y + 0.5) / self.height
            for x in range(self.width):
                fx = (x + 0.5) / self.width
                # Top of the frame a little warmer, and a fixed per-pixel texture of +-0.3 degrees.
                value = self.ambient_c + 1.5 * (1 - fy) + ((x * 7919 + y * 104729) % 61 - 30) / 100
                distance = (fx - blob_x) ** 2 + (fy - blob_y) ** 2
                value = max(value, self.ambient_c + (self.blob_c - self.ambient_c) * math.exp(-distance / 0.012))
                if self.hotspot:
                    hx, hy, radius, peak = self.hotspot
                    distance = (fx - hx) ** 2 + (fy - hy) ** 2
                    value = max(value, self.ambient_c + (peak - self.ambient_c) *
                                math.exp(-distance / (2 * radius * radius)))
                values.append(value)
        return Frame(self.width, self.height, values)

    def read(self, now):
        return self.frame_at(now)

    def close(self):
        pass


# ---------------------------------------------------------------- uvc

KELVIN = 273.15


def parse_uvc_frame(data, width, height, units_per_kelvin=64.0):
    """Temperatures from one raw YUYV frame of width x (2 * height): the bottom half's 16-bit
    little-endian words, each in 1/units_per_kelvin kelvin. Raises SourceError."""
    expected = width * height * 2 * 2
    if len(data) != expected:
        raise SourceError(f"frame is {len(data)} bytes, expected {expected} for {width}x{2 * height} YUYV")
    words = struct.unpack(f"<{width * height}H", data[width * height * 2:])
    values = [word / units_per_kelvin - KELVIN for word in words]
    low, high = min(values), max(values)
    # A camera in plain picture mode sends luma here, which decodes to absurd temperatures.
    if low < -60 or high > 700:
        raise SourceError(f"implausible temperatures ({low:.0f} to {high:.0f} degrees C): "
                          "not a radiometric frame, or a different layout")
    return Frame(width, height, values)


class UvcSource:
    """Frames from ffmpeg reading the camera's raw YUYV stream at the configured rate."""

    paced = True    # ffmpeg delivers frames at the configured rate

    def __init__(self, device="/dev/video0", width=256, height=192, fps=2.0, ffmpeg="ffmpeg",
                 units_per_kelvin=64.0, spawn=subprocess.Popen, stall_s=10.0, start_s=20.0):
        self.device, self.width, self.height = device, width, height
        self.fps, self.ffmpeg, self.units_per_kelvin = fps, ffmpeg, units_per_kelvin
        self.spawn = spawn
        # ffmpeg is restarted after stall_s without a byte (never less than three frame times),
        # and is given start_s for the first one while it opens the camera.
        self.stall_s = max(stall_s, 3 / fps)
        self.start_s = max(start_s, self.stall_s)
        self.starting = False
        self.process = None
        self.stuck = None   # a killed ffmpeg that has not exited yet
        self.lock = threading.Lock()
        self.closed = False

    def command(self):
        return [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-f", "v4l2", "-input_format", "yuyv422", "-video_size", f"{self.width}x{self.height * 2}",
                "-i", self.device, "-r", f"{self.fps:g}", "-f", "rawvideo", "-pix_fmt", "yuyv422", "-"]

    def _start(self):
        if self.stuck is not None:
            if self.stuck.poll() is None:
                raise SourceError("the previous ffmpeg has not exited")
            self.stuck = None
        if not os.path.exists(self.device):
            raise SourceError(f"{self.device} does not exist: is the camera plugged in?")
        try:
            self.process = self.spawn(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL)
        except OSError as error:
            raise SourceError(f"cannot start ffmpeg: {error}") from None
        self.starting = True

    def read(self, now):
        with self.lock:
            if self.closed:
                raise SourceError("the camera is closed")
            if self.process is None or self.process.poll() is not None:
                self._start()
            process = self.process
        # close() must be able to terminate ffmpeg even when no bytes arrive.
        size = self.width * self.height * 4
        data = bytearray()
        # Read the descriptor itself, so select() sees everything that has not been read.
        pipe = process.stdout.fileno()
        while len(data) < size:
            limit = self.start_s if self.starting else self.stall_s
            ready = select.select([pipe], [], [], limit)[0]
            chunk = os.read(pipe, size - len(data)) if ready else b""
            if not chunk:
                with self.lock:
                    if self.process is process:
                        self._stop()
                process.stdout.close()
                raise SourceError("the camera stream ended" if ready
                                  else f"the camera sent nothing for {limit:g} s")
            self.starting = False
            data += chunk
        return parse_uvc_frame(bytes(data), self.width, self.height, self.units_per_kelvin)

    def _stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.stuck = process

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()


def make_source(config):
    if config["source"] == "fake":
        return FakeSource(config["fake_width"], config["fake_height"], config["fake_ambient_c"],
                          config["fake_blob_c"], config["fake_hotspot"])
    if config["source"] == "uvc":
        return UvcSource(config["uvc_device"], config["uvc_width"], config["uvc_height"], config["fps"],
                         config["uvc_ffmpeg"], config["uvc_units_per_kelvin"], stall_s=config["stale_s"])
    raise SourceError(f"unknown source {config['source']!r}")
