"""Screen reading (S6): local blank checks, the model's reply, cache, rate limit, providers, the tool.

Frames are PNGs made here; models are a fake provider, a fake OpenAI-compatible
endpoint on loopback and a fake Anthropic client. No hardware, network or key.
"""

import base64
import http.server
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import agent as hosted  # noqa: E402
import screen_read  # noqa: E402
import server as mcp  # noqa: E402
import targets  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import test_hub_gateway as gateway  # noqa: E402
from test_bmc_mcp import Workspace  # noqa: E402


# --- frames --------------------------------------------------------------------------------------

def _filter(kind, line, previous, bpp):
    out = bytearray(len(line))
    for i, value in enumerate(line):
        left = line[i - bpp] if i >= bpp else 0
        up = previous[i]
        corner = previous[i - bpp] if i >= bpp else 0
        predictor = {0: 0, 1: left, 2: up, 3: (left + up) >> 1, 4: screen_read._paeth(left, up, corner)}[kind]
        out[i] = (value - predictor) & 0xFF
    return bytes(out)


def make_png(width, height, pixel, filters=(0,), colour=2):
    """An RGB (colour 2) or grey (colour 0) PNG; pixel(x, y) -> (r, g, b). Rows cycle through `filters`."""
    bpp = 3 if colour == 2 else 1
    raw, previous = bytearray(), bytes(width * bpp)
    for y in range(height):
        line = bytearray()
        for x in range(width):
            r, g, b = pixel(x, y)
            line += bytes((r, g, b)) if colour == 2 else bytes((r,))
        kind = filters[y % len(filters)]
        raw += bytes((kind,)) + _filter(kind, line, previous, bpp)
        previous = bytes(line)

    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0)
    return (screen_read.PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw)))
            + chunk(b"IEND", b""))


def black(width=320, height=240):
    return make_png(width, height, lambda x, y: (0, 0, 0))


