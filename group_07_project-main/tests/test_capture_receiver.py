"""Remote capture mode: who may publish the console video to the hub, and who may read it.

scripts/start_stream.sh requires a valid publisher allowlist before it hands it to MediaMTX for
the hdmi path, and config/mediamtx-remote.yml keeps readers to the hub itself. StartScriptTest runs
the script with a stand-in MediaMTX, so its launch/no-launch evidence runs anywhere. ReceiverTest
starts the bundled MediaMTX on loopback and asks it over RTSP from other loopback addresses, which
Linux answers on; bin/mediamtx is built for the Pi, so that real receiver accept/deny evidence is
a separate platform skip on a machine that cannot run it.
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
WEBCAM_CONFIG = ROOT / "config" / "mediamtx-webcam.yml"

STAND_IN = r"""#!/bin/bash
printf 'called\n' >> "${STAND_IN_INVOCATIONS:?}"
printf 'config=%s\npublishers=%s\n' "$1" "${MTX_PATHS_HDMI_PUBLISHIPS-unset}"
if [[ "${KVM_CAPTURE_MODE:-local}" == webcam ]]; then
    printf 'heartbeat=%s\nsnapshot=%s\npublish_url=%s\n' "$KVM_FRAME_HEARTBEAT" "$KVM_FRAME_SNAPSHOT" "$KVM_RTSP_PUBLISH_URL"
