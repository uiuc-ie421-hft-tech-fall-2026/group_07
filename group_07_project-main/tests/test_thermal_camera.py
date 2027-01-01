"""Thermal camera (S4): the frame maths and PNG encoder, the UVC frame parser against hand-made
buffers, the fake source, the sidecar, kvm-web's /api/thermal-camera/* proxy with roles and audit,
the monitor's threshold alerts and the agent's read_thermal_camera tool. Run after `make`."""

import base64
import hashlib
import importlib.util
import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zlib

from server_fixture import PROJECT, ServerFixture

SERVICE = PROJECT / "services" / "kvm-thermal-camera"
sys.path.insert(0, str(SERVICE))
sys.path.insert(0, str(PROJECT / "services" / "kvm-mcp"))
import camera_frames as frames  # noqa: E402
import camera_sources as sources  # noqa: E402
import server as mcp_server  # noqa: E402
import thermal_camera as mcp_thermal  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sidecar = load("thermal_camera_sidecar", SERVICE / "main.py")
monitor = load("kvm_monitor_thermal", PROJECT / "services" / "kvm-monitor" / "monitor.py")

CONFIG = """\
ENABLED=1
SOURCE=fake
SERVER=x9-lab
FAKE_HOTSPOT=0.7,0.3,0.06,91
REGION_CPU1=0.6,0.2,0.25,0.25,80,90
REGION_psu=0,0.6,0.3,0.4,60
SNAPSHOT_DIR={folder}
"""