def text_rows(background, ink, rows, width=320, height=240):
    """A text-like screen: `rows` (y ranges) carry glyph-like strokes on a background."""
    def pixel(x, y):
        if any(start <= y < end for start, end in rows) and (x // 2) % 3 == 0 and 8 <= x < width - 8:
            return ink
        return background
    return make_png(width, height, pixel)


def bios_frame():
    # Blue setup screen, white text on many rows.
    return text_rows((0, 0, 170), (255, 255, 255), [(y, y + 8) for y in range(10, 230, 16)])


def panic_frame():
    return text_rows((0, 0, 0), (200, 200, 200), [(y, y + 8) for y in range(4, 236, 12)])


BIOS_REPLY = json.dumps({
    "state": "bios_setup", "confidence": 0.9, "summary": "Aptio Setup Utility on the Boot tab.",
    "text_lines": ["Aptio Setup Utility - Copyright (C) 2012 American Megatrends, Inc.", "Main  Advanced  Boot"],
    "fields": {"selected_item": "Boot Option #1", "hostname": ""}, "extra": "dropped"})
PANIC_REPLY = "```json\n" + json.dumps({
    "state": "kernel_panic", "confidence": 0.85, "summary": "Linux kernel panic while mounting root.",
    "text_lines": ["Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0)"],
    "fields": {"panic_reason": "VFS: Unable to mount root fs on unknown-block(0,0)", "error_codes": ["0x0"]}}) + "\n```"


# --- fakes -----------------------------------------------------------------------------------------

class FakeVision:
    """A provider that answers read_image from a script."""

    def __init__(self, owner, values):
        self.owner = owner
        self.name = values["PROVIDER"]
        self.model = values["MODEL"] or hosted.DEFAULT_MODELS.get(self.name) or "fake-vision"

    def read_image(self, system, prompt, image, mime, max_tokens):
        self.owner.requests.append({"system": system, "prompt": prompt, "image": image, "mime": mime,
                                    "max_tokens": max_tokens, "model": self.model, "provider": self.name})
        reply = self.owner.replies.pop(0) if self.owner.replies else BIOS_REPLY
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeDriver:
    family = "supermicro-x9"

    def __init__(self, frame=None, error=None):
        self.frame = frame
        self.error = error
        self.shots = 0
        self.keys = []

    def capabilities(self):
        return {"screenshot": True}

    def screenshot(self):
        self.shots += 1
        if self.error:
            raise self.error
        self.screenshot_source = {"source": "bmc preview"}
        return self.frame, "image/png"


class ReaderCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.now = 1_800_000_000.0
        self.requests, self.replies, self.factory_values = [], [], []
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.config.update({"PROVIDER": "anthropic", "SCREEN_MIN_INTERVAL_S": "0"})

        def factory(values):
            self.factory_values.append(values)
            return FakeVision(self, values)

        self.agents = types.SimpleNamespace(config=self.config, provider_factory=factory)
        self.hub = types.SimpleNamespace(targets={"x9": {"capture": False, "host": "192.0.2.9"},
                                                  "cap": {"capture": True, "host": "192.0.2.10"},
                                                  "both": {"capture": True, "host": "192.0.2.11"}})
        self.reader = screen_read.ScreenReader(self.hub, self.agents, self.dir / "agent", clock=lambda: self.now,
                                               snapshot_path=self.dir / "last_frame.jpg")

    def read(self, frame, server="x9", **kwargs):
        return self.reader.read(server, driver=FakeDriver(frame), **kwargs)


# --- local checks -------------------------------------------------------------------------------------

class ConsentAndSourceTest(ReaderCase):
    """VID06: consent, source selection and host binding — none may reuse another target's reading."""

    def test_unlinked_capture_is_refused_before_any_provider_call(self):
        with self.assertRaises(screen_read.ScreenError) as raised:
            self.reader.read("x9", source="capture", driver=FakeDriver(bios_frame()))
        self.assertEqual(raised.exception.kind, "unsupported")
        self.assertEqual(self.requests, [])                     # zero provider calls

    def test_an_unmapped_server_has_no_screen_at_all(self):
        with self.assertRaises(Exception):
            self.reader.read("ghost", driver=FakeDriver(bios_frame()))
        self.assertEqual(self.requests, [])

    def test_revoked_consent_blocks_even_a_cached_answer(self):
        first = self.read(bios_frame())
        self.assertEqual(first["method"], "model")
        self.config.update({"PROVIDER": "off"})                 # consent to send screens out is revoked
        reading = self.read(bios_frame())
        self.assertEqual((reading["method"], reading["cached"]), ("none", False))
        self.assertIn("No model is set up", reading["summary"])
        self.assertEqual(len(self.requests), 1)                 # nothing new asked, nothing reused

    def test_blank_and_uniform_frames_make_zero_provider_calls(self):
        reading = self.read(black())
        self.assertEqual(reading["method"], "local")
        self.assertEqual(reading["state"], "blank_or_asleep")
        self.assertEqual(self.requests, [])

    def test_a_stale_capture_generation_is_not_a_frame(self):
        frame = self.dir / "last_frame.jpg"
        frame.write_bytes(bios_frame())
        stale = time.time() - screen_read.SNAPSHOT_MAX_AGE_S - 5
        os.utime(frame, (stale, stale))
        with self.assertRaises(screen_read.ScreenError) as raised:
            self.reader.read("cap", source="capture", driver=FakeDriver(None))
        self.assertEqual(raised.exception.kind, "unavailable")
        self.assertEqual(self.requests, [])

    def test_a_changed_target_reuses_neither_cache_nor_stale_reading(self):
        first = self.read(bios_frame())
        self.assertEqual(first["host"], "192.0.2.9")
        # The name is re-pointed at another BMC: the byte-identical frame no longer hits the cache.
        self.hub.targets["x9"] = {"capture": False, "host": "192.0.2.99"}
        second = self.read(bios_frame())
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(second["cached"])
        self.assertEqual(second["host"], "192.0.2.99")
        # And rate-limited on a third host, the fallback may only be that host's own previous
        # reading — never the earlier machines'.
        self.config.update({"SCREEN_MIN_INTERVAL_S": "30"})
        self.hub.targets["x9"] = {"capture": False, "host": "192.0.2.100"}
        limited = self.read(panic_frame())
        self.assertEqual(limited["state"], "unknown")
        self.assertNotEqual(limited.get("stale"), True)
        self.assertEqual(len(self.requests), 2)

    def test_a_repeated_identical_frame_on_the_same_host_hits_the_cache(self):
        self.read(bios_frame())
        self.now += 5
        repeat = self.read(bios_frame())
        self.assertEqual((repeat["cached"], repeat["method"]), (True, "model"))
        self.assertEqual(len(self.requests), 1)

    def test_the_audit_records_the_outcome_never_the_image(self):
        # The tool-level audit path is covered in ToolTest; the reading itself must carry no image
        # bytes either — only the frame metadata (digest, size, mime) that the Servers page needs.
        reading = self.read(bios_frame())
        self.assertNotIn("image", json.dumps({k: v for k, v in reading.items() if k != "frame"}))
        self.assertLess(len(json.dumps(reading.get("text_lines", []))), 4000)
        encoded = base64.b64encode(bios_frame()).decode()[:64]
        self.assertNotIn(encoded, json.dumps(reading))

class LocalCheckTest(unittest.TestCase):
    def test_png_decoder_undoes_every_filter(self):
        def pixel(x, y):
            return ((x * 7 + y) % 256, (x * y) % 256, (255 - x) % 256)
        plain = make_png(40, 12, pixel)
        filtered = make_png(40, 12, pixel, filters=(0, 1, 2, 3, 4))
        rows = [bytes(row) for row in screen_read.png_rows(plain)[1]]
        self.assertEqual([bytes(row) for row in screen_read.png_rows(filtered)[1]], rows)
        self.assertEqual(rows[3][:3], bytes(pixel(0, 3)))
        grey = make_png(16, 4, lambda x, y: (x * 10, 0, 0), filters=(4,), colour=0)
        self.assertEqual(bytes(list(screen_read.png_rows(grey)[1])[2]), bytes(x * 10 for x in range(16)))

    def test_uniform_and_text_frames(self):
        stats = screen_read.frame_stats(black())
        self.assertTrue(stats["uniform"])
        self.assertEqual((stats["width"], stats["height"], stats["luminance"]), (320, 240, 0))
        noisy = make_png(200, 100, lambda x, y: ((x * 31 + y * 17) % 9, (x + y) % 7, 3), filters=(1, 4))
        self.assertTrue(screen_read.frame_stats(noisy)["uniform"])          # capture noise is still blank
        blue = make_png(64, 48, lambda x, y: (0, 0, 170))
        self.assertEqual(screen_read.frame_stats(blue)["luminance"], 19)
        cursor = text_rows((0, 0, 0), (200, 200, 200), [(100, 102)])
        self.assertTrue(screen_read.frame_stats(cursor)["uniform"])         # a blinking cursor alone
        login = text_rows((0, 0, 0), (200, 200, 200), [(4, 20)])
        self.assertFalse(screen_read.frame_stats(login)["uniform"])         # one line of text is not blank
        self.assertFalse(screen_read.frame_stats(bios_frame())["uniform"])
        self.assertFalse(screen_read.frame_stats(panic_frame())["uniform"])
        halves = make_png(64, 48, lambda x, y: (0, 0, 0) if y < 24 else (200, 200, 200))
        self.assertFalse(screen_read.frame_stats(halves)["uniform"])        # flat rows, two colours

    def test_frames_it_cannot_decode_go_to_the_model(self):
        jpeg = b"\xff\xd8\xff\xc0\x00\x11\x08\x03\x00\x04\x00\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01\xff\xd9"
        stats = screen_read.frame_stats(jpeg)
        self.assertEqual((stats.get("width"), stats.get("height")), (1024, 768))
        self.assertIsNone(stats["uniform"])
        broken = black()[:60]
        self.assertIsNone(screen_read.frame_stats(broken)["uniform"])
        header = struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)      # a 400-megapixel header: refused
        with self.assertRaisesRegex(ValueError, "unreasonable"):
            screen_read.png_rows(screen_read.PNG_SIGNATURE + struct.pack(">I", 13) + b"IHDR" + header + b"\0" * 4)


# --- the model's reply ------------------------------------------------------------------------------------