fi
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
        for folder in ("scripts", "config", "bin", "fakebin"):
            (self.tmp / folder).mkdir()
        shutil.copy(ROOT / "scripts" / "start_stream.sh", self.tmp / "scripts")
        shutil.copy(REMOTE_CONFIG, self.tmp / "config")
        shutil.copy(WEBCAM_CONFIG, self.tmp / "config")
        shutil.copy(ROOT / "config" / "mediamtx.yml", self.tmp / "config")
        stand_in = self.tmp / "bin" / "mediamtx"
        stand_in.write_text(STAND_IN)
        stand_in.chmod(0o755)
        self.invocations = self.tmp / "stand-in-invocations"

        # Local mode initializes the CSI bridge through sudo. Both are stand-ins here; the test is
        # only proving that the new remote allowlist validation did not change the local path.
        init_csi = self.tmp / "scripts" / "init_csi.sh"
        init_csi.write_text("#!/bin/bash\nexit 0\n")
        init_csi.chmod(0o755)
        sudo = self.tmp / "fakebin" / "sudo"
        sudo.write_text('#!/bin/bash\nexec "$@"\n')
        sudo.chmod(0o755)
        self.path = str(self.tmp / "fakebin") + os.pathsep + os.environ["PATH"]

    def invocation_count(self):
        if not self.invocations.exists():
            return 0
        return len(self.invocations.read_text().splitlines())

    def run_script(self, mode="remote", **settings):
        """Run start_stream.sh once; (completed process, stand-in output as a dict, invocation count)."""
        self.invocations.unlink(missing_ok=True)
        env = {"PATH": self.path, "STAND_IN_INVOCATIONS": str(self.invocations),
               "KVM_WEBCAM_AUDIO_HISTORY": str(self.tmp / "webcam_audio.json"), **settings}
        if mode is not None:
            env["KVM_CAPTURE_MODE"] = mode
        result = subprocess.run(["bash", str(self.tmp / "scripts" / "start_stream.sh")], env=env,
                                capture_output=True, text=True, timeout=30)
        said = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        return result, said, self.invocation_count()

    def start(self, **settings):
        """Run a valid remote mode start; (publishers, config, stderr, invocation count)."""
        result, said, count = self.run_script("remote", **settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(count, 1)
        return said["publishers"], Path(said["config"]), result.stderr, count

    def test_the_named_capture_node_is_the_only_publisher(self):
        publishers, config, stderr, count = self.start(KVM_CAPTURE_NODE_IP="192.168.50.2")
        self.assertEqual(publishers, "192.168.50.2")
        self.assertEqual(config.resolve(), (self.tmp / "config" / "mediamtx-remote.yml").resolve())
        self.assertEqual((stderr, count), ("", 1))

    def test_a_list_of_addresses_and_ranges_is_passed_without_its_spaces(self):
        publishers, _, stderr, count = self.start(
            KVM_CAPTURE_NODE_IP=" 192.168.50.2, fd00::2,\t10.0.0.0/24 ")
        self.assertEqual(publishers, "192.168.50.2,fd00::2,10.0.0.0/24")
        self.assertEqual((stderr, count), ("", 1))

    def test_an_unnamed_or_whitespace_capture_node_is_refused_before_launch(self):
        for label, settings in (("absent", {}),
                                ("empty", {"KVM_CAPTURE_NODE_IP": ""}),
                                ("whitespace", {"KVM_CAPTURE_NODE_IP": "  \t "})):
            with self.subTest(label=label):
                result, said, count = self.run_script("remote", **settings)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((count, said), (0, {}))
                self.assertIn("ERROR: remote capture requires a publisher allowlist", result.stderr)
                self.assertIn("KVM_CAPTURE_NODE_IP", result.stderr)
                self.assertIn("refusing to open port 8554", result.stderr)

    def test_a_malformed_capture_node_list_is_refused_before_launch(self):
        for value in ("capture-node.local", "192.168.50.2,", "192.168.50.300",
                      "10.0.0.0/33", "fd00::/129", "10.0.0.0/255.255.255.0", "fe80::1%end0"):
            with self.subTest(value=value):
                result, said, count = self.run_script("remote", KVM_CAPTURE_NODE_IP=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((count, said), (0, {}))
                self.assertIn("must be a comma-separated list of IP addresses or CIDR ranges", result.stderr)
                self.assertIn("refusing to start the remote receiver", result.stderr)

    def test_a_direct_mediamtx_allowlist_is_validated_and_the_documented_list_wins(self):
        publishers, _, stderr, count = self.start(MTX_PATHS_HDMI_PUBLISHIPS="10.0.0.9,fd00::9")
        self.assertEqual((publishers, stderr, count), ("10.0.0.9,fd00::9", "", 1))

        publishers, _, stderr, count = self.start(MTX_PATHS_HDMI_PUBLISHIPS="10.0.0.9",
                                                  KVM_CAPTURE_NODE_IP="192.168.50.2")
        self.assertEqual((publishers, stderr, count), ("192.168.50.2", "", 1))

        for override in ("capture-node.local", "10.0.0.9, fd00::9"):
            with self.subTest(override=override):
                result, said, count = self.run_script("remote", MTX_PATHS_HDMI_PUBLISHIPS=override)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((count, said), (0, {}))
                self.assertIn("MTX_PATHS_HDMI_PUBLISHIPS", result.stderr)

        publishers, _, stderr, count = self.start(MTX_PATHS_HDMI_PUBLISHIPS="capture-node.local",
                                                  KVM_CAPTURE_NODE_IP="192.168.50.2")
        self.assertEqual((publishers, stderr, count), ("192.168.50.2", "", 1))

    def test_local_mode_still_starts_without_a_remote_publisher_list(self):
        for mode in (None, "local"):
            with self.subTest(mode=mode):
                result, said, count = self.run_script(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(count, 1)
                self.assertEqual(said["publishers"], "unset")
                self.assertEqual(Path(said["config"]).resolve(), (self.tmp / "config" / "mediamtx.yml").resolve())
                self.assertEqual(result.stderr, "")

    def test_webcam_mode_keeps_console_stream_and_frames_separate(self):
        heartbeat = self.tmp / "last_frame"
        snapshot = self.tmp / "last_frame.jpg"
        heartbeat.touch()
        snapshot.write_bytes(b"old console frame")
        # A webcam does not use the HDMI-CSI bridge at all.
        (self.tmp / "scripts" / "init_csi.sh").unlink()
        result, said, count = self.run_script("webcam", KVM_FRAME_HEARTBEAT=str(heartbeat),
                                              KVM_FRAME_SNAPSHOT=str(snapshot),
                                              KVM_RTSP_PUBLISH_URL="rtsp://127.0.0.1:8554/hdmi")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(count, 1)
        self.assertEqual(Path(said["config"]), self.tmp / "config" / "mediamtx-webcam.yml")
        self.assertEqual(said["publish_url"], "rtsp://127.0.0.1:8554/webcam")
        self.assertEqual(said["heartbeat"], "/run/kvm/webcam_frame")
        self.assertEqual(said["snapshot"], "/run/kvm/webcam_frame.jpg")
        self.assertFalse(heartbeat.exists())
        self.assertFalse(snapshot.exists())
        self.assertRegex(WEBCAM_CONFIG.read_text(), r"(?m)^  webcam:$")
        self.assertNotRegex(WEBCAM_CONFIG.read_text(), r"(?m)^  hdmi:$")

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
        if not mediamtx_runs_here():
            raise unittest.SkipTest(
                "real receiver accept/deny evidence requires a machine that can run the Pi-built bin/mediamtx")
        if not other_loopback_addresses_answer():
            raise unittest.SkipTest("this system does not answer RTSP fixture connections from other loopback addresses")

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
        self.assertNotIn("ERROR", said())
        self.assertEqual(self.publish(self.HUB), 401)
        self.assertEqual(self.publish(self.STRANGER), 401)
        self.assertEqual(self.publish(self.NODE), 200)
        self.assertEqual(self.read(self.HUB), 200)
        self.assertEqual(self.read(self.STRANGER), 401)
        # Publishing does not let the capture node watch the console.
        self.assertEqual(self.read(self.NODE), 401)


if __name__ == "__main__":
    unittest.main()
