"""Audit log reads from the tail and rotates at a size limit."""

import json
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


SPARSE_PREFIX = 64 << 30


def record(index, action="pulse", pad=0):
    return json.dumps({"ts": f"2026-11-15T12:00:{index % 60:02d}Z", "request_id": str(index), "user": "lab",
                       "action": action, "target": "x" * pad, "via": "api", "result": "ok", "meta": {}},
                      separators=(",", ":"))  # compact, as kvm-web writes it


class AuditLogTest(unittest.TestCase):
    def start(self, directory, **env):
        log = Path(directory) / "actions.jsonl"
        server = ServerFixture(extra_env={"KVM_AUDIT_PATH": str(log), **env}).start()
        self.addCleanup(server.stop)
        return server, log

    def test_newest_entries_and_filters_come_from_the_end_of_a_large_log(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "actions.jsonl"
            # ~4 MB with lines that straddle the reader's 64 KiB blocks, a rare action
            # near the start, and a final line still being written (no newline).
            lines = [record(0, action="cmos_clear")]
            lines += [record(i, pad=(i * 37) % 900) for i in range(1, 8000)]
            # After a 64 GiB hole, which takes no disk: reading the whole file would take
            # many seconds (or all the memory), where reading from the end takes a few blocks.
            with log.open("wb") as out:
                out.seek(SPARSE_PREFIX)
                out.write(("\n" + "\n".join(lines) + "\n" + record(8000, action="power_cycle")).encode())
            server, _ = self.start(directory, KVM_AUDIT_MAX_BYTES="0")

            started = time.monotonic()
            status, _, body = server.request("/api/audit?limit=3")
            self.assertEqual(status, 200)
            self.assertEqual([entry["request_id"] for entry in json.loads(body)], ["8000", "7999", "7998"])
            self.assertLess(time.monotonic() - started, 5)

            status, _, body = server.request("/api/audit?limit=5&action=cmos_clear")
            self.assertEqual([entry["request_id"] for entry in json.loads(body)], ["0"])

            status, _, body = server.request("/api/audit?limit=500")
            ids = [int(entry["request_id"]) for entry in json.loads(body)]
            self.assertEqual(ids, list(range(8000, 7500, -1)))

    def test_empty_and_missing_logs_return_an_empty_list(self):
        with tempfile.TemporaryDirectory() as directory:
            server, log = self.start(directory)
            log.write_text("")
            self.assertEqual(json.loads(server.request("/api/audit?limit=1")[2]), [])
            log.write_text("\n\n")
            self.assertEqual(json.loads(server.request("/api/audit?limit=1")[2]), [])

    def test_log_rotates_once_it_passes_the_size_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "actions.jsonl"
            log.write_text("\n".join(record(i, pad=200) for i in range(20)) + "\n")
            server, _ = self.start(directory, KVM_AUDIT_MAX_BYTES="4096")
            before = log.read_text()
            self.assertGreater(len(before), 4096)
            server.request("/api/boot/select", "POST", {})  # any audited request
            previous = Path(str(log) + ".1")
            self.assertTrue(previous.exists())
            self.assertEqual(previous.read_text(), before)
            current = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(len(current), 1)
            self.assertEqual(current[0]["action"], "netboot_request")
            newest = json.loads(server.request("/api/audit?limit=1")[2])
            self.assertEqual(newest[0]["action"], "netboot_request")


if __name__ == "__main__":
    unittest.main()