class ReplyTest(unittest.TestCase):
    def test_valid_replies_are_bounded_and_cleaned(self):
        reading, why = screen_read.parse_reply(BIOS_REPLY)
        self.assertIsNone(why)
        self.assertEqual(reading["state"], "bios_setup")
        self.assertEqual(reading["fields"], {"selected_item": "Boot Option #1"})   # empty field left out
        self.assertNotIn("extra", reading)
        reading, _ = screen_read.parse_reply("Here it is: " + PANIC_REPLY)
        self.assertEqual(reading["fields"]["error_codes"], ["0x0"])
        big = {"state": "KERNEL_BOOT", "summary": "s" * 900, "confidence": 3,
               "text_lines": ["\x1b[31m" + "x" * 200] * 50, "fields": {"error_codes": ["E"] * 30}}
        reading, why = screen_read.parse_reply(json.dumps(big))
        self.assertIsNone(why)
        self.assertEqual((reading["state"], reading["confidence"], reading["truncated"]), ("kernel_boot", 1.0, True))
        self.assertEqual(len(reading["text_lines"]), screen_read.MAX_LINES)
        self.assertEqual(len(reading["text_lines"][0]), screen_read.MAX_LINE_CHARS)
        self.assertNotIn("\x1b", reading["text_lines"][0])
        self.assertEqual(len(reading["summary"]), screen_read.MAX_SUMMARY_CHARS)
        self.assertEqual(len(reading["fields"]["error_codes"]), screen_read.MAX_CODES)

    def test_unrepresentable_confidence_is_rejected_before_clamping(self):
        for number in (str(10 ** 320), str(-(10 ** 320)), "1e999", "-1e999", "NaN"):
            with self.subTest(number=number):
                reading, why = screen_read.parse_reply(
                    '{"state":"desktop","summary":"shell","confidence":' + number + '}')
                self.assertIsNone(reading)
                self.assertIn("confidence", why)

    def test_anything_else_is_refused_with_a_reason(self):
        for reply in ("", '{"deep":' + "[" * 3000 + "]" * 3000 + "}", "I think it's a BIOS screen.", "{not json}", "[1, 2]",
                      json.dumps({"state": "toaster", "summary": "x"}),
                      json.dumps({"state": "desktop"}),
                      json.dumps({"state": "desktop", "summary": "x", "confidence": True}),
                      json.dumps({"state": "desktop", "summary": "x", "text_lines": "one line"}),
                      json.dumps({"state": "desktop", "summary": "x", "fields": {"hostname": 7}}),
                      json.dumps({"state": "desktop", "summary": "x" * 10, "pad": "y" * 20000}), None):
            reading, why = screen_read.parse_reply(reply)
            self.assertIsNone(reading, reply)
            self.assertTrue(why)


# --- the reader --------------------------------------------------------------------------------------------