def decode_png(data):
    """(width, height, rows of RGB bytes), checking the signature, every CRC and the filters."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    position, chunks = 8, []
    while position < len(data):
        (length,) = struct.unpack(">I", data[position:position + 4])
        kind = data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        (crc,) = struct.unpack(">I", data[position + 8 + length:position + 12 + length])
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == crc, f"bad CRC on {kind}"
        chunks.append((kind, body))
        position += 12 + length
    assert [kind for kind, _ in chunks][0] == b"IHDR" and chunks[-1][0] == b"IEND"
    width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    assert (depth, colour, interlace) == (8, 2, 0)
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride = width * 3 + 1
    assert len(raw) == stride * height
    rows = [raw[row * stride:(row + 1) * stride] for row in range(height)]
    assert all(row[0] == 0 for row in rows)
    return width, height, [row[1:] for row in rows]


class FrameTest(unittest.TestCase):
    def test_png_encoder_round_trips_pixels(self):
        rgb = bytes(range(18))
        width, height, rows = decode_png(frames.encode_png(3, 2, rgb))
        self.assertEqual((width, height), (3, 2))
        self.assertEqual(b"".join(rows), rgb)
        with self.assertRaises(ValueError):
            frames.encode_png(3, 2, rgb[:-1])

    def test_false_colour_runs_cold_dark_to_hot_bright_and_images_stay_bounded(self):
        frame = frames.Frame(3, 1, [0.0, 50.0, 100.0])
        rgb = frames.false_colour(frame, 0, 100)
        self.assertEqual(rgb[:3], frames.PALETTE[0])
        self.assertEqual(rgb[:3], b"\x00\x00\x00")
        self.assertEqual(rgb[6:], frames.PALETTE[255])
        self.assertGreater(sum(rgb[6:]), sum(rgb[3:6]))
        self.assertEqual(len(frames.PALETTE), 256)
        # A full-size sensor of noise still fits what kvm-web relays; a bigger one is averaged down.
        noise = frames.Frame(256, 192, [((i * 7919) % 97) / 2 for i in range(256 * 192)])
        image = frames.frame_png(noise, frames.scale_for(noise))
        self.assertLess(len(image), 240000)
        self.assertEqual(decode_png(image)[:2], (256, 192))
        big = frames.Frame(512, 384, [20.0] * (512 * 384))
        self.assertEqual(decode_png(frames.frame_png(big, frames.scale_for(big)))[:2], (256, 192))
        self.assertEqual(frames.scale_for(frames.Frame(1, 1, [30.0])), {"min_c": 30.0, "max_c": 31.0})
        self.assertEqual(frames.scale_for(noise, 20, 60), {"min_c": 20, "max_c": 60})

    def test_reading_finds_the_hottest_point_and_judges_each_region(self):
        values = [30.0] * 16
        values[3] = 95.0         # x=3, y=0
        values[12] = 20.0        # x=0, y=3
        frame = frames.Frame(4, 4, values)
        regions = [frames.parse_region("cpu1", "0.5,0,0.5,0.5,80,90"), frames.parse_region("PSU", "0,0.5,0.5,0.5,60"),
                   frames.parse_region("vrm", "0.5,0,0.5,0.5,96")]
        result = frames.reading(frame, regions)
        self.assertEqual((result["min_c"], result["max_c"]), (20.0, 95.0))
        self.assertEqual(result["mean_c"], round((30 * 14 + 95 + 20) / 16, 1))
        self.assertEqual(result["hottest"], {"x": 3, "y": 0, "fx": 0.875, "fy": 0.125, "c": 95.0})
        cpu, psu, vrm = result["regions"]
        self.assertEqual((cpu["name"], cpu["max_c"], cpu["min_c"], cpu["state"], cpu["pixels"]),
                         ("cpu1", 95.0, 30.0, "critical", [2, 0, 4, 2]))
        self.assertEqual((psu["name"], psu["max_c"], psu["min_c"], psu["state"]), ("psu", 30.0, 20.0, "ok"))
        self.assertEqual(vrm["state"], "ok")
        self.assertEqual(result["alerts"], [{"region": "cpu1", "severity": "critical", "max_c": 95.0,
                                             "threshold_c": 90.0}])
        warm = frames.reading(frames.Frame(4, 4, [85.0] * 16), regions[:1])
        self.assertEqual(warm["alerts"], [{"region": "cpu1", "severity": "warning", "max_c": 85.0, "threshold_c": 80.0}])

    def test_regions_are_checked(self):
        for name, text in (("bad name!", "0,0,0.5,0.5"), ("cpu", "0,0,0.5"), ("cpu", "0.8,0,0.5,0.5"),
                           ("cpu", "0,0,0.5,0.5,90,80"), ("cpu", "0,0,0.5,0.5,9000"), ("cpu", "a,0,0.5,0.5")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                frames.parse_region(name, text)
        region = frames.parse_region("Cpu_2", "0.1,0.2,0.3,0.4,,95")
        self.assertEqual((region.name, region.warn_c, region.crit_c), ("cpu_2", None, 95.0))
        # A one-pixel region in a tiny frame is never empty.
        self.assertEqual(frames.parse_region("dot", "0.99,0.99,0.01,0.01").pixels(4, 4), (3, 3, 4, 4))

    def test_grid_is_bounded(self):
        grid = frames.grid(frames.Frame(256, 192, [25.0] * (256 * 192)))
        self.assertLessEqual(grid["width"] * grid["height"], frames.MAX_GRID_PIXELS)
        self.assertEqual(len(grid["values"]), grid["width"] * grid["height"])
        self.assertEqual(set(grid["values"]), {25.0})

    def test_downsample_edge_blocks_average_only_their_own_rows(self):
        frame = frames.Frame(5, 2, [1.0, 2.0, 3.0, 4.0, 100.0,
                                    5.0, 6.0, 7.0, 8.0, 200.0])
        small = frames.downsample(frame, 5)
        self.assertEqual((small.width, small.height), (3, 1))
        self.assertEqual(small.values, [3.5, 5.5, 150.0])


def uvc_buffer(width, height, temperatures, picture=b"\x80\x10"):
    """A raw YUYV frame as a TC001-style camera sends it: a picture on top, then 1/64 K words."""
    words = [round((t + 273.15) * 64) for t in temperatures]
    return picture * (width * height) + struct.pack(f"<{len(words)}H", *words)


class FakeProcess:
    """ffmpeg on a real pipe: data, then end of stream, or with live=True silence until killed."""

    def __init__(self, data, live=False):
        read, self.pipe = os.pipe()
        self.stdout = os.fdopen(read, "rb")
        self.terminated = False
        self.send(data)
        if not live:
            self.hang_up()

    def send(self, data):
        os.write(self.pipe, data)

    def hang_up(self):
        if self.pipe is not None:
            os.close(self.pipe)
            self.pipe = None

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True
        self.hang_up()

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class SourceTest(unittest.TestCase):
    def test_fake_source_has_the_configured_hot_spot_and_a_moving_blob(self):
        source = sources.FakeSource(64, 48, hotspot=(0.7, 0.3, 0.06, 91))
        result = frames.reading(source.read(0))
        self.assertAlmostEqual(result["max_c"], 91, delta=0.6)
        self.assertAlmostEqual(result["hottest"]["fx"], 0.7, delta=0.03)
        self.assertAlmostEqual(result["hottest"]["fy"], 0.3, delta=0.03)
        plain = sources.FakeSource(64, 48)
        first, later = frames.reading(plain.read(0))["hottest"], frames.reading(plain.read(10))["hottest"]
        self.assertNotEqual((first["x"], first["y"]), (later["x"], later["y"]))
        self.assertEqual(plain.read(5).values, plain.read(5).values, "the same time gives the same frame")

    def test_uvc_frame_parsing_reads_the_bottom_half_in_sixty_fourths_of_a_kelvin(self):
        temperatures = [20.0, 25.5, 30.25, 45.0, 60.0, 72.5, 85.0, 99.9, -10.0, 0.0, 37.0, 150.0]
        frame = sources.parse_uvc_frame(uvc_buffer(4, 3, temperatures), 4, 3)
        self.assertEqual((frame.width, frame.height), (4, 3))
        for got, expected in zip(frame.values, temperatures):
            self.assertAlmostEqual(got, expected, delta=1 / 64)
        # Byte order spelled out: 00 4a is 0x4a00 = 18944, 18944 / 64 - 273.15 = 22.85.
        frame = sources.parse_uvc_frame(b"\x00\x00" + b"\x00\x4a", 1, 1)
        self.assertAlmostEqual(frame.values[0], 22.85, places=6)
        with self.assertRaisesRegex(sources.SourceError, "expected 48"):
            sources.parse_uvc_frame(uvc_buffer(4, 3, temperatures)[:-2], 4, 3)
        with self.assertRaisesRegex(sources.SourceError, "implausible"):
            sources.parse_uvc_frame(b"\x80\x10" * 12 + b"\xff\xff" * 12, 4, 3)

    def test_uvc_source_reads_frames_from_ffmpeg_and_reports_a_lost_camera(self):
        with tempfile.NamedTemporaryFile() as device:
            stream = uvc_buffer(4, 3, [30.0] * 12) + uvc_buffer(4, 3, [40.0] * 12)
            spawned = []

            def spawn(command, **_options):
                spawned.append(command)
                return FakeProcess(stream)

            source = sources.UvcSource(device.name, 4, 3, fps=2, ffmpeg="/usr/bin/ffmpeg", spawn=spawn)
            self.assertAlmostEqual(source.read(0).values[0], 30.0, delta=0.02)
            self.assertAlmostEqual(source.read(0).values[0], 40.0, delta=0.02)
            with self.assertRaisesRegex(sources.SourceError, "stream ended"):
                source.read(0)
            command = " ".join(spawned[0])
            self.assertTrue(command.startswith("/usr/bin/ffmpeg "))
            for part in ("-f v4l2 -input_format yuyv422 -video_size 4x6", f"-i {device.name}", "-r 2",
                         "-f rawvideo -pix_fmt yuyv422 -"):
                self.assertIn(part, command)
        with self.assertRaisesRegex(sources.SourceError, "plugged in"):
            sources.UvcSource("/dev/no-such-camera", spawn=spawn).read(0)

    def test_close_interrupts_a_stalled_uvc_read(self):
        source = sources.UvcSource()
        process = source.process = FakeProcess(b"", live=True)
        errors = []

        def read():
            try:
                source.read(0)
            except sources.SourceError as error:
                errors.append(str(error))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        time.sleep(0.1)
        source.close()
        reader.join(2)
        self.assertFalse(reader.is_alive(), "close must end a blocked read")
        self.assertTrue(process.terminated and process.stdout.closed)
        self.assertEqual(errors, ["the camera stream ended"])
        with self.assertRaisesRegex(sources.SourceError, "closed"):
            source.read(1)

    def silent_source(self, device, processes, **limits):
        def spawn(command, **_options):
            processes.append(FakeProcess(b"", live=True))
            self.addCleanup(processes[-1].hang_up)
            return processes[-1]

        return sources.UvcSource(device, 4, 3, fps=30, spawn=spawn, **limits)

    def test_a_silent_ffmpeg_is_stopped_and_started_again(self):
        frame = uvc_buffer(4, 3, [30.0] * 12)
        processes = []
        with tempfile.NamedTemporaryFile() as device:
            source = self.silent_source(device.name, processes, stall_s=0.2, start_s=1.0)
            for count in (1, 2):
                with self.assertRaisesRegex(sources.SourceError, "sent nothing for 1 s"):
                    source.read(0)
                self.assertEqual(len(processes), count)
                self.assertTrue(processes[-1].terminated and processes[-1].stdout.closed)
            # One that stops after a frame is noticed after the shorter stall time.
            source._start()
            processes[-1].send(frame)
            self.assertAlmostEqual(source.read(0).values[0], 30.0, delta=0.02)
            with self.assertRaisesRegex(sources.SourceError, "sent nothing for 0.2 s"):
                source.read(0)

    def test_a_slow_start_is_not_a_stall(self):
        processes = []
        with tempfile.NamedTemporaryFile() as device:
            source = self.silent_source(device.name, processes, stall_s=0.1, start_s=5.0)
            source._start()
            timer = threading.Timer(0.5, processes[0].send, [uvc_buffer(4, 3, [30.0] * 12)])
            timer.start()
            self.addCleanup(timer.join)
            self.assertAlmostEqual(source.read(0).values[0], 30.0, delta=0.02)
            self.assertFalse(processes[0].terminated)

    def test_no_second_ffmpeg_while_a_killed_one_has_not_exited(self):
        processes = []
        with tempfile.NamedTemporaryFile() as device:
            source = self.silent_source(device.name, processes, stall_s=0.1, start_s=0.1)
            source._start()
            stuck = processes[0]

            def wait(timeout=None):
                raise subprocess.TimeoutExpired("ffmpeg", timeout)

            stuck.wait = wait
            with self.assertRaisesRegex(sources.SourceError, "sent nothing"):
                source.read(0)
            with self.assertRaisesRegex(sources.SourceError, "has not exited"):
                source.read(0)
            self.assertEqual(len(processes), 1)
            stuck.poll = lambda: -9
            with self.assertRaisesRegex(sources.SourceError, "sent nothing"):
                source.read(0)
            self.assertEqual(len(processes), 2)

    def test_make_source_follows_the_config(self):
        config = sidecar.parse_config("ENABLED=1\nSOURCE=uvc\nUVC_DEVICE=/dev/video2\nUVC_WIDTH=160\nUVC_HEIGHT=120\n")
        source = sources.make_source(config)
        self.assertIsInstance(source, sources.UvcSource)
        self.assertEqual((source.device, source.width, source.height), ("/dev/video2", 160, 120))
        self.assertIsInstance(sources.make_source(sidecar.parse_config("SOURCE=fake")), sources.FakeSource)


class ConfigTest(unittest.TestCase):
    def test_off_by_default(self):
        config = sidecar.read_config("/nonexistent/thermal-camera.conf")
        self.assertFalse(config["enabled"])
        camera = sidecar.ThermalCamera(config)
        self.assertIsNone(camera.source)
        camera.capture_once()
        self.assertEqual(camera.status()["configured"], False)
        example = sidecar.parse_config((PROJECT / "config" / "thermal-camera.conf.example").read_text())
        self.assertFalse(example["enabled"], "the example must leave the camera off")
        self.assertEqual(example["source"], "fake")

    def test_mistakes_are_reported_with_their_line(self):
        for text, message in (("SPEED=3", "unknown key"), ("FPS=50", "FPS must be"), ("SOURCE=mlx", "SOURCE must be"),
                              ("ENABLED=yes", "ENABLED"), ("REGION_a=0,0,1,1\nREGION_A=0,0,1,1", "twice"),
                              ("UVC_DEVICE=video0", "/dev"), ("SCALE_MIN_C=50\nSCALE_MAX_C=40", "above")):
            with self.subTest(text=text), self.assertRaisesRegex(sidecar.ConfigError, message):
                sidecar.parse_config(text)


class SidecarFixture:
    """The sidecar with the fake camera on a free loopback port, one frame already taken."""

    def __init__(self, test):
        temp = tempfile.TemporaryDirectory(prefix="thermal-camera-")
        test.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "snapshots"
        self.conf = self.root / "thermal-camera.conf"
        self.conf.write_text(CONFIG.format(folder=self.folder))
        self.camera = sidecar.ThermalCamera(sidecar.read_config(self.conf))
        self.camera.capture_once()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(self.camera))
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.running = True
        test.addCleanup(thread.join, 2)
        test.addCleanup(self.stop)

    def stop(self):
        if self.running:
            self.running = False
            self.server.shutdown()
            self.server.server_close()

    def env(self):
        return {"KVM_THERMAL_CAMERA_PORT": str(self.port), "KVM_THERMAL_CAMERA_CONF": str(self.conf)}


def json_of(reply):
    return json.loads(reply[2])


def opener_replying(*replies):
    """An urllib opener returning (status, body) pairs in order."""

    class Response:
        def __init__(self, status, body):
            self.status = status
            self.body = body
            self.headers = {"Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit=None):
            return self.body

    class Opener:
        def __init__(self):
            self.remaining = list(replies)

        def open(self, _request, timeout=None):
            status, body = self.remaining.pop(0)
            return Response(status, body)

    return Opener()


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.camera = SidecarFixture(self)
        self.server = ServerFixture(extra_env=self.camera.env()).start()
        self.addCleanup(self.server.stop)

    def test_routes_relay_the_reading_image_and_status_through_kvm_web(self):
        request = self.server.request
        self.assertTrue(json_of(request("/api/capabilities"))["thermal_camera"])
        status = json_of(request("/api/thermal-camera/status"))
        self.assertEqual((status["configured"], status["source"], status["server"], status["verified"]),
                         (True, "fake", "x9-lab", None))
        self.assertEqual([region["name"] for region in status["regions"]], ["cpu1", "psu"])
        code, headers, body = request("/api/thermal-camera/reading")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        reading = json.loads(body)
        self.assertFalse(reading["stale"])
        self.assertAlmostEqual(reading["max_c"], 91, delta=0.6)
        self.assertNotIn("grid", reading)
        cpu, psu = reading["regions"]
        self.assertEqual((cpu["name"], cpu["state"], psu["state"]), ("cpu1", "critical", "ok"))
        self.assertEqual([(a["region"], a["severity"], a["threshold_c"]) for a in reading["alerts"]],
                         [("cpu1", "critical", 90.0)])
        grid = json_of(request("/api/thermal-camera/reading?grid=1"))["grid"]
        self.assertEqual((grid["width"], grid["height"], len(grid["values"])), (64, 48, 64 * 48))
        code, headers, body = request("/api/thermal-camera/frame.png")
        self.assertEqual((code, headers["Content-Type"]), (200, "image/png"))
        self.assertEqual(decode_png(body)[:2], (64, 48))
        self.assertEqual(request("/api/thermal-camera/frame.png?t=1797612300123")[2], body)
        for query in ("t=", "t=1&x=2", "t=12345678901234567", "t=bad", "grid=1"):
            self.assertEqual(request("/api/thermal-camera/frame.png?" + query)[0], 400)
        for path, method, expected in (("/api/thermal-camera/reading?grid=2", "GET", 400),
                                       ("/api/thermal-camera/status?x=1", "GET", 400),
                                       ("/api/thermal-camera/reading", "POST", 405),
                                       ("/api/thermal-camera/snapshot", "GET", 405),
                                       ("/api/thermal-camera/stream", "GET", 404),
                                       ("/api/thermal-camera/snapshots/../../etc/passwd", "GET", 404),
                                       ("/api/thermal-camera/snapshots/20261215T120000Z-zzzz.png", "GET", 404)):
            with self.subTest(path=path, method=method):
                self.assertEqual(request(path, method, {} if method == "POST" else None)[0], expected)

    def test_snapshot_uses_one_capture_even_if_the_camera_advances(self):
        camera = self.camera.camera
        initial = camera.current()
        original_png = camera.image()
        sample = camera._sample

        def advance():
            pair = sample()
            camera.source.hotspot = (0.2, 0.7, 0.06, 125)
            camera.capture_once()
            return pair

        with mock.patch.object(camera, "_sample", side_effect=advance):
            code, saved = camera.snapshot()
        self.assertEqual(code, 200)
        self.assertNotEqual(initial["max_c"], camera.current()["max_c"])
        self.assertEqual(saved["max_c"], initial["max_c"])
        self.assertEqual((self.camera.folder / (saved["id"] + ".png")).read_bytes(), original_png)

    def test_a_snapshot_is_saved_listed_served_and_audited(self):
        request = self.server.request
        code, _, body = request("/api/thermal-camera/snapshot", "POST", {})
        self.assertEqual(code, 200, body)
        saved = json.loads(body)
        snapshot_id = saved["id"]
        self.assertRegex(snapshot_id, r"^\d{8}T\d{6}Z-[0-9a-f]{4}$")
        self.assertEqual(saved["alerts"][0]["region"], "cpu1")
        self.assertTrue((self.camera.folder / (snapshot_id + ".png")).is_file())
        record = json.loads((self.camera.folder / (snapshot_id + ".json")).read_text())
        self.assertEqual(record["reading"]["regions"][0]["name"], "cpu1")
        listed = json_of(request("/api/thermal-camera/snapshots"))["snapshots"]
        self.assertEqual([(item["id"], item["alerts"]) for item in listed], [(snapshot_id, ["cpu1"])])
        code, headers, body = request(f"/api/thermal-camera/snapshots/{snapshot_id}.png")
        self.assertEqual((code, headers["Content-Type"]), (200, "image/png"))
        self.assertEqual(decode_png(body)[:2], (64, 48))
        self.assertEqual(json_of(request(f"/api/thermal-camera/snapshots/{snapshot_id}.json"))["id"], snapshot_id)
        # A second press straight away is refused, and that is recorded too.
        self.assertEqual(request("/api/thermal-camera/snapshot", "POST", {})[0], 429)
        events = json_of(request("/api/audit?action=thermal_camera_snapshot"))
        recorded = sorted((event["target"], event["via"], event["result"]) for event in events)
        self.assertEqual(recorded, sorted([(snapshot_id, "thermal-camera", "ok"),
                                           ("thermal-camera", "thermal-camera", "busy")]))
        ok = next(event for event in events if event["result"] == "ok")
        self.assertEqual(ok["meta"]["alerts"], ["cpu1"])
        self.assertAlmostEqual(ok["meta"]["max_c"], saved["max_c"])
        self.assertEqual(ok["user"], "lab")

    def test_a_stopped_sidecar_is_a_503_and_a_failed_snapshot_is_audited(self):
        self.camera.stop()
        code, _, body = self.server.request("/api/thermal-camera/reading")
        self.assertEqual((code, json.loads(body)["error"]), (503, "thermal_camera_unavailable"))
        self.assertEqual(self.server.request("/api/thermal-camera/frame.png")[0], 503)
        self.assertEqual(self.server.request("/api/thermal-camera/snapshot", "POST", {})[0], 503)
        events = json_of(self.server.request("/api/audit?action=thermal_camera_snapshot"))
        self.assertEqual([event["result"] for event in events], ["error"])

    def test_a_stale_camera_refuses_snapshots(self):
        self.camera.camera.updated_at -= 3600
        self.assertTrue(json_of(self.server.request("/api/thermal-camera/reading"))["stale"])
        code, _, body = self.server.request("/api/thermal-camera/snapshot", "POST", {})
        self.assertEqual((code, json.loads(body)["error"]), (503, "no_fresh_frame"))


class OffByDefaultTest(unittest.TestCase):
    def test_without_a_config_the_capability_is_false_and_the_routes_say_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"KVM_THERMAL_CAMERA_CONF": str(Path(directory) / "missing.conf"), "KVM_THERMAL_CAMERA_PORT": "9"}
            with ServerFixture(extra_env=env) as server:
                self.assertFalse(json_of(server.request("/api/capabilities"))["thermal_camera"])
                code, _, body = server.request("/api/thermal-camera/status")
                self.assertEqual((code, json.loads(body)["error"]), (503, "thermal_camera_unavailable"))
                Path(env["KVM_THERMAL_CAMERA_CONF"]).write_text("# off\nENABLED=1\nENABLED = 0\n")
                self.assertFalse(json_of(server.request("/api/capabilities"))["thermal_camera"])
                Path(env["KVM_THERMAL_CAMERA_CONF"]).write_text("ENABLED = 1\n")
                self.assertTrue(json_of(server.request("/api/capabilities"))["thermal_camera"])

    def test_a_sidecar_left_off_answers_its_status_and_nothing_else(self):
        camera = sidecar.ThermalCamera(sidecar.read_config("/nonexistent"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(camera))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with ServerFixture(extra_env={"KVM_THERMAL_CAMERA_PORT": str(server.server_port)}) as kvm:
            self.assertFalse(json_of(kvm.request("/api/thermal-camera/status"))["configured"])
            code, _, body = kvm.request("/api/thermal-camera/reading")
            self.assertEqual((code, json.loads(body)["error"]), (503, "thermal_camera_off"))
            self.assertEqual(kvm.request("/api/thermal-camera/snapshot", "POST", {})[0], 503)


class RolesTest(unittest.TestCase):
    def test_viewers_watch_operators_save_and_the_monitor_reads_only_the_reading(self):
        camera = SidecarFixture(self)
        salt = b"thermal-role-salt"
        encoded = f"sha256${salt.hex()}${hashlib.sha256(salt + b'role-test-password').hexdigest()}"
        conf = camera.root / "auth.conf"
        conf.write_text(f"admin:{encoded}:admin\noperator:{encoded}:operator\nviewer:{encoded}:viewer\n")
        conf.chmod(0o600)
        env = {**camera.env(), "KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(conf), "KVM_COOKIE_SECURE": "0"}
        with ServerFixture(extra_env=env) as server:
            def login(user):
                status, headers, _ = server.request("/api/auth/login", "POST",
                                                    {"username": user, "password": "role-test-password"})
                self.assertEqual(status, 200)
                return {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}

            self.assertEqual(server.request("/api/thermal-camera/reading")[0], 401)
            self.assertEqual(server.request("/api/thermal-camera/snapshot", "POST", {})[0], 401)
            viewer, operator = login("viewer"), login("operator")
            self.assertEqual(server.request("/api/thermal-camera/reading", headers=viewer)[0], 200)
            self.assertEqual(server.request("/api/thermal-camera/frame.png", headers=viewer)[0], 200)
            self.assertEqual(server.request("/api/thermal-camera/snapshot", "POST", {}, viewer)[0], 403)
            code, _, body = server.request("/api/thermal-camera/snapshot", "POST", {}, operator)
            self.assertEqual(code, 200, body)
            events = json_of(server.request("/api/audit?action=thermal_camera_snapshot", headers=operator))
            self.assertEqual([(event["user"], event["result"]) for event in events], [("operator", "ok")])
            token = {"X-KVM-Monitor-Token": (server.root / "run" / "monitor.token").read_text().strip()}
            self.assertEqual(server.request("/api/thermal-camera/reading", headers=token)[0], 200)
            self.assertEqual(server.request("/api/thermal-camera/frame.png", headers=token)[0], 401)
            self.assertEqual(server.request("/api/thermal-camera/snapshot", "POST", {}, token)[0], 401)


class MonitorTest(unittest.TestCase):
    def test_regions_over_threshold_become_alerts_and_a_silent_camera_warns(self):
        self.assertEqual(monitor.evaluate_thermal_camera({}), [])
        stale = monitor.evaluate_thermal_camera({"thermalCamera": None})
        self.assertEqual([(a["id"], a["severity"]) for a in stale], [("thermal_camera:stale", "warn")])
        stale = monitor.evaluate_thermal_camera({"thermalCamera": {"stale": True, "error": "the camera stream ended"}})
        self.assertEqual(stale[0]["detail"], "the camera stream ended")
        reading = {"stale": False, "alerts": [
            {"region": "cpu1", "severity": "critical", "max_c": 91.2, "threshold_c": 90},
            {"region": "psu", "severity": "warning", "max_c": 61, "threshold_c": 60},
            {"region": "cpu1", "severity": "critical", "max_c": 91.2},
            {"region": "Bad Name", "severity": "critical"}, {"region": "vrm", "severity": "ok"}, "junk"]}
        alerts = monitor.evaluate_thermal_camera({"thermalCamera": reading})
        self.assertEqual([(a["id"], a["severity"]) for a in alerts],
                         [("thermal_camera:cpu1", "fault"), ("thermal_camera:psu", "warn")])
        self.assertEqual(alerts[0]["title"], "Thermal camera: cpu1 is critical")
        self.assertEqual(alerts[0]["detail"], "The hottest point in cpu1 reads 91.2 °C (threshold 90 °C).")
        self.assertEqual(alerts[1]["title"], "Thermal camera: psu is hot")

    def test_the_monitor_reads_the_camera_through_kvm_web_and_raises_the_alert(self):
        camera = SidecarFixture(self)
        with ServerFixture(extra_env=camera.env()) as server:
            client = monitor.HubClient(server.base, server.root / "run" / "monitor.token")
            state = client.collect()
            self.assertTrue(state["capabilities"]["thermal_camera"])
            alerts = monitor.evaluate_thermal_camera(state)
            self.assertEqual([(a["id"], a["severity"]) for a in alerts], [("thermal_camera:cpu1", "fault")])
            notifier = monitor.Notifier(monitor.read_config("/nonexistent"))
            config = {**monitor.read_config("/nonexistent"), "fleet_path": "", "routine_path": "", "tracking_path": "",
                      "state_path": str(server.root / "run" / "alerts.json"), "history_path": "", "raise_after": 1}
            watcher = monitor.Monitor(config, client, notifier)
            events = watcher.poll_once()
            self.assertIn(("raised", "thermal_camera:cpu1"), [(e["event"], e["id"]) for e in events])
            shown = json_of(server.request("/api/alerts"))
            self.assertIn("thermal_camera:cpu1", json.dumps(shown))

    def test_a_hub_without_the_camera_is_not_asked(self):
        with ServerFixture(extra_env={"KVM_THERMAL_CAMERA_CONF": "/nonexistent"}) as server:
            state = monitor.HubClient(server.base, server.root / "run" / "monitor.token").collect()
            self.assertNotIn("thermalCamera", state)
            self.assertEqual(monitor.evaluate_thermal_camera(state), [])


class AgentToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.audit = Path(temp.name) / "audit.jsonl"
        self.hub = mcp_server.Hub({"hub": {"audit_log": str(self.audit)}, "targets": {}})
        self.hub.console_audit = None

    def test_read_thermal_camera_is_a_read_tool_that_needs_no_server(self):
        spec = mcp_server.TOOLS_BY_NAME["read_thermal_camera"]
        self.assertEqual((spec["level"], spec["per_target"]), ("read", False))
        self.assertTrue(spec["annotations"]["readOnlyHint"])
        self.assertEqual(spec["inputSchema"]["required"], [])

    def test_it_returns_stats_and_regions_and_the_image_only_on_request(self):
        camera = SidecarFixture(self)
        with mock.patch.dict(os.environ, {"KVM_THERMAL_CAMERA_URL": f"http://127.0.0.1:{camera.port}"}):
            result, extra = self.hub.call("read_thermal_camera", {}, caller={"name": "agent", "access": "read"})
            self.assertTrue(result["configured"])
            self.assertTrue(result["verified_backend"])
            self.assertAlmostEqual(result["max_c"], 91, delta=0.6)
            self.assertEqual([r["name"] for r in result["regions"]], ["cpu1", "psu"])
            self.assertNotIn("pixels", result["regions"][0])
            self.assertEqual(result["alerts"][0]["region"], "cpu1")
            self.assertNotIn("grid", result)
            self.assertEqual(extra, [])
            result, extra = self.hub.call("read_thermal_camera", {"grid": True, "image": True})
            self.assertEqual(result["grid"]["width"], 64)
            self.assertEqual(extra[0]["mimeType"], "image/png")
            self.assertEqual(decode_png(base64.b64decode(extra[0]["data"]))[:2], (64, 48))
        self.assertFalse(self.audit.exists(), "read tools are not written to the audit log")

    def test_malformed_status_json_is_a_clean_error_not_an_exception(self):
        deeply_nested = b"[" * 5000 + b"]" * 5000
        for body in (b"not json", b"{not-json", b"[]", b'"text"', deeply_nested):
            with self.subTest(body=body):
                result, extra = mcp_thermal.read(opener=opener_replying((200, body)))
                self.assertEqual(extra, [])
                self.assertFalse(result["configured"])
                self.assertEqual(result["error"], "malformed_response")
                self.assertIn("/status", result["detail"])

    def test_a_status_http_error_is_not_reported_as_an_absent_camera(self):
        result, _ = mcp_thermal.read(opener=opener_replying((500, b"broken")))
        self.assertFalse(result["configured"])
        self.assertEqual(result["error"], "http_error")
        self.assertIn("HTTP 500", result["detail"])
        self.assertNotIn("no thermal camera is set up", result.get("note", ""))

    def test_malformed_reading_json_is_a_clean_error_not_an_exception(self):
        status = (200, b'{"configured": true, "source": "fake"}')
        for body in (b"not json", b"{not-json", b"[]", b'"text"'):
            with self.subTest(body=body):
                result, extra = mcp_thermal.read(opener=opener_replying(status, (200, body)))
                self.assertEqual(extra, [])
                self.assertTrue(result["configured"])
                self.assertEqual((result["source"], result["error"]), ("fake", "malformed_response"))
                self.assertIn("/reading", result["detail"])

    def test_a_malformed_error_body_does_not_hide_the_reading_http_status(self):
        status = (200, b'{"configured": true, "source": "fake"}')
        for body in (b"{not-json", b"[]"):
            with self.subTest(body=body):
                result, _ = mcp_thermal.read(opener=opener_replying(status, (503, body)))
                self.assertEqual(result["error"], "HTTP 503")

    def test_without_a_camera_it_says_so(self):
        with mock.patch.dict(os.environ, {"KVM_THERMAL_CAMERA_URL": "http://127.0.0.1:9"}):
            result, _ = self.hub.call("read_thermal_camera", {})
        self.assertFalse(result["configured"])
        self.assertIn("not running", result["note"])
        self.assertEqual(mcp_thermal.DEFAULT_URL, f"http://127.0.0.1:{sidecar.DEFAULT_PORT}")


if __name__ == "__main__":
    unittest.main()
