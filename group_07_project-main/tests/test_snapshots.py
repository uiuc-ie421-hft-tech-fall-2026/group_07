"""Screen snapshots for the dashboard (services/kvm-hub/snapshots.py): rate limit, fallbacks, routes.

A snapshot only grabs an image: these tests check that the screen model is never asked. The
BMC is a fake driver; frames are PNGs from test_screen_read. No hardware, network or key.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import agent as hosted  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import screen_read  # noqa: E402
import snapshots  # noqa: E402
import test_hub_gateway as gateway  # noqa: E402
from test_screen_read import BIOS_REPLY, FakeDriver, bios_frame, panic_frame  # noqa: E402

NOW = 1_800_000_000.0


class NoModel:
    """A provider factory that fails the test if anything asks a model."""

    def __init__(self, case):
        self.case = case

    def __call__(self, values):
        self.case.fail("a snapshot asked the screen model")


class SnapshotCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.now = NOW
        config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        config.update({"PROVIDER": "anthropic", "SCREEN_MIN_INTERVAL_S": "0"})
        self.agents = types.SimpleNamespace(config=config, provider_factory=NoModel(self))
        self.driver = FakeDriver(bios_frame())
        self.drivers = {"x9": self.driver}
        self.shared = {}

        def driver(name):
            if name not in self.drivers:
                raise IpmiError("no BMC detected", "unreachable")
            return self.drivers[name]

        self.hub = types.SimpleNamespace(targets={"x9": {"driver": "supermicro-x9", "host": "10.0.0.9"},
                                                  "x10": {"driver": "auto", "host": "10.0.0.10"}},
                                         driver=driver)
        self.reader = screen_read.ScreenReader(self.hub, self.agents, self.dir / "agent", clock=lambda: self.now,
                                               snapshot_path=self.dir / "last_frame.jpg")
        self.reader.read = lambda *args, **kwargs: self.fail("a snapshot made a screen reading")
        self.reader.interpret = lambda *args, **kwargs: self.fail("a snapshot interpreted a frame")
        self.snaps = snapshots.Snapshots(self.hub, self.reader, clock=lambda: self.now, min_interval_s=60,
                                         console_frame=lambda target: self.shared.get(target.get("host")))


class SnapshotTest(SnapshotCase):
    def test_a_snapshot_grabs_the_screen_without_the_model(self):
        meta = self.snaps.snapshot("x9")
        self.assertEqual(self.driver.shots, 1)
        self.assertEqual((meta["has_frame"], meta["source"], meta["kept_by"], meta["stored"]),
                         (True, "bmc preview", "snapshot", False))
        self.assertEqual((meta["age_s"], meta["taken_at"], meta["mime"]), (0, snapshots.iso(NOW), "image/png"))
        self.assertEqual(self.snaps.image("x9"), (bios_frame(), "image/png"))
        self.assertEqual(self.reader.stats["model_calls"], 0)
        self.assertNotIn("error", meta)

    def test_the_bmc_is_asked_at_most_once_a_minute(self):
        self.snaps.snapshot("x9")
        self.now += 30
        meta = self.snaps.snapshot("x9")
        self.assertEqual(self.driver.shots, 1)
        self.assertEqual((meta["age_s"], meta["next_try_s"]), (30, 30))
        self.now += 30
        self.snaps.snapshot("x9")
        self.assertEqual(self.driver.shots, 2)
        # A failed try counts as a try: a busy BMC is not asked again at once either.
        self.driver.error = IpmiError("another iKVM session holds the console", "busy")
        self.now += 60
        self.snaps.snapshot("x9")
        self.now += 10
        self.snaps.snapshot("x9")
        self.assertEqual(self.driver.shots, 3)

    def test_a_failed_try_keeps_the_last_frame_with_its_age(self):
        self.snaps.snapshot("x9")
        self.driver.error = IpmiError("the BMC web login failed", "unreachable")
        self.now += 120
        meta = self.snaps.snapshot("x9")
        self.assertEqual((meta["has_frame"], meta["age_s"], meta["stored"]), (True, 120, True))
        self.assertIn("web login failed", meta["error"])
        self.assertEqual(meta["last_try"], {"at": snapshots.iso(NOW + 120), "ok": False})
        self.assertEqual(self.snaps.image("x9")[0], bios_frame())

    def test_with_no_snapshot_the_screen_readings_frame_or_the_console_frame_is_used(self):
        # x10 has no BMC answer: nothing can be grabbed.
        meta = self.snaps.snapshot("x10")
        self.assertFalse(meta["has_frame"])
        self.assertIn("no BMC detected", meta["error"])  # the BMC's own error, not "no screen source"
        # The frame behind x10's last screen reading, five minutes old.
        self.reader._save("x10", {"state": "bios_setup", "source": "bmc preview",
                                  "read_at": screen_read.now_iso(NOW - 300)}, panic_frame(), "image/png")
        meta = self.snaps.meta("x10")
        self.assertEqual((meta["has_frame"], meta["age_s"], meta["kept_by"], meta["stored"]),
                         (True, 300, "screen reading", True))
        self.assertEqual(self.snaps.image("x10"), (panic_frame(), "image/png"))
        # The browser console shared a newer frame for x10's BMC: the newest wins.
        self.shared["10.0.0.10"] = (bios_frame(), "image/png", NOW - 20)
        meta = self.snaps.meta("x10")
        self.assertEqual((meta["age_s"], meta["source"], meta["kept_by"]), (20, "hub browser console", "browser console"))

    def test_the_newest_frame_wins_whichever_way_it_was_made(self):
        self.snaps.snapshot("x9")                                        # NOW: the BMC preview
        self.reader._save("x9", {"state": "bios_setup", "source": "bmc preview",
                                 "read_at": screen_read.now_iso(NOW - 60)}, panic_frame(), "image/png")
        self.shared["10.0.0.9"] = (panic_frame(), "image/png", NOW - 30)
        self.assertEqual(self.snaps.meta("x9")["kept_by"], "snapshot")
        # The browser console uploads a frame (kvm-hub hands it over by name): newer, so it wins.
        self.now += 20
        self.snaps.note("x9", panic_frame(), None, "hub browser console", "browser console")
        meta = self.snaps.meta("x9")
        self.assertEqual((meta["kept_by"], meta["source"], meta["mime"], meta["age_s"], meta["stored"]),
                         ("browser console", "hub browser console", "image/png", 0, True))
        self.assertEqual(self.snaps.image("x9"), (panic_frame(), "image/png"))
        # A newer snapshot wins again; a non-image is never noted.
        self.now += 60
        self.snaps.snapshot("x9")
        self.snaps.note("x9", b"not an image", "image/png", "hub browser console", "browser console")
        self.assertEqual((self.snaps.meta("x9")["kept_by"], self.snaps.image("x9")[0]), ("snapshot", bios_frame()))

    def test_a_screen_readings_frame_reaches_the_dashboard_even_when_the_model_was_not_asked(self):
        # The rate limit keeps the model away and the reading keeps its old frame; the dashboard
        # still gets the new one.
        self.agents.config.update({"SCREEN_MAX_PER_HOUR": "0"})
        reader = screen_read.ScreenReader(self.hub, self.agents, self.dir / "agent2", clock=lambda: self.now,
                                          snapshot_path=self.dir / "last_frame.jpg")
        snaps = snapshots.Snapshots(self.hub, reader, clock=lambda: self.now, console_frame=lambda target: None)
        reading = reader.read("x9", "auto", self.driver)
        self.assertTrue(reading["rate_limited"])
        self.assertIsNone(reader.frame("x9"))
        meta = snaps.meta("x9")
        self.assertEqual((meta["has_frame"], meta["kept_by"], meta["source"], meta["age_s"]),
                         (True, "screen reading", "bmc preview", 0))
        self.assertEqual(snaps.image("x9"), (bios_frame(), "image/png"))
        self.assertEqual(self.driver.shots, 1)  # the reading's grab, not another for the dashboard
        self.assertEqual(reader.stats["model_calls"], 0)

    def test_refresh_and_rereading_do_not_renew_a_browser_frame(self):
        self.driver.screenshot_source = {"source": "hub browser console", "age_seconds": 26}
        self.driver.screenshot = lambda: (bios_frame(), "image/png")
        self.assertEqual(self.snaps.snapshot("x9")["age_s"], 26)
        self.agents.config.update({"PROVIDER": "off"})
        reader = screen_read.ScreenReader(self.hub, self.agents, self.dir / "history", clock=lambda: self.now)
        snaps = snapshots.Snapshots(self.hub, reader, clock=lambda: self.now, console_frame=lambda target: None)
        reader.read("x9", "auto", self.driver)
        self.now += 14
        self.assertEqual(self.snaps.meta("x9")["age_s"], 40)
        self.assertEqual(snaps.meta("x9")["age_s"], 40)
        snaps.noted.clear()  # retained reading alone after a restart
        self.assertEqual(snaps.meta("x9")["age_s"], 40)

    def test_a_busy_bmc_falls_back_to_the_consoles_frame_and_says_why(self):
        # An iKVM viewer (the browser console) holds the X9's only session, so it makes no preview.
        self.shared["10.0.0.9"] = (panic_frame(), "image/png", NOW - 40)
        self.driver.error = IpmiError("the BMC did not produce a console preview: this hub's browser BMC console "
                                      "(kvm-bmc-video) is connected to the BMC's iKVM", "busy")
        meta = self.snaps.snapshot("x9")
        self.assertEqual((meta["has_frame"], meta["kept_by"], meta["source"], meta["age_s"], meta["stored"]),
                         (True, "browser console", "hub browser console", 40, True))
        self.assertEqual(meta["error_kind"], "busy")
        self.assertEqual(self.snaps.image("x9"), (panic_frame(), "image/png"))
        # Another kind of failure carries its own kind, and a plain exception none.
        self.driver.error = IpmiError("the BMC web login failed", "unreachable")
        self.now += 60
        self.assertEqual(self.snaps.snapshot("x9")["error_kind"], "unreachable")
        self.driver.error = OSError("timed out")
        self.now += 60
        self.assertNotIn("error_kind", self.snaps.snapshot("x9"))

    def test_no_preview_reads_as_an_error_not_a_frame(self):
        self.driver.error = IpmiError("the BMC did not produce a console preview", "unsupported")
        meta = self.snaps.snapshot("x9")
        self.assertFalse(meta["has_frame"])
        # Short and factual: the dashboard composes the power-aware explanation for this kind.
        self.assertEqual(meta["error"], "the BMC made no preview image")
        self.assertEqual(meta["error_kind"], "no_preview")
        self.assertNotIn("sleeping display", meta["error"])

    def test_the_overview_asks_no_bmc(self):
        listing = self.snaps.overview()
        self.assertEqual([entry["server"] for entry in listing["servers"]], ["x10", "x9"])
        self.assertEqual(self.driver.shots, 0)
        self.assertEqual(listing["servers"][1]["next_try_s"], 0)

    def test_console_frames_are_read_for_x9_style_targets_only(self):
        self.assertIsNone(snapshots.console_frame({"driver": "redfish", "host": "10.0.0.1"}))
        self.assertIsNone(snapshots.console_frame({"driver": "supermicro-x9", "host": "10.0.0.1", "web": "off"}))


class HubSnapshotTest(gateway.GatewayCase):
    VIEWER = {"Cookie": "session=view"}

    def setUp(self):
        super().setUp()
        self.service.hub.console_audit = None
        self.driver = FakeDriver(bios_frame())
        self.service.hub.drivers["x9-lab"] = self.driver
        self.now = NOW
        self.service.snapshots.clock = lambda: self.now
        self.sent = []
        self.anthropic.messages = types.SimpleNamespace(create=self.create)
        self.service.agents.config.update({"PROVIDER": "anthropic"})

    def create(self, **params):
        self.sent.append(params)
        return types.SimpleNamespace(stop_reason="end_turn", content=[gateway.block("text", text=BIOS_REPLY)])

    def test_signed_in_roles_get_snapshots_and_nobody_else(self):
        for path in ("/hub/api/snapshots", "/hub/api/snapshots/x9-lab", "/hub/api/snapshots/x9-lab/image"):
            self.assertEqual(self.json_request("GET", path)[0], 401, path)
            self.assertEqual(self.json_request("GET", path, headers={"Cookie": "session=nobody"})[0], 401, path)
        self.assertEqual(self.driver.shots, 0)
        status, listing = self.json_request("GET", "/hub/api/snapshots", headers=self.VIEWER)
        self.assertEqual(status, 200)
        self.assertEqual([(s["server"], s["has_frame"]) for s in listing["servers"]], [("x9-lab", False)])
        self.assertEqual(self.json_request("GET", "/hub/api/snapshots/x9-lab/image", headers=self.VIEWER)[0], 404)
        status, meta = self.json_request("GET", "/hub/api/snapshots/x9-lab", headers=self.VIEWER)
        self.assertEqual((status, meta["has_frame"], meta["source"]), (200, True, "bmc preview"))
        status, headers, image = self.request("GET", "/hub/api/snapshots/x9-lab/image", headers=self.VIEWER)
        self.assertEqual((status, headers["Content-Type"], image), (200, "image/png", bios_frame()))
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_unknown_servers_are_404(self):
        for path in ("/hub/api/snapshots/nope", "/hub/api/snapshots/nope/image", "/hub/api/snapshots/@console"):
            self.assertEqual(self.json_request("GET", path, headers=self.VIEWER)[0], 404, path)
        self.assertEqual(self.driver.shots, 0)

    def test_the_route_is_rate_limited_and_falls_back_and_never_asks_the_model(self):
        for _ in range(3):
            self.json_request("GET", "/hub/api/snapshots/x9-lab", headers=self.VIEWER)
        self.assertEqual(self.driver.shots, 1)
        self.driver.error = IpmiError("another iKVM session holds the console", "busy")
        self.now += 90
        status, meta = self.json_request("GET", "/hub/api/snapshots/x9-lab", headers=self.VIEWER)
        self.assertEqual((status, meta["has_frame"], meta["age_s"], meta["stored"]), (200, True, 90, True))
        self.assertIn("iKVM session", meta["error"])
        self.assertEqual(self.driver.shots, 2)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.service.screen.stats["model_calls"], 0)
        # Nothing was written as a screen reading, and nothing went to the audit log.
        self.assertIsNone(self.service.screen.last("x9-lab"))
        audit = self.work.audit.read_text() if self.work.audit.exists() else ""
        self.assertNotIn("x9-lab", "".join(line for line in audit.splitlines()
                                           if json.loads(line).get("tool") in ("read_screen", "console_screenshot")))

    def test_a_frame_the_browser_console_shares_is_on_the_dashboard(self):
        # This X9 has web = off, so its frame file is not looked up by host: kvm-hub hands the
        # frame to the snapshots by name as it stores it.
        frames = mock.patch.dict(os.environ, {"KVM_CONSOLE_FRAMES": str(self.temp / "frames")})
        frames.start()
        self.addCleanup(frames.stop)
        jpeg = b"\xff\xd8\xff\xe0" + b"\0" * 200
        request = urllib.request.Request(self.base + "/hub/api/console/frame", data=jpeg, method="POST",
                                         headers={"Cookie": "session=op", "Content-Type": "image/jpeg"})
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)
        status, listing = self.json_request("GET", "/hub/api/snapshots", headers=self.VIEWER)
        meta = listing["servers"][0]
        self.assertEqual((status, meta["server"], meta["has_frame"], meta["source"], meta["kept_by"], meta["mime"]),
                         (200, "x9-lab", True, "hub browser console", "browser console", "image/jpeg"))
        status, headers, image = self.request("GET", "/hub/api/snapshots/x9-lab/image", headers=self.VIEWER)
        self.assertEqual((status, headers["Content-Type"], image), (200, "image/jpeg", jpeg))
        self.assertEqual(self.driver.shots, 0)

    def test_the_screen_readers_own_use_of_frames_is_unchanged(self):
        self.json_request("GET", "/hub/api/snapshots/x9-lab", headers=self.VIEWER)
        status, result = self.json_request("POST", "/hub/api/screen/x9-lab", {}, {"Cookie": "session=op"})
        self.assertEqual((status, result["reading"]["state"]), (200, "bios_setup"))
        self.assertEqual(len(self.sent), 1)
        status, _, frame = self.request("GET", "/hub/api/screen/x9-lab/frame", headers=self.VIEWER)
        self.assertEqual((status, frame), (200, bios_frame()))


if __name__ == "__main__":
    unittest.main()