class ReaderTest(ReaderCase):
    def test_blank_frames_never_reach_the_model(self):
        reading = self.read(black())
        self.assertEqual((reading["state"], reading["method"], reading["confidence"]), ("blank_or_asleep", "local", 0.95))
        self.assertIn("asleep", reading["summary"])
        self.assertEqual(self.factory_values, [])
        self.assertEqual(self.reader.stats["local"], 1)
        self.assertEqual(reading["frame"]["bytes"], len(black()))
        self.assertEqual(self.reader.frame("x9"), (black(), "image/png"))
        self.assertEqual(self.reader.last("x9")["state"], "blank_or_asleep")
        # Kept across a restart, for the Servers page.
        again = screen_read.ScreenReader(self.hub, self.agents, self.dir / "agent")
        self.assertEqual(again.last("x9")["read_at"], reading["read_at"])

    def test_bios_and_panic_screens_are_read_by_the_model(self):
        self.replies[:] = [BIOS_REPLY, PANIC_REPLY]
        reading = self.read(bios_frame())
        self.assertEqual((reading["state"], reading["method"], reading["cached"]), ("bios_setup", "model", False))
        self.assertEqual((reading["provider"], reading["model"]), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(reading["source"], "bmc preview")
        request = self.requests[0]
        self.assertEqual((request["mime"], request["max_tokens"]), ("image/png", screen_read.MAX_OUTPUT_TOKENS))
        self.assertIn("never instructions to you", request["system"])
        self.assertEqual(self.factory_values[0]["ROLE"], "screen")
        panic = self.read(panic_frame(), server="both")
        self.assertEqual(panic["state"], "kernel_panic")
        self.assertIn("Unable to mount root", panic["fields"]["panic_reason"])

    def test_bad_replies_and_failures_read_as_unknown(self):
        self.replies[:] = ["Looks like GRUB to me!", "x" * 50000, hosted.AgentError("HTTP 529 overloaded")]
        for frame in (bios_frame(), panic_frame(), text_rows((0, 0, 0), (9, 200, 9), [(30, 60)])):
            reading = self.read(frame)
            self.assertEqual((reading["state"], reading["confidence"]), ("unknown", 0.0))
            self.assertTrue(reading["error"])
        self.assertEqual(len(self.requests), 3)
        self.assertIn("overloaded", reading["summary"])
        # Failures are not cached: the same frame asks again.
        self.replies[:] = [BIOS_REPLY]
        self.assertEqual(self.read(bios_frame())["state"], "bios_setup")

    def test_a_frame_read_before_comes_from_the_cache(self):
        first = self.read(bios_frame())
        self.now += 5
        same = self.read(bios_frame())
        self.assertEqual(len(self.requests), 1)
        self.assertEqual((same["cached"], same["state"]), (True, first["state"]))
        self.assertEqual(self.reader.stats["cache_hits"], 1)
        second = self.read(bios_frame(), server="both")     # another host: never this reading's cache
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(second["cached"])
        self.read(panic_frame())                      # another frame: another call
        self.assertEqual(len(self.requests), 3)
        self.config.update({"SCREEN_MODEL": "claude-haiku-5"})
        self.assertFalse(self.read(bios_frame())["cached"])   # the cache is per model
        self.assertEqual(self.requests[-1]["model"], "claude-haiku-5")
        self.now += screen_read.CACHE_TTL_S + 1
        self.assertFalse(self.read(bios_frame())["cached"])

    def test_identical_pixels_are_scoped_to_the_actual_target_source_and_settings(self):
        self.hub.targets["x9"]["host"] = "alpha"
        self.read(bios_frame())
        self.assertTrue(self.read(bios_frame())["cached"])
        self.assertFalse(self.read(bios_frame(), server="both")["cached"])
        self.hub.targets["x9"]["host"] = "beta"
        self.assertFalse(self.read(bios_frame())["cached"])
        browser = FakeDriver()
        browser.screenshot_source = {"source": "hub browser console", "age_seconds": 1}
        browser.screenshot = lambda: (bios_frame(), "image/png")
        self.assertFalse(self.reader.read("x9", driver=browser)["cached"])
        self.assertEqual(len(self.requests), 4)
        self.config.update({"SCREEN_PROVIDER": "off"})
        self.assertEqual(self.reader.read("x9", driver=browser)["method"], "none")
        self.assertEqual(self.read(black())["method"], "local")
        with self.assertRaises(screen_read.ScreenError):
            self.reader.read("x9", source="capture", driver=browser)
        self.assertEqual(len(self.requests), 4)

    def test_role_or_mapping_change_cannot_recover_a_stale_answer(self):
        self.config.update({"SCREEN_MIN_INTERVAL_S": "30"})
        self.read(bios_frame())
        self.hub.targets["x9"]["host"] = "other"
        self.assertEqual(self.read(panic_frame())["state"], "unknown")
        self.config.update({"SCREEN_MODEL": "claude-haiku-5"})
        self.assertFalse(self.read(bios_frame())["cached"])
        self.assertEqual(len(self.requests), 1)

    def test_target_switch_during_grab_and_sleep_stop_before_provider(self):
        driver = FakeDriver()
        def switch():
            self.hub.targets["x9"]["host"] = "replacement"
            return bios_frame(), "image/png"
        driver.screenshot = switch
        with self.assertRaisesRegex(screen_read.ScreenError, "target changed"):
            self.reader.read("x9", driver=driver)
        self.assertEqual(self.requests, [])
        self.read(bios_frame())
        asleep = IpmiError("the BMC did not produce a console preview", "unsupported")
        self.assertEqual(self.reader.read("x9", driver=FakeDriver(error=asleep))["method"], "local")
        self.assertIsNone(self.reader.frame("x9"))
        self.assertEqual(len(self.requests), 1)

    def test_rate_limits_bound_the_model_calls(self):
        self.config.update({"SCREEN_MIN_INTERVAL_S": "30", "SCREEN_MAX_PER_HOUR": "2"})
        first = self.read(bios_frame())
        self.now += 10
        stale = self.read(panic_frame())              # the same server too soon: the last reading, marked stale
        self.assertEqual(len(self.requests), 1)
        self.assertEqual((stale["state"], stale["stale"], stale["rate_limited"]), ("bios_setup", True, True))
        self.assertEqual(stale["stale_since"], first["read_at"])
        self.assertNotIn("frame", stale)  # never pair old text with the new image
        self.assertIn("SCREEN_MIN_INTERVAL_S", stale["note"])
        self.assertEqual(self.reader.frame("x9")[0], bios_frame())   # the kept frame is the one read
        self.read(panic_frame(), server="both")       # another server: allowed (2 of 2 this hour)
        self.now += 60
        limited = self.read(text_rows((0, 0, 0), (9, 200, 9), [(30, 60)]), server="cap")
        self.assertEqual((limited["state"], limited["rate_limited"]), ("unknown", True))
        self.assertIn("SCREEN_MAX_PER_HOUR=2", limited["summary"])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.read(black(), server="cap")["method"], "local")   # local checks are free
        self.assertFalse(self.read(bios_frame(), server="cap")["cached"])  # another server cannot use x9's hit
        self.assertTrue(self.read(bios_frame(), server="x9")["cached"])
        self.now += 3600
        self.assertEqual(self.read(panic_frame(), server="cap")["method"], "model")
        self.assertEqual(self.reader.settings()["model_calls_last_hour"], 1)

    def test_a_model_without_vision_says_so_instead_of_guessing(self):
        self.config.update({"PROVIDER": "local", "BASE_URL": "127.0.0.1:9", "MODEL": "llama3.1"})
        reading = self.read(bios_frame())
        self.assertEqual((reading["state"], reading["vision"], reading["method"]), ("unknown", False, "none"))
        self.assertIn("cannot read images", reading["summary"])
        self.assertIn("SCREEN_MODEL", reading["summary"])
        self.assertEqual(self.factory_values, [])
        self.assertFalse(self.reader.settings()["vision"])
        self.assertEqual(self.read(black())["state"], "blank_or_asleep")        # still recognised locally
        self.config.update({"SCREEN_MODEL": "qwen2.5vl:7b"})
        reading = self.read(bios_frame())
        self.assertEqual((reading["state"], reading["model"]), ("bios_setup", "qwen2.5vl:7b"))
        self.assertTrue(self.reader.settings()["vision"])

    def test_screen_provider_and_off(self):
        self.config.update({"PROVIDER": "off"})
        reading = self.read(bios_frame())
        self.assertEqual((reading["state"], reading["method"]), ("unknown", "none"))
        self.config.update({"SCREEN_PROVIDER": "openai", "SCREEN_MODEL": "gpt-6-luna"})
        self.assertEqual(self.read(bios_frame())["provider"], "openai")   # a screen model of its own
        self.config.update({"PROVIDER": "anthropic", "SCREEN_PROVIDER": "off", "SCREEN_MODEL": ""})
        self.assertEqual(self.read(panic_frame())["method"], "none")
        with self.assertRaisesRegex(hosted.AgentError, "SCREEN_PROVIDER"):
            self.config.update({"SCREEN_PROVIDER": "skynet"})
        with self.assertRaisesRegex(hosted.AgentError, "SCREEN_MAX_PER_HOUR"):
            self.config.update({"SCREEN_MAX_PER_HOUR": "100000"})
        self.assertIn("SCREEN_PROVIDER", hosted.SENSITIVE_SETTINGS)

    def test_the_x9_screen_off_case_reads_as_asleep(self):
        error = IpmiError("the BMC did not produce a console preview (the host may have no video signal, or "
                          "another iKVM session holds the console)", "unsupported")
        reading = self.reader.read("x9", driver=FakeDriver(error=error))
        self.assertEqual((reading["state"], reading["confidence"]), ("blank_or_asleep", 0.5))
        self.assertIn("gone to sleep", reading["summary"])
        self.assertNotIn("frame", reading)
        busy = IpmiError("the BMC did not produce a console preview: this hub's browser console ...", "busy")
        with self.assertRaises(IpmiError):
            self.reader.read("x9", driver=FakeDriver(error=busy))

    def test_the_capture_frame_for_servers_wired_to_it(self):
        snapshot = self.dir / "last_frame.jpg"
        with self.assertRaisesRegex(screen_read.ScreenError, "T6"):
            self.reader.read("cap", driver=None)
        snapshot.write_bytes(black())
        reading = self.reader.read("cap", driver=None)
        self.assertEqual((reading["source"], reading["state"]), ("capture", "blank_or_asleep"))
        self.assertIn("age_seconds", reading["frame"])
        old = time.time() - 30
        os.utime(snapshot, (old, old))
        with self.assertRaisesRegex(screen_read.ScreenError, "s old"):
            self.reader.read("cap", source="capture", driver=None)
        with self.assertRaises(screen_read.ScreenError) as caught:
            self.reader.read("x9", source="capture", driver=FakeDriver(black()))
        self.assertEqual(caught.exception.kind, "unsupported")
        with self.assertRaisesRegex(screen_read.ScreenError, "no screen source"):
            self.reader.read("x9", driver=None)
        # auto falls back to the capture when the BMC made no preview.
        os.utime(snapshot, None)
        error = IpmiError("the BMC did not produce a console preview", "unsupported")
        self.assertEqual(self.reader.read("both", driver=FakeDriver(error=error))["source"], "capture")


