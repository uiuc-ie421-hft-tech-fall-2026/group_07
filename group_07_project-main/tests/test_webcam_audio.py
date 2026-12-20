from collections import deque
import json
import math
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import webcam_audio_monitor as audio


class WebcamMeasurementsTest(unittest.TestCase):
    def test_silence_and_known_frequency(self):
        rms, peak, bands = audio.measure(bytes(audio.SAMPLE_RATE * 2))
        self.assertEqual((rms, peak), (audio.DB_FLOOR, audio.DB_FLOOR))
        self.assertEqual(bands, [audio.DB_FLOOR] * audio.BAND_COUNT)
        signal_samples = (round(16384 * math.sin(2 * math.pi * 1000 * i / audio.SAMPLE_RATE))
                          for i in range(audio.SAMPLE_RATE))
        pcm = struct.pack(f"<{audio.SAMPLE_RATE}h", *signal_samples)
        rms, peak, bands = audio.measure(pcm)
        self.assertAlmostEqual(rms, -9.0, delta=0.1)
        self.assertAlmostEqual(peak, -6.0, delta=0.1)
        strongest = bands.index(max(bands))
        self.assertIn(strongest, (7, 8, 9))
        self.assertLess(bands[30], -60)

    def test_history_is_bounded_and_expires_and_contains_no_pcm(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "metrics.json"
            bands = [audio.DB_FLOOR] * audio.BAND_COUNT
            history = deque(([float(i), -40, -10, bands] for i in range(310)), maxlen=audio.HISTORY_SECONDS)
            audio.publish(destination, history, "live", 310.0)
            result = json.loads(destination.read_text())
            self.assertEqual(result["status"], "live")
            self.assertLessEqual(len(result["samples"]), 300)
            self.assertTrue(all(sample[0] > 10.0 for sample in result["samples"]))
            self.assertEqual(len(result["samples"][0]), 4)
            audio.publish(destination, history, "waiting", 611.0)
            self.assertEqual(json.loads(destination.read_text())["samples"], [])
            self.assertEqual(list(destination.parent.iterdir()), [destination])


class WebcamAudioLaunchTest(unittest.TestCase):
    def capture_arguments(self, mode, calls):
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            fake_ffmpeg = temporary / "ffmpeg"
            fake_ffmpeg.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$AUDIO_TEST_ARGS"\nexit 1\n')
            fake_ffmpeg.chmod(0o755)
            args_log = temporary / "args"
            environment = dict(os.environ, PATH=str(temporary) + os.pathsep + os.environ["PATH"],
                               KVM_CAPTURE_MODE=mode, KVM_AUDIO_DEVICE="plughw:CARD=example,DEV=0",
                               KVM_VIDEO_DEVICE="/dev/null", KVM_FRAME_HEARTBEAT=str(temporary / "frame"),
                               KVM_FRAME_SNAPSHOT=str(temporary / "frame.jpg"),
                               KVM_STREAM_LOG=str(temporary / "ffmpeg.log"), AUDIO_TEST_ARGS=str(args_log))
            process = subprocess.Popen(["bash", str(ROOT / "scripts/stream_loop.sh")], env=environment,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if args_log.exists() and len(args_log.read_text().splitlines()) >= calls:
                        return args_log.read_text().splitlines()
                    time.sleep(0.05)
                self.fail("stream script did not launch the expected FFmpeg attempts")
            finally:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)

    def test_webcam_publishes_opus_and_retries_video_if_audio_cannot_start(self):
        first, second, *_ = self.capture_arguments("webcam", 2)
        self.assertIn("-f alsa -sample_rate 16000 -channels 2 -i plughw:CARD=example,DEV=0", first)
        self.assertIn("-map 1:a:0 -c:a libopus -ar 48000 -b:a 48k", first)
        self.assertNotIn("-f alsa", second)
        self.assertNotIn("-map 1:a:0", second)

    def test_server_capture_never_opens_the_webcam_microphone(self):
        for mode in ("local", "remote"):
            with self.subTest(mode=mode):
                args = self.capture_arguments(mode, 1)[0]
                self.assertNotIn("-f alsa", args)
                self.assertNotIn("-map 1:a:0", args)

    def test_audio_history_route_stays_behind_the_session_gate(self):
        caddy = (ROOT / "config/Caddyfile").read_text()
        route = caddy.index("handle /webcam_audio.json")
        gate = caddy.index("forward_auth 127.0.0.1:8000", caddy.index("route {"))
        self.assertLess(gate, route)
        self.assertIn('root * /run/kvm', caddy[route:route + 180])
        self.assertIn('header Cache-Control "no-store"', caddy[route:route + 180])


if __name__ == "__main__":
    unittest.main()
