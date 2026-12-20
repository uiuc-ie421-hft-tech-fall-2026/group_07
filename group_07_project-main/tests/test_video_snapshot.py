"""The agent snapshot route serves only a recent still frame, and the remote
snapshot loop ties its heartbeat to completed frames.
"""

import os
import shutil
import subprocess
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


class VideoSnapshotTest(unittest.TestCase):
    def test_missing_fresh_stale_and_method(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "last_frame.jpg"
            server = ServerFixture(extra_env={"KVM_FRAME_SNAPSHOT": str(snapshot)}).start()
            self.addCleanup(server.stop)

            status, _, _ = server.request("/api/agent/snapshot")
            self.assertEqual(status, 503)

            snapshot.write_bytes(b"\xff\xd8test\xff\xd9")
            status, headers, body = server.request("/api/agent/snapshot")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(body, b"\xff\xd8test\xff\xd9")
            self.assertEqual(headers.get("Cache-Control"), "no-store")

            old = time.time() - 10
            os.utime(snapshot, (old, old))
            status, _, _ = server.request("/api/agent/snapshot")
            self.assertEqual(status, 503)
            status, _, _ = server.request("/api/agent/snapshot", "POST", {})
            self.assertEqual(status, 405)


STAND_IN_FFMPEG = r"""#!/bin/bash
# Stand-in for ffmpeg in remote_snapshot_loop.sh tests: copies complete frames the test drops
# into $STAND_IN_FRAMES, atomically (tmp + rename) the way ffmpeg -atomic_writing does, drops
# truncated input the way ffmpeg produces nothing for a frame it cannot finish decoding, and
# dies when the test drops EXIT. Frames are numbered so ordering is the test's, never timing's.
printf 'start %s
' $$ >> "${STAND_IN_INVOCATIONS:?}"
out="${@: -1}"
while true; do
    for trigger in "$STAND_IN_FRAMES"/*; do
        [[ -e "$trigger" ]] || continue
        name="$(basename "$trigger")"
        if [[ "$name" == EXIT ]]; then rm -f "$trigger"; exit 0; fi
        if head -c 9 "$trigger" | grep -q TRUNCATED; then
            rm -f "$trigger"   # a frame ffmpeg cannot finish: no output, no partial file
        else
            tmp="${out}.standin.tmp"
            cp "$trigger" "$tmp" && mv -T "$tmp" "$out"
            rm -f "$trigger"
        fi
    done
    sleep 0.2
done
"""


class SnapshotLoopTest(unittest.TestCase):
    """VID04: remote_snapshot_loop.sh ties the heartbeat to completed frames only.

    A complete frame advances snapshot and heartbeat together; a truncated one advances
    neither and never appears as a partial file; a producer exit clears the heartbeat while
    the loop restarts the producer; terminating the loop leaves no child writer behind.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        fakebin = self.tmp / "fakebin"
        fakebin.mkdir()
        stand_in = fakebin / "ffmpeg"
        stand_in.write_text(STAND_IN_FFMPEG)
        stand_in.chmod(0o755)
        self.frames = self.tmp / "frames"
        self.frames.mkdir()
        self.invocations = self.tmp / "invocations"
        self.snapshot = self.tmp / "run" / "last_frame.jpg"
        self.heartbeat = self.tmp / "run" / "last_frame"
        self.script = Path(__file__).resolve().parent.parent / "scripts" / "remote_snapshot_loop.sh"

    def start_loop(self):
        env = dict(os.environ)
        env.update({
            "PATH": str(self.tmp / "fakebin") + os.pathsep + os.environ["PATH"],
            "STAND_IN_FRAMES": str(self.frames),
            "STAND_IN_INVOCATIONS": str(self.invocations),
            "KVM_FRAME_SNAPSHOT": str(self.snapshot),
            "KVM_FRAME_HEARTBEAT": str(self.heartbeat),
        })
        process = subprocess.Popen(["bash", str(self.script)], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_loop, process)
        return process

    def stop_loop(self, process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def drop(self, name, payload):
        (self.frames / name).write_bytes(payload)

    def wait_for(self, predicate, timeout=8.0, message="condition"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.1)
        self.fail(f"{message} did not happen within {timeout}s")

    def child_pids(self):
        if not self.invocations.exists():
            return []
        return [int(line.split()[1]) for line in self.invocations.read_text().splitlines()]

    def alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def test_heartbeat_tracks_only_completed_frames_and_no_writer_survives(self):
        process = self.start_loop()
        frame_a = b"\xff\xd8complete-A\xff\d9"
        frame_c = b"\xff\xd8complete-C\xff\d9"

        self.wait_for(lambda: len(self.child_pids()) == 1, message="first producer start")
        self.assertFalse(self.heartbeat.exists(), "no frame yet: the heartbeat must not exist")
        self.assertFalse(self.snapshot.exists())

        # A complete frame: snapshot and heartbeat appear together.
        self.drop("01-a", frame_a)
        self.wait_for(lambda: self.heartbeat.exists(), message="heartbeat after frame A")
        self.assertEqual(self.snapshot.read_bytes(), frame_a)
        first_beat = self.heartbeat.stat().st_mtime

        # A truncated frame: ffmpeg finishes nothing, so neither digest nor heartbeat may move
        # and no partial file may ever be visible at the snapshot path.
        time.sleep(1.2)  # the loop's own poll cadence, so a touch would be visible
        self.drop("02-b", b"TRUNCATED-partial")
        time.sleep(2.5)
        self.assertEqual(self.snapshot.read_bytes(), frame_a, "a truncated frame must not replace A")
        self.assertEqual(self.heartbeat.stat().st_mtime, first_beat, "a truncated frame must not refresh the heartbeat")

        # A valid frame after the stall advances both.
        self.drop("03-c", frame_c)
        self.wait_for(lambda: self.snapshot.read_bytes() == frame_c, message="snapshot replaced by C")
        self.wait_for(lambda: self.heartbeat.stat().st_mtime > first_beat, message="heartbeat advanced by C")

        # The producer exits (a stalled publisher dying): the heartbeat is cleared so readers
        # stop serving, and the loop starts a new producer.
        self.drop("EXIT", b"")
        self.wait_for(lambda: not self.heartbeat.exists(), message="heartbeat cleared on producer exit")
        self.wait_for(lambda: len(self.child_pids()) == 2, message="producer restarted")
        self.assertTrue(self.snapshot.exists(), "the last image stays on disk; freshness is the heartbeat's job")

        # Terminating the loop leaves no child writer behind.
        first, second = self.child_pids()
        self.stop_loop(process)
        self.assertFalse(self.alive(second), "the restarted producer must not survive the loop")
        self.assertFalse(self.alive(first), "the exited producer is long gone")


if __name__ == "__main__":
    unittest.main()