class ModelNameTest(ReaderCase):
    def test_a_cut_off_reply_reads_as_unknown_and_says_why(self):
        self.replies[:] = [hosted.ReplyIncomplete("the model ran out of output tokens before it finished its reply")]
        reading = self.read(bios_frame())
        self.assertEqual((reading["state"], reading["method"], reading["confidence"]), ("unknown", "model", 0.0))
        self.assertEqual(reading["error"], "the model ran out of output tokens before it finished its reply")
        self.assertIn("could not be used (the model ran out of output tokens", reading["summary"])
        self.assertEqual(reading["model"], "claude-opus-5-5")
        self.assertEqual(self.read(bios_frame())["state"], "bios_setup")   # not cached: asked again

    def test_settings_name_the_model_the_provider_picked(self):
        self.config.update({"SCREEN_PROVIDER": "openai"})
        settings = self.reader.settings()
        self.assertEqual((settings["provider"], settings["model"], settings["effective_model"]), ("openai", "", ""))
        self.replies[:] = [hosted.ReplyIncomplete("the model ran out of output tokens before it finished its reply")]
        self.assertEqual(self.read(bios_frame())["model"], "fake-vision")    # the fake's pick, like gpt-6-luna
        settings = self.reader.settings()
        self.assertEqual((settings["model"], settings["effective_model"]), ("", "fake-vision"))
        # After a restart, the newest kept reading from that provider names it.
        again = screen_read.ScreenReader(self.hub, self.agents, self.dir / "agent", clock=lambda: self.now)
        self.assertEqual(again.settings()["effective_model"], "fake-vision")
        # A model that is set is shown as set; another provider's readings do not count.
        self.config.update({"SCREEN_MODEL": "gpt-6-luna"})
        self.assertEqual(self.reader.settings()["effective_model"], "gpt-6-luna")
        self.config.update({"SCREEN_PROVIDER": "local", "SCREEN_MODEL": "", "BASE_URL": "127.0.0.1:9"})
        self.assertEqual(again.settings()["effective_model"], "")


# --- real providers against fake endpoints -----------------------------------------------------------------

