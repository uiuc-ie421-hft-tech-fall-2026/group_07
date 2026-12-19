"""Remote capture mode: who may publish the console video to the hub, and who may read it.

scripts/start_stream.sh hands KVM_CAPTURE_NODE_IP to MediaMTX as the publishers of the hdmi path,
and config/mediamtx-remote.yml keeps readers to the hub itself. StartScriptTest runs the script with
a stand-in MediaMTX, so it runs anywhere. ReceiverTest starts the bundled MediaMTX on loopback and
asks it over RTSP from other loopback addresses, which Linux answers on; bin/mediamtx is built for
the Pi, so that class skips on a machine that cannot run it.
"""
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIAMTX = ROOT / "bin" / "mediamtx"
REMOTE_CONFIG = ROOT / "config" / "mediamtx-remote.yml"

STAND_IN = r"""#!/bin/bash
printf 'config=%s\npublishers=%s\n' "$1" "${MTX_PATHS_HDMI_PUBLISHIPS-unset}"
"""

SDP = (b"v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=test\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n"
       b"m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\n"
       b"a=control:trackID=0\r\n")


def remote_config():
    """(top-level keys, settings of the hdmi path) of mediamtx-remote.yml, without a YAML parser."""
    top, hdmi, inside = set(), {}, False
    for line in REMOTE_CONFIG.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, _, value = line.strip().partition(":")
        if not line.startswith(" "):
            top.add(key)
            inside = False
        elif line.startswith("    ") and inside:
            hdmi[key] = value.strip()
        else:
            inside = line.rstrip() == "  hdmi:"
    return top, hdmi


class StartScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for folder in ("scripts", "config", "bin"):
            (self.tmp / folder).mkdir()
        shutil.copy(ROOT / "scripts" / "start_stream.sh", self.tmp / "scripts")
        shutil.copy(REMOTE_CONFIG, self.tmp / "config")
        stand_in = self.tmp / "bin" / "mediamtx"
        stand_in.write_text(STAND_IN)
        stand_in.chmod(0o755)

    def start(self, **settings):
        """Run start_stream.sh in remote mode; (publishers MediaMTX was given, config it was given, stderr)."""
        env = {"PATH": os.environ["PATH"], "KVM_CAPTURE_MODE": "remote", **settings}
        result = subprocess.run(["bash", str(self.tmp / "scripts" / "start_stream.sh")], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        said = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        return said["publishers"], Path(said["config"]), result.stderr

    def test_the_named_capture_node_is_the_only_publisher(self):
        publishers, config, warning = self.start(KVM_CAPTURE_NODE_IP="192.168.50.2")
        self.assertEqual(publishers, "192.168.50.2")
        self.assertEqual(config.resolve(), (self.tmp / "config" / "mediamtx-remote.yml").resolve())
        self.assertEqual(warning, "")

    def test_a_list_of_addresses_and_ranges_is_passed_without_its_spaces(self):
        publishers, _, warning = self.start(KVM_CAPTURE_NODE_IP=" 192.168.50.2, fd00::2,\t10.0.0.0/24 ")
        self.assertEqual(publishers, "192.168.50.2,fd00::2,10.0.0.0/24")
        self.assertEqual(warning, "")

    def test_an_unnamed_capture_node_is_warned_about(self):
        for settings in ({}, {"KVM_CAPTURE_NODE_IP": ""}, {"KVM_CAPTURE_NODE_IP": "  "}):
            with self.subTest(settings=settings):
                publishers, _, warning = self.start(**settings)
                # MediaMTX is told nothing, which leaves the path open to any publisher.
                self.assertEqual(publishers, "unset")
                self.assertRegex(warning, r"WARNING: KVM_CAPTURE_NODE_IP is not set.*8554.*publish")

    def test_a_named_capture_node_replaces_a_publisher_set_for_mediamtx_directly(self):
        publishers, _, warning = self.start(MTX_PATHS_HDMI_PUBLISHIPS="10.0.0.9")
        self.assertEqual((publishers, warning), ("10.0.0.9", ""))
        publishers, _, warning = self.start(MTX_PATHS_HDMI_PUBLISHIPS="10.0.0.9", KVM_CAPTURE_NODE_IP="192.168.50.2")
        self.assertEqual((publishers, warning), ("192.168.50.2", ""))

    def test_the_receiver_config_lets_only_the_hub_read(self):
        top, hdmi = remote_config()
        self.assertEqual(hdmi.get("readIPs"), "['127.0.0.1', '::1']")
        # start_stream.sh sets the publishers; a list here would be replaced by it without notice.
        self.assertNotIn("publishIPs", hdmi)
        # MediaMTX refuses a file with both forms, and behind a trusted proxy it would judge every
        # browser by its own address, which is never loopback.
        self.assertFalse(top & {"authInternalUsers", "webrtcTrustedProxies"}, top)


def mediamtx_runs_here():
    try:
        return subprocess.run([str(MEDIAMTX), "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def other_loopback_addresses_answer():
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.2", 0))
        return True
    except OSError:
        return False


class ReceiverTest(unittest.TestCase):
    """The bundled MediaMTX with the repository's config, started by the repository's script."""

    HUB, STRANGER, NODE = "127.0.0.1", "127.0.0.2", "127.0.0.3"

    @classmethod
    def setUpClass(cls):
        if not (mediamtx_runs_here() and other_loopback_addresses_answer()):
            raise unittest.SkipTest("bin/mediamtx is built for the Pi and does not run on this machine")

    def start(self, **settings):
        with socket.socket() as free:
            free.bind((self.HUB, 0))
            self.port = free.getsockname()[1]
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        # One loopback RTSP port and no WebRTC, so a MediaMTX already running here is left alone.
        env = {"PATH": os.environ["PATH"], "KVM_CAPTURE_MODE": "remote", "MTX_WEBRTC": "no",
               "MTX_RTSPADDRESS": f"{self.HUB}:{self.port}", **settings}
        receiver = subprocess.Popen(["bash", str(ROOT / "scripts" / "start_stream.sh")], env=env,
                                    stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(self.stop, receiver)

        def said():
            log.seek(0)
            return log.read().decode(errors="replace")

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and receiver.poll() is None:
            try:
                socket.create_connection((self.HUB, self.port), timeout=1).close()
                return said
            except OSError:
                time.sleep(0.1)
        self.fail(f"MediaMTX did not start listening:\n{said()}")

    @staticmethod
    def stop(receiver):
        if receiver.poll() is None:
            receiver.send_signal(signal.SIGINT)
            try:
                receiver.wait(timeout=10)
            except subprocess.TimeoutExpired:
                receiver.kill()
                receiver.wait()

    def ask(self, sock, request, body=b""):
        """Send one RTSP request; the status code of the answer."""
        sock.sendall(("\r\n".join(request) + "\r\n\r\n").encode() + body)
        reply = b""
        while b"\r\n\r\n" not in reply:
            chunk = sock.recv(4096)
            if not chunk:
                break
            reply += chunk
        status = re.match(rb"RTSP/1\.0 (\d{3}) ", reply)
        self.assertTrue(status, reply)
        self.answer = reply.decode(errors="replace")
        return int(status.group(1))

    def connect(self, source):
        sock = socket.create_connection((self.HUB, self.port), timeout=15, source_address=(source, 0))
        self.addCleanup(sock.close)
        return sock

    def read(self, source):
        url = f"rtsp://{self.HUB}:{self.port}/hdmi"
        return self.ask(self.connect(source), [f"DESCRIBE {url} RTSP/1.0", "CSeq: 1", "Accept: application/sdp"])

    def publish(self, source):
        """Announce a stream and, when that is accepted, start publishing it on a connection left open."""
        url = f"rtsp://{self.HUB}:{self.port}/hdmi"
        sock = self.connect(source)
        status = self.ask(sock, [f"ANNOUNCE {url} RTSP/1.0", "CSeq: 1", "Content-Type: application/sdp",
                                 f"Content-Length: {len(SDP)}"], SDP)
        if status != 200:
            return status
        self.assertEqual(self.ask(sock, [f"SETUP {url}/trackID=0 RTSP/1.0", "CSeq: 2",
                                         "Transport: RTP/AVP/TCP;unicast;interleaved=0-1;mode=record"]), 200)
        session = re.search(r"^Session: ([^;\r\n]+)", self.answer, re.MULTILINE)
        self.assertTrue(session, self.answer)
        return self.ask(sock, [f"RECORD {url} RTSP/1.0", "CSeq: 3", f"Session: {session.group(1)}"])

    def test_only_the_named_node_publishes_and_only_the_hub_reads(self):
        said = self.start(KVM_CAPTURE_NODE_IP=self.NODE)
        self.assertNotIn("WARNING", said())
        self.assertEqual(self.publish(self.HUB), 401)
        self.assertEqual(self.publish(self.STRANGER), 401)
        self.assertEqual(self.publish(self.NODE), 200)
        self.assertEqual(self.read(self.HUB), 200)
        self.assertEqual(self.read(self.STRANGER), 401)
        # Publishing does not let the capture node watch the console.
        self.assertEqual(self.read(self.NODE), 401)

    def test_with_no_node_named_anyone_publishes_but_still_only_the_hub_reads(self):
        said = self.start()
        self.assertIn("WARNING: KVM_CAPTURE_NODE_IP is not set", said())
        self.assertEqual(self.publish(self.STRANGER), 200)
        self.assertEqual(self.read(self.HUB), 200)
        self.assertEqual(self.read(self.STRANGER), 401)

    def test_an_address_mediamtx_cannot_read_stops_the_receiver(self):
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        env = {"PATH": os.environ["PATH"], "KVM_CAPTURE_MODE": "remote", "MTX_WEBRTC": "no",
               "MTX_RTSPADDRESS": f"{self.HUB}:0", "KVM_CAPTURE_NODE_IP": "capture-node.local"}
        result = subprocess.run(["bash", str(ROOT / "scripts" / "start_stream.sh")], env=env,
                                stdout=log, stderr=subprocess.STDOUT, timeout=30)
        log.seek(0)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unable to parse IP/CIDR 'capture-node.local'", log.read().decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
