"""Audit log reads from the tail and rotates at a size limit."""

import json
import os
import socket
from pathlib import Path
import sys
import tempfile
import time
import unittest

from server_fixture import ServerFixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-mcp"))
import console_audit  # noqa: E402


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



    def test_upload_chunks_do_not_bury_the_log(self):
        """An image is thousands of chunks: only the refused ones are recorded, and only so many."""
        with tempfile.TemporaryDirectory() as directory:
            server, log = self.start(directory)

            def start(size):
                status, _, body = server.request("/api/boot-images/upload/start", "POST",
                                                 {"filename": "big.img", "size": size})
                self.assertEqual(status, 201, body)
                return json.loads(body)["uploadId"]

            def chunk(upload, offset):
                return server.request(f"/api/boot-images/upload/chunk?uploadId={upload}&offset={offset}",
                                      "POST", b"abc")[0]

            def targets():
                return [json.loads(line)["target"] for line in log.read_text().splitlines()]

            upload = start(24)
            for offset in range(0, 24, 3):
                self.assertEqual(chunk(upload, offset), 200)
            self.assertEqual(server.request("/api/boot-images/upload/complete", "POST",
                                            {"uploadId": upload})[0], 201)
            self.assertEqual(targets(), ["/api/boot-images/upload/start", "/api/boot-images/upload/complete"])

            upload = start(6)
            self.assertEqual(chunk(upload, 3), 409)
            self.assertEqual(targets()[-1], "/api/boot-images/upload/chunk")
            for _ in range(20):
                self.assertEqual(chunk(upload, 3), 409)
            self.assertEqual(targets().count("/api/boot-images/upload/chunk"), 10)

    def test_hub_and_bmc_tool_records_reach_the_console_log(self):
        """console_audit.py posts kvm-hub's and kvm-mcp's audit entries to POST /api/audit/internal."""
        with tempfile.TemporaryDirectory() as directory:
            server, log = self.start(directory)
            token = server.root / "run" / "audit.token"
            saved = {key: os.environ.get(key) for key in ("KVM_AUDIT_TOKEN_PATH", "KVM_WEB_URL")}
            self.addCleanup(lambda: [os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
                                     for key, value in saved.items()])
            os.environ.update(KVM_AUDIT_TOKEN_PATH=str(token), KVM_WEB_URL=server.base)

            entry = {"tool": "mount_virtual_media", "actor": "console:bob\n", "ok": True,
                     "arguments": {"server": "x9-lab", "image": "smb://10.0.0.1/vmedia/a.iso"},
                     "result": {"inserted": True}}
            console_audit.forward(entry).join(10)
            console_audit.forward({"tool": "hub_token_add", "actor": "alice", "ok": False,
                                   "arguments": {"name": "laptop"}, "error": "x" * 5000}).join(10)
            self.assertIsNone(console_audit.forward({"tool": "routine_sweep", "actor": "routine", "ok": True}))
            records = [json.loads(line) for line in log.read_text().splitlines()]
            mount = next(r for r in records if r["action"] == "mount_virtual_media")
            self.assertEqual((mount["user"], mount["target"], mount["result"]), ("console:bob ", "x9-lab", "ok"))
            self.assertEqual(mount["meta"]["source"], "kvm-mcp")
            self.assertEqual(mount["meta"]["arguments"]["image"], "smb://10.0.0.1/vmedia/a.iso")
            token_add = next(r for r in records if r["action"] == "hub_token_add")
            self.assertEqual((token_add["target"], token_add["result"]), ("hub", "error"))
            self.assertEqual(token_add["meta"], {"truncated": True, "source": "kvm-mcp"})
            self.assertNotIn("routine_sweep", [r["action"] for r in records])

            os.environ["KVM_AUDIT_TOKEN_PATH"] = str(server.root / "missing.token")
            self.assertEqual(console_audit.send("kvm-hub", "x", "ok", "hub", {}), "no token (kvm-web not running?)")

    def test_a_dual_stack_listener_still_takes_internal_records_from_loopback_only(self):
        """kvm-web is built with IPv6 (MG_ENABLE_IPV6): LISTEN_ADDR=:: takes IPv4 clients as ::ffff:a.b.c.d,
        and loopback stays loopback in either form."""
        with tempfile.TemporaryDirectory() as directory:
            server, log = self.start(directory, LISTEN_ADDR="::")
            token = server.root / "run" / "audit.token"
            saved = {key: os.environ.get(key) for key in ("KVM_AUDIT_TOKEN_PATH", "KVM_WEB_URL")}
            self.addCleanup(lambda: [os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
                                     for key, value in saved.items()])
            os.environ["KVM_AUDIT_TOKEN_PATH"] = str(token)
            bases = [server.base]   # IPv4, arriving IPv4-mapped
            try:
                socket.create_connection(("::1", server.port), timeout=2).close()
                bases.append(f"http://[::1]:{server.port}")
            except OSError:
                pass   # no IPv6 loopback in this environment
            for index, base in enumerate(bases):
                os.environ["KVM_WEB_URL"] = base
                self.assertEqual(console_audit.send("kvm-hub", f"dual_stack_{index}", "ok", "hub", {}), "ok", base)
            actions = [json.loads(line)["action"] for line in log.read_text().splitlines()]
            self.assertEqual(actions, [f"dual_stack_{index}" for index in range(len(bases))])


if __name__ == "__main__":
    unittest.main()