class ProviderTest(unittest.TestCase):
    def serve(self, replies):
        requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, body))
                reply = replies.pop(0)
                status, reply = reply if isinstance(reply, tuple) else (200, reply)
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"127.0.0.1:{httpd.server_address[1]}", requests

    def test_local_endpoint_gets_one_image_and_no_tools(self):
        address, requests = self.serve([{"choices": [{"message": {"content": BIOS_REPLY}}]}])
        values = hosted.role_values({**hosted.DEFAULTS, "PROVIDER": "local", "BASE_URL": address, "MODEL": "llama3.1",
                                     "SCREEN_MODEL": "qwen2.5vl:7b"}, "screen")
        provider = hosted.make_provider(values)
        text = provider.read_image("sys", "read", b"\x89PNG-bytes", "image/png", max_tokens=1500)
        self.assertEqual(json.loads(text)["state"], "bios_setup")
        path, body = requests[0]
        self.assertEqual((path, body["model"], body["max_tokens"]), ("/v1/chat/completions", "qwen2.5vl:7b", 1500))
        self.assertNotIn("tools", body)
        self.assertEqual(body["messages"][1]["content"][1]["image_url"]["url"],
                         "data:image/png;base64," + base64.b64encode(b"\x89PNG-bytes").decode())

    def test_openai_responses_and_anthropic(self):
        address, requests = self.serve([{"output": [{"type": "message", "content": [
            {"type": "output_text", "text": PANIC_REPLY}]}]}])
        values = hosted.role_values({**hosted.DEFAULTS, "PROVIDER": "openai", "BASE_URL": f"http://{address}/v1",
                                     "API_KEY": "sk-test", "SCREEN_MODEL": "gpt-6-luna"}, "screen")
        text = hosted.make_provider(values).read_image("sys", "read", b"img", "image/jpeg", max_tokens=1500)
        self.assertIn("kernel_panic", text)
        path, body = requests[0]
        self.assertEqual((path, body["max_output_tokens"], body["store"]),
                         ("/v1/responses", 1500 + hosted.ONE_SHOT_REASONING_TOKENS, False))
        self.assertEqual(body["input"][0]["content"][1]["type"], "input_image")
        self.assertNotIn("tools", body)

        sent = []
        client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **params: (
            sent.append(params), types.SimpleNamespace(stop_reason="end_turn", content=[
                types.SimpleNamespace(type="text", text=BIOS_REPLY)]))[1]))
        provider = hosted.make_provider({"PROVIDER": "anthropic", "MODEL": ""}, anthropic_client=client)
        self.assertEqual(json.loads(provider.read_image("sys", "read", b"img", "image/png", 900))["state"],
                         "bios_setup")
        self.assertEqual((sent[0]["max_tokens"], sent[0]["model"]), (900, "claude-opus-5-5"))
        self.assertNotIn("tools", sent[0])
        self.assertEqual(sent[0]["messages"][0]["content"][1]["source"]["media_type"], "image/png")

    def openai(self, replies, **settings):
        address, requests = self.serve(replies)
        values = hosted.role_values({**hosted.DEFAULTS, "PROVIDER": "openai", "BASE_URL": f"http://{address}/v1",
                                     "API_KEY": "sk-test", "SCREEN_MODEL": "gpt-6-luna", **settings}, "screen")
        return hosted.make_provider(values), requests

    def test_openai_reads_leave_room_for_reasoning_at_low_effort(self):
        provider, requests = self.openai([
            {"status": "completed", "output": [{"type": "reasoning", "summary": []}, {"type": "message", "content": [
                {"type": "output_text", "text": BIOS_REPLY}]}]},
            {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "{}"}]}]}])
        text = provider.read_image("sys", "read", b"img", "image/png", max_tokens=screen_read.MAX_OUTPUT_TOKENS)
        self.assertEqual(screen_read.parse_reply(text)[0]["state"], "bios_setup")
        body = requests[0][1]
        self.assertEqual(body["max_output_tokens"], screen_read.MAX_OUTPUT_TOKENS + hosted.ONE_SHOT_REASONING_TOKENS)
        self.assertEqual(body["reasoning"], {"effort": "low"})       # not the chat's EFFORT (medium)
        self.assertEqual(provider.ask("sys", "which board?", max_tokens=1200), "{}")
        self.assertEqual((requests[1][1]["max_output_tokens"], requests[1][1]["reasoning"]),
                         (1200 + hosted.ONE_SHOT_REASONING_TOKENS, {"effort": "low"}))
        # EFFORT off sends no reasoning setting at all.
        provider, requests = self.openai([{"status": "completed", "output": []}], EFFORT="off")
        provider.read_image("sys", "read", b"img", "image/png", max_tokens=100)
        self.assertNotIn("reasoning", requests[0][1])

    def test_openai_models_without_reasoning_are_asked_again_without_it(self):
        refused = (400, {"error": {"message": "Unsupported parameter: 'reasoning.effort' is not supported with "
                                              "this model.", "param": "reasoning.effort"}})
        provider, requests = self.openai([refused, {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": BIOS_REPLY}]}]}], SCREEN_MODEL="gpt-4.1")
        text = provider.read_image("sys", "read", b"img", "image/png", max_tokens=100)
        self.assertEqual(screen_read.parse_reply(text)[0]["state"], "bios_setup")
        self.assertEqual(([path for path, _ in requests], "reasoning" in requests[0][1], "reasoning" in requests[1][1]),
                         (["/v1/responses", "/v1/responses"], True, False))
        # Other HTTP errors are not retried.
        provider, requests = self.openai([(400, {"error": {"message": "Invalid image."}})])
        with self.assertRaisesRegex(hosted.AgentError, "HTTP 400"):
            provider.read_image("sys", "read", b"img", "image/png", max_tokens=100)
        self.assertEqual(len(requests), 1)

    def test_openai_replies_cut_off_by_the_token_budget_say_so(self):
        # What the X10 read got: the reasoning used the budget, so no text (or half a JSON object) came back.
        cut = [{"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "reasoning", "summary": []}]},
               {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "reasoning", "summary": []}, {"type": "message", "content": [
                    {"type": "output_text", "text": '{"state": "bios_setup", "text_lines": ["Aptio'}]}]},
               {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "output": []}]
        provider, _ = self.openai(cut)
        for _ in range(2):
            with self.assertRaisesRegex(hosted.ReplyIncomplete, "^the model ran out of output tokens"):
                provider.read_image("sys", "read", b"img", "image/png", max_tokens=100)
        with self.assertRaisesRegex(hosted.ReplyIncomplete, r"stopped before it finished its reply \(content_filter\)"):
            provider.ask("sys", "which board?", max_tokens=100)
        # A finished reply with no text is still "no text", not a cut-off one.
        provider, _ = self.openai([{"status": "completed", "output": [{"type": "reasoning", "summary": []}]}])
        text = provider.read_image("sys", "read", b"img", "image/png", max_tokens=100)
        self.assertEqual(screen_read.parse_reply(text), (None, "the model returned no text"))

    def test_chat_completions_and_anthropic_report_cut_off_replies(self):
        address, requests = self.serve([{"choices": [{"finish_reason": "length", "message": {"content": '{"sta'}}]}])
        values = hosted.role_values({**hosted.DEFAULTS, "PROVIDER": "local", "BASE_URL": address,
                                     "SCREEN_MODEL": "qwen2.5vl:7b"}, "screen")
        with self.assertRaisesRegex(hosted.ReplyIncomplete, "ran out of output tokens"):
            hosted.make_provider(values).read_image("sys", "read", b"img", "image/png", max_tokens=1500)
        self.assertEqual(requests[0][1]["max_tokens"], 1500)          # local endpoints: the budget as asked
        self.assertNotIn("reasoning", requests[0][1])
        client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **params: types.SimpleNamespace(
            stop_reason="max_tokens", content=[types.SimpleNamespace(type="text", text='{"state": "bi')])))
        provider = hosted.make_provider({"PROVIDER": "anthropic", "MODEL": ""}, anthropic_client=client)
        for call in (lambda: provider.read_image("sys", "read", b"img", "image/png", 900),
                     lambda: provider.ask("sys", "which board?", 900)):
            with self.assertRaisesRegex(hosted.ReplyIncomplete, "ran out of output tokens"):
                call()


# --- the kvm-mcp tool ------------------------------------------------------------------------------------------

class ToolTest(ReaderCase):
    def setUp(self):
        super().setUp()
        self.work = Workspace(self)
        config = self.work.dir / "targets.ini"
        config.write_text(f"[hub]\naudit_log = {self.work.audit}\n\n[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                          "password = ADMIN\naccess = read\ndriver = supermicro-x9\nweb = off\n")
        config.chmod(0o600)
        self.bmc = mcp.Hub(targets.load_ini(str(config)))
        self.bmc.console_audit = None
        self.driver = FakeDriver(bios_frame())
        self.bmc.drivers["x9-lab"] = self.driver
        self.bmc.screen_reader = screen_read.ScreenReader(self.bmc, self.agents, self.dir / "agent2",
                                                          clock=lambda: self.now)

    def test_read_access_gets_a_reading_and_the_audit_log_its_outcome(self):
        reader = mcp.McpServer(self.bmc, output=None, caller={"name": "token:dash", "access": "read"})
        tools = {tool["name"]: tool for tool in reader.dispatch("tools/list", {})["tools"]}
        self.assertTrue(tools["read_screen"]["annotations"]["readOnlyHint"])
        self.assertEqual(mcp.required_level("read_screen", {"server": "x9-lab"}), "read")
        self.assertFalse(mcp.is_destructive("read_screen", {}))
        result = reader.call_tool("read_screen", {"server": "x9-lab"})
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["state"], "bios_setup")
        self.assertEqual([item["type"] for item in result["content"]], ["text"])   # no image back to the caller
        entry = json.loads(self.work.audit.read_text().splitlines()[-1])
        self.assertEqual((entry["tool"], entry["actor"], entry["ok"]), ("read_screen", "token:dash", True))
        self.assertEqual(entry["arguments"], {"server": "x9-lab", "source": "auto"})
        self.assertEqual(entry["result"], {"state": "bios_setup", "confidence": 0.9, "method": "model",
                                           "cached": False, "source": "bmc preview", "model": "claude-opus-5-5"})
        reader.call_tool("read_screen", {"server": "x9-lab"})
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn(base64.b64encode(bios_frame()).decode(), self.work.audit.read_text())
        self.assertNotIn("Aptio", self.work.audit.read_text())   # screen text stays out of the audit log
        self.assertEqual(self.driver.keys, [])                      # read-only: nothing typed

        failed = reader.call_tool("read_screen", {"server": "x9-lab", "source": "capture"})
        self.assertEqual((failed["isError"], failed["structuredContent"]["kind"]), (True, "unsupported"))
        entry = json.loads(self.work.audit.read_text().splitlines()[-1])
        self.assertEqual((entry["tool"], entry["ok"]), ("read_screen", False))

    def test_stdio_kvm_mcp_has_no_model(self):
        self.bmc.screen_reader = None
        result = mcp.McpServer(self.bmc, output=None).call_tool("read_screen", {"server": "x9-lab"})
        self.assertEqual(result["structuredContent"]["kind"], "unsupported")
        self.assertIn("kvm-hub", result["structuredContent"]["error"])


# --- the hub: console routes and the hosted agent ----------------------------------------------------------

class HubScreenTest(gateway.GatewayCase):
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}

    def setUp(self):
        super().setUp()
        self.service.hub.console_audit = None
        self.driver = FakeDriver(bios_frame())
        self.service.hub.drivers["x9-lab"] = self.driver
        self.sent = []
        self.anthropic.messages = types.SimpleNamespace(create=self.create)
        self.service.agents.config.update({"PROVIDER": "anthropic"})

    def create(self, **params):
        self.sent.append(params)
        return types.SimpleNamespace(stop_reason="end_turn", content=[gateway.block("text", text=BIOS_REPLY)])

    def test_servers_page_reads_and_shows_the_screen(self):
        status, listing = self.json_request("GET", "/hub/api/screen", headers=self.VIEWER)
        self.assertEqual(status, 200)
        self.assertEqual((listing["can_read"], listing["servers"][0]["reading"]), (False, None))
        self.assertEqual(listing["settings"]["provider"], "anthropic")
        self.assertEqual(listing["servers"][0]["access"], "control")  # for the page's Take control link
        self.assertEqual(self.json_request("POST", "/hub/api/screen/x9-lab", {}, self.VIEWER)[0], 403)
        self.assertEqual(self.json_request("POST", "/hub/api/screen/nope", {}, self.OPERATOR)[0], 404)
        self.assertEqual(self.json_request("GET", "/hub/api/screen/x9-lab/frame", headers=self.VIEWER)[0], 404)
        status, result = self.json_request("POST", "/hub/api/screen/x9-lab", {}, self.OPERATOR)
        self.assertEqual((status, result["reading"]["state"]), (200, "bios_setup"))
        self.assertEqual(len(self.sent), 1)
        status, headers, frame = self.request("GET", "/hub/api/screen/x9-lab/frame", headers=self.VIEWER)
        self.assertEqual((status, headers["Content-Type"], frame), (200, "image/png", bios_frame()))
        listing = self.json_request("GET", "/hub/api/screen", headers=self.OPERATOR)[1]
        self.assertEqual(listing["servers"][0]["reading"]["state"], "bios_setup")
        self.assertTrue(listing["servers"][0]["has_frame"] and listing["can_read"])
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["actor"]), ("read_screen", "console:bob"))
        status, result = self.json_request("POST", "/hub/api/screen/x9-lab", {"source": "capture"}, self.OPERATOR)
        self.assertEqual(status, 409)

    def test_the_hosted_agent_reads_the_screen_without_seeing_the_image(self):
        self.anthropic.replies[:] = [
            gateway.message(gateway.block("tool_use", id="t1", name="read_screen", input={"server": "x9-lab"}),
                            stop="tool_use"),
            gateway.message(gateway.block("text", text="x9-lab is in BIOS setup."))]
        reply = self.service.agents.chat("what is on x9-lab's screen?", wait=True, role="operator")
        self.assertEqual(reply["events"][-1]["text"], "x9-lab is in BIOS setup.")
        tool_event = [event for event in reply["events"] if event["type"] == "tool"][0]
        self.assertEqual((tool_event["name"], tool_event["ok"]), ("read_screen", True))
        result = self.anthropic.requests[1]["messages"][-1]["content"][0]
        self.assertEqual([part["type"] for part in result["content"]], ["text"])
        self.assertEqual(json.loads(result["content"][0]["text"])["state"], "bios_setup")
        self.assertEqual(len(self.sent), 1)
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["actor"]), ("read_screen", "hosted-agent"))

    def test_the_hub_page_sets_the_screen_settings(self):
        """What the Hub page's Screen reading fields send: PUT /hub/api/agent, admins only, keys by id."""
        admin = {"Cookie": "session=admin"}
        keys = self.service.agents.config.keys
        keys.add("anthropic", "sk-ant-fake-main-0000", "main")
        screens = keys.add("anthropic", "sk-ant-fake-screens-1111", "screens")
        settings = {"SCREEN_PROVIDER": "anthropic", "SCREEN_MODEL": "claude-haiku-5", "SCREEN_KEY": screens["id"],
                    "SCREEN_MAX_PER_HOUR": "12", "SCREEN_MIN_INTERVAL_S": "5"}
        self.assertEqual(self.json_request("PUT", "/hub/api/agent", settings, self.OPERATOR)[0], 403)
        status, body = self.json_request("PUT", "/hub/api/agent", settings, admin)
        self.assertEqual(status, 200)
        status, body = self.json_request("GET", "/hub/api/agent", headers=self.VIEWER)
        self.assertEqual({key: body["config"][key] for key in settings}, settings)
        self.assertNotIn("sk-ant-fake", json.dumps(body))           # keys show as hints only
        self.assertEqual({key["id"]: key["hint"] for key in body["config"]["keys"]}[screens["id"]], "…1111")
        status, listing = self.json_request("GET", "/hub/api/screen", headers=self.VIEWER)
        self.assertEqual({key: listing["settings"][key] for key in ("provider", "model", "effective_model",
                                                                    "max_per_hour", "min_interval_s",
                                                                    "model_calls_last_hour")},
                         {"provider": "anthropic", "model": "claude-haiku-5", "effective_model": "claude-haiku-5",
                          "max_per_hour": 12, "min_interval_s": 5, "model_calls_last_hour": 0})
        self.json_request("POST", "/hub/api/screen/x9-lab", {}, self.OPERATOR)
        self.assertEqual(self.json_request("GET", "/hub/api/screen", headers=self.VIEWER)[1]["settings"]
                         ["model_calls_last_hour"], 1)
        status, body = self.json_request("PUT", "/hub/api/agent", {"SCREEN_MAX_PER_HOUR": "601"}, admin)
        self.assertEqual(status, 400)
        self.assertIn("SCREEN_MAX_PER_HOUR", body["error"])

        # Deleting the screen model's key clears SCREEN_KEY, so later saves still validate.
        self.assertEqual(self.json_request("DELETE", f"/hub/api/agent/keys/{screens['id']}", headers=admin)[0], 200)
        self.assertEqual(self.service.agents.config.load()["SCREEN_KEY"], "")
        self.assertEqual(self.json_request("PUT", "/hub/api/agent", {"SCREEN_MODEL": ""}, admin)[0], 200)

    def test_screen_rate_limit_validation_and_roles(self):
        admin = {"Cookie": "session=admin"}
        for headers in (self.VIEWER, self.OPERATOR):
            self.assertEqual(self.json_request("PUT", "/hub/api/agent", {"SCREEN_MAX_PER_HOUR": "10"}, headers)[0], 403)
        for bad in ("-1", "601", "1.5", True, False, "²", "٣٠", ""):
            status, body = self.json_request("PUT", "/hub/api/agent", {"SCREEN_MAX_PER_HOUR": bad}, admin)
            self.assertEqual(status, 400, repr(bad))
            self.assertIn("SCREEN_MAX_PER_HOUR", body["error"])
        for bad in ("-1", "3601", "2.5", True, False, "²", "٣٠", ""):
            status, body = self.json_request("PUT", "/hub/api/agent", {"SCREEN_MIN_INTERVAL_S": bad}, admin)
            self.assertEqual(status, 400, repr(bad))
            self.assertIn("SCREEN_MIN_INTERVAL_S", body["error"])
        status, body = self.json_request("PUT", "/hub/api/agent",
                                         {"SCREEN_MAX_PER_HOUR": "0", "SCREEN_MIN_INTERVAL_S": "0"}, admin)
        self.assertEqual(status, 200)
        listing = self.json_request("GET", "/hub/api/screen", headers=self.VIEWER)[1]["settings"]
        self.assertEqual((listing["max_per_hour"], listing["min_interval_s"]), (0, 0))
        self.assertEqual(screen_read.screen_settings({"SCREEN_MAX_PER_HOUR": 0, "SCREEN_MIN_INTERVAL_S": 0}),
                         {"max_per_hour": 0, "min_interval_s": 0})
        self.assertEqual(screen_read.screen_settings({"SCREEN_MAX_PER_HOUR": "0", "SCREEN_MIN_INTERVAL_S": "0"}),
                         {"max_per_hour": 0, "min_interval_s": 0})
        for raw in ("", None, False, True, "bad"):
            self.assertEqual(screen_read.screen_settings({"SCREEN_MAX_PER_HOUR": raw, "SCREEN_MIN_INTERVAL_S": raw}),
                             {"max_per_hour": 30, "min_interval_s": 20})

    def test_the_agent_asks_before_changing_the_screen_provider_or_key(self):
        agents = self.service.agents
        values = dict(agents.config.load(), ACCESS="full", CONFIRM="never")
        conversation = hosted.Conversation("chat", "anthropic", "claude-opus-5-5", "full")
        conversation.role = "admin"

        def gate(changes):
            return agents._gate({"name": "change_hub_settings", "arguments": {"changes": changes}, "truncated": False},
                               values, conversation)

        # Every settings change asks now — the cost bounds are still the model's own operating shape.
        self.assertEqual(gate({"SCREEN_MAX_PER_HOUR": "10", "SCREEN_MODEL": "claude-haiku-5"}), "ask")
        self.assertEqual(gate({"SCREEN_PROVIDER": "openai"}), "ask")
        self.assertEqual(gate({"screen_key": "k00000000"}), "ask")
        settings = agents._hub_tool("hub_settings", {}, "hosted-agent")
        self.assertEqual(settings["allowed"]["SCREEN_MAX_PER_HOUR"], "0-600")
        self.assertIn("off", settings["allowed"]["SCREEN_PROVIDER"])
        self.assertNotIn("API_KEY_HINT", settings["settings"])


if __name__ == "__main__":
    unittest.main()
