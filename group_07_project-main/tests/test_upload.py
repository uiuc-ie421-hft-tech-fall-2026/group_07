#!/usr/bin/env python3
"""Loopback checks for the production multipart upload handler (stdlib only).

Usage: python3 tests/test_upload.py --server build/tests/upload-server
       python3 tests/test_upload.py --server build/tests/upload-server --stress-mib 2048

The harness uses UPLOAD_IDLE_TIMEOUT_MS=2000 for the idle cleanup check.
All uploaded files and test subprocesses are cleaned up after each test.
"""

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest

from required import skip

SERVER_BINARY = None
SMALL_LIMIT_SERVER_BINARY = None
STRESS_MIB = 0
BLOCK = bytes(range(256)) * 256  # 64 KiB, includes NUL and non-ASCII bytes.
BOUNDARY = "----KvmUploadTestBoundary7MA4YWxk"
MAX_REQUEST = 10 * 1024**3 + 64 * 1024


def part_prefix(filename="image.iso", boundary=BOUNDARY, field="file"):
    filename = filename.replace("\\", "\\\\").replace('"', '\\"')
    return (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode("utf-8")


def part_suffix(boundary=BOUNDARY):
    return f"\r\n--{boundary}--\r\n".encode("ascii")


def wait_for(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def rss_kib(pid):
    output = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True)
    return int(output.strip())


class UploadServer:
    def __init__(self, directory, file_limit=None, auth=False, audit_path=None,
                 no_auth_hook=False, server_binary=None, write_delay_ms=0,
                 sync_delay_ms=0, io_marker=None, io_events=None):
        env = os.environ.copy()
        for key in ("UPLOAD_TEST_MAX_FILE_BYTES", "UPLOAD_TEST_AUTH", "UPLOAD_TEST_AUDIT_FILE",
                    "UPLOAD_TEST_NO_AUTH_HOOK", "UPLOAD_TEST_WRITE_DELAY_MS",
                    "UPLOAD_TEST_SYNC_DELAY_MS", "UPLOAD_TEST_IO_MARKER", "UPLOAD_TEST_IO_EVENTS"):
            env.pop(key, None)
        if file_limit is not None:
            env["UPLOAD_TEST_MAX_FILE_BYTES"] = str(file_limit)
        if auth:
            env["UPLOAD_TEST_AUTH"] = "1"
        if no_auth_hook:
            env["UPLOAD_TEST_NO_AUTH_HOOK"] = "1"
        if audit_path is not None:
            env["UPLOAD_TEST_AUDIT_FILE"] = str(audit_path)
        env["UPLOAD_TEST_WRITE_DELAY_MS"] = str(write_delay_ms)
        env["UPLOAD_TEST_SYNC_DELAY_MS"] = str(sync_delay_ms)
        if io_marker is not None:
            env["UPLOAD_TEST_IO_MARKER"] = str(io_marker)
        if io_events is not None:
            env["UPLOAD_TEST_IO_EVENTS"] = str(io_events)
        self.log = tempfile.TemporaryFile(mode="w+b")
        self.process = subprocess.Popen([str(server_binary or SERVER_BINARY), str(directory)],
                                        stdout=subprocess.PIPE, stderr=self.log, env=env)
        if not select.select([self.process.stdout], [], [], 5)[0]:
            self.close()
            raise RuntimeError("Upload test server did not start within 5 seconds")
        line = self.process.stdout.readline().decode("ascii").strip()
        if not line.startswith("PORT="):
            self.log.seek(0)
            errors = self.log.read().decode("utf-8", errors="replace")
            self.close()
            raise RuntimeError(f"Upload test server failed: {line!r} {errors}")
        self.port = int(line.removeprefix("PORT="))
        if self.port == 0:
            self.close()
            raise RuntimeError("Upload server did not report its bound port")

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.process.stdout.close()
        self.log.close()

    def connect(self):
        # Disk-delay tests deliberately exceed the server's 2 s client-idle
        # limit; allow host filesystem scheduling overhead before timing out.
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        connection.settimeout(10)
        return connection

    def headers(self, length=1, extra=(), content_type=True, boundary=BOUNDARY):
        headers = ["POST /api/upload HTTP/1.1", f"Host: 127.0.0.1:{self.port}"]
        if content_type:
            headers.append(f"Content-Type: multipart/form-data; boundary={boundary}")
        if length is not None:
            headers.append(f"Content-Length: {length}")
        headers.extend(extra)
        return ("\r\n".join(headers) + "\r\n\r\n").encode("ascii")

    def start(self, filename, size, extra=(), boundary=BOUNDARY):
        prefix = part_prefix(filename, boundary)
        length = len(prefix) + size + len(part_suffix(boundary))
        return self.headers(length, extra, boundary=boundary) + prefix

    @staticmethod
    def response(connection):
        response = http.client.HTTPResponse(connection)
        response.begin()
        result = response.status, dict(response.getheaders()), response.read()
        response.close()
        return result

    def request(self, headers, chunks=()):
        with self.connect() as connection:
            connection.sendall(headers)
            try:
                for chunk in chunks:
                    connection.sendall(chunk)
            except (BrokenPipeError, ConnectionResetError):
                # Early errors may be sent while the client is still uploading.
                pass
            return self.response(connection)

    def upload(self, filename, body, extra=(), boundary=BOUNDARY):
        return self.request(self.start(filename, len(body), extra, boundary),
                            [body, part_suffix(boundary)])

    def multipart(self, body, extra=(), boundary=BOUNDARY):
        return self.request(self.headers(len(body), extra, boundary=boundary), [body])


class ControlSocket:
    """Small WebSocket echo client; no HID hardware or application auth implied."""

    def __init__(self, server):
        self.connection = server.connect()
        self.connection.sendall(
            b"GET /control HTTP/1.1\r\nHost: localhost\r\n"
            b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            b"Sec-WebSocket-Version: 13\r\n\r\n")
        response = bytearray()
        while not response.endswith(b"\r\n\r\n"):
            byte = self.connection.recv(1)
            if not byte:
                raise RuntimeError("WebSocket upgrade closed before response")
            response.extend(byte)
        if not response.startswith(b"HTTP/1.1 101 "):
            raise RuntimeError(f"WebSocket upgrade failed: {response!r}")

    def close(self):
        self.connection.close()

    def read_exactly(self, size):
        result = bytearray()
        while len(result) < size:
            piece = self.connection.recv(size - len(result))
            if not piece:
                raise RuntimeError("WebSocket closed before echo")
            result.extend(piece)
        return bytes(result)

    def echo(self, payload=b"control-latency-probe"):
        assert len(payload) < 126
        mask = b"\x12\x34\x56\x78"
        self.connection.sendall(bytes([0x81, 0x80 | len(payload)]) + mask +
                                bytes(byte ^ mask[index % 4]
                                      for index, byte in enumerate(payload)))
        header = self.read_exactly(2)
        if header != bytes([0x81, len(payload)]):
            raise RuntimeError(f"Unexpected WebSocket echo frame: {header!r}")
        return self.read_exactly(len(payload))


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kvm-upload-test-")
        self.root = Path(self.temp.name)
        self.directory = self.root / "uploads"
        self.directory.mkdir()
        self.audit_path = self.root / "audit.jsonl"
        self.server = UploadServer(self.directory)

    def tearDown(self):
        self.server.close()
        self.temp.cleanup()

    def restart(self, **kwargs):
        self.server.close()
        self.server = UploadServer(self.directory, **kwargs)

    def assert_success(self, response, filename, size):
        status, headers, body = response
        self.assertEqual(status, 200, body)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["filename"], filename)
        self.assertEqual(payload["size"], size)

    def assert_error(self, response, expected):
        status, _, body = response
        self.assertIn(status, expected if isinstance(expected, tuple) else (expected,), body)
        payload = json.loads(body)
        self.assertEqual(payload["status"], "error")
        self.assertTrue(payload["message"])

    def assert_no_files(self):
        self.assertTrue(wait_for(lambda: not list(self.directory.iterdir())),
                        list(self.directory.iterdir()))

    def audit_events(self):
        if not self.audit_path.exists():
            return []
        return [json.loads(line) for line in self.audit_path.read_text().splitlines()]

    def assert_continue(self, connection):
        interim = b""
        while not interim.endswith(b"\r\n\r\n"):
            piece = connection.recv(1)
            self.assertTrue(piece, interim)
            interim += piece
        self.assertTrue(interim.startswith(b"HTTP/1.1 100 "), interim)

    def test_binary_checksum_and_filename_with_spaces(self):
        filename = "Installer 2026-10_16.IMG"
        body = BLOCK * 128 + b"\x00tail\xff"
        self.assert_success(self.server.upload(filename, body), filename, len(body))
        self.assertEqual(file_sha256(self.directory / filename), hashlib.sha256(body).hexdigest())
        self.assertEqual(list(self.directory.iterdir()), [self.directory / filename])

    def test_quoted_filename_is_escaped_in_success_reply(self):
        filename = 'Disk "A" (1).iso'
        self.assert_success(self.server.upload(filename, b"payload"), filename, 7)
        self.assertEqual((self.directory / filename).read_bytes(), b"payload")

    def test_fragmented_http_headers_and_multipart_body(self):
        filename = "fragmented.iso"
        data = BLOCK[:1027]
        body = part_prefix(filename) + data + part_suffix()
        with self.server.connect() as connection:
            headers = self.server.headers(len(body))
            for offset in range(0, len(headers), 7):
                connection.sendall(headers[offset:offset + 7])
                time.sleep(0.001)
            # Single-byte delivery covers every split in part headers/delimiters.
            for byte in body:
                connection.sendall(bytes([byte]))
                time.sleep(0.001)
            self.assert_success(self.server.response(connection), filename, len(data))
        self.assertEqual((self.directory / filename).read_bytes(), data)

    def test_boundary_lookalikes_in_binary_payload_are_preserved(self):
        marker = b"\r\n--" + BOUNDARY.encode()
        body = (BLOCK + marker + b"X" + marker + b"-X" + marker + b"\rX" +
                marker[:-1] + b"X" + marker + b"--X" + BLOCK + b"\r\n")
        self.assert_success(self.server.upload("lookalikes.iso", body), "lookalikes.iso", len(body))
        self.assertEqual((self.directory / "lookalikes.iso").read_bytes(), body)

    def test_quoted_boundary_is_accepted(self):
        data = b"quoted boundary payload"
        body = part_prefix("quoted.iso") + data + part_suffix()
        self.assert_success(self.server.request(self.server.headers(
            len(body), content_type=False,
            extra=[f'Content-Type: multipart/form-data; boundary="{BOUNDARY}"']), [body]),
            "quoted.iso", len(data))

    def test_closing_boundary_without_final_crlf_is_accepted(self):
        data = b"payload"
        body = part_prefix("no-crlf.iso") + data + part_suffix()[:-2]
        self.assert_success(self.server.multipart(body), "no-crlf.iso", len(data))
        self.assertEqual((self.directory / "no-crlf.iso").read_bytes(), data)

    def test_partial_upload_is_hidden_then_disconnection_cleans_up(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.start("incomplete.iso", len(BLOCK) * 8) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertFalse((self.directory / "incomplete.iso").exists())
            self.assertTrue(all(path.name.startswith(".") for path in self.directory.iterdir()))
        self.assert_no_files()

    def test_publication_requires_complete_closing_delimiter(self):
        filename = "completed.img"
        with self.server.connect() as connection:
            connection.sendall(self.server.start(filename, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertFalse((self.directory / filename).exists())
            connection.sendall(BLOCK)
            time.sleep(0.05)
            self.assertFalse((self.directory / filename).exists())
            connection.sendall(part_suffix()[:-1])
            time.sleep(0.05)
            self.assertFalse((self.directory / filename).exists())
            connection.sendall(part_suffix()[-1:])
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)
        self.assertEqual(len(list(self.directory.iterdir())), 1)

    def test_empty_missing_and_oversize_lengths_rejected_before_body(self):
        for length, status in [(0, 400), (None, 411), (MAX_REQUEST + 1, 413)]:
            with self.subTest(length=length):
                self.assert_error(self.server.request(self.server.headers(length=length)), status)
                self.assert_no_files()

    def test_empty_file_is_rejected(self):
        self.assert_error(self.server.upload("empty.iso", b""), 400)
        self.assert_no_files()

    def test_unsafe_filenames_and_extensions(self):
        for filename in ["", "../escape.iso", "sub/file.iso", "sub\\file.iso", ".hidden.iso",
                         "two..dots.iso", "quote'file.iso", "semi;colon.iso", "newline\n.iso",
                         "nul\x00.iso", "image.txt", "missing-extension", "a" * 252 + ".iso"]:
            with self.subTest(filename=filename):
                self.assert_error(self.server.upload(filename, b"x"), 400)
                self.assert_no_files()

    def test_duplicate_length_transfer_encoding_and_content_type(self):
        cases = [
            (self.server.headers(extra=["Content-Length: 1"]), 400),
            (self.server.headers(extra=["Content-Length: 2"]), 400),
            (self.server.headers(extra=["Transfer-Encoding: chunked"]), 400),
            (self.server.headers(extra=["Transfer-Encoding: identity"]), 400),
            (self.server.headers(content_type=False), 415),
            (self.server.headers(content_type=False, extra=["Content-Type: application/octet-stream"]), 415),
            (self.server.headers(extra=[f"Content-Type: multipart/form-data; boundary={BOUNDARY}"]), 415),
        ]
        for headers, status in cases:
            with self.subTest(headers=headers):
                self.assert_error(self.server.request(headers), status)
                self.assert_no_files()

    def test_missing_malformed_and_oversized_boundary(self):
        for content_type in ["multipart/form-data", "multipart/form-data; boundary=",
                             'multipart/form-data; boundary="unterminated',
                             "multipart/form-data; boundary=" + "x" * 71,
                             "multipart/form-data; boundary=x; boundary=y"]:
            with self.subTest(content_type=content_type):
                self.assert_error(self.server.request(self.server.headers(
                    content_type=False, extra=["Content-Type: " + content_type])), (400, 415))
                self.assert_no_files()

    def test_wrong_method_and_unsupported_expectation(self):
        self.assert_error(self.server.request(self.server.headers().replace(b"POST ", b"PUT ", 1)), 405)
        self.assert_error(self.server.request(self.server.headers(extra=["Expect: unsupported"])), 417)
        self.assert_no_files()

    def test_body_exceeding_declared_length_in_same_packet_is_rejected(self):
        body = part_prefix("extra.iso") + b"xy" + part_suffix()
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(len(body) - 1) + body)
            self.assert_error(self.server.response(connection), 400)
        self.assert_no_files()

    def test_malformed_content_lengths_never_create_files(self):
        # Mongoose may reject framing before dispatching HTTP headers.
        for length in ["-1", "+1", "1x", "1, 1", "18446744073709551616"]:
            with self.subTest(length=length):
                try:
                    status, _, _ = self.server.request(self.server.headers(length=length))
                except (http.client.RemoteDisconnected, ConnectionResetError):
                    pass
                else:
                    self.assertGreaterEqual(status, 400)
                    self.assertLess(status, 500)
                self.assert_no_files()

    def test_missing_and_truncated_closing_delimiter(self):
        for suffix in [b"", b"\r\n--", part_suffix()[:-4], part_suffix()[:-1]]:
            with self.subTest(suffix=suffix):
                body = part_prefix("truncated.iso") + BLOCK + suffix
                self.assert_error(self.server.multipart(body), 400)
                self.assert_no_files()

    def test_additional_parts_and_trailing_junk_are_rejected(self):
        bodies = [
            part_prefix("extra.iso") + b"first" + b"\r\n" + part_prefix("second.iso") + b"second" + part_suffix(),
            part_prefix("extra.iso") + b"first" + part_suffix() + b"junk",
        ]
        for body in bodies:
            with self.subTest(body=body[:80]):
                self.assert_error(self.server.multipart(body), 400)
                self.assert_no_files()

    def test_malformed_part_headers_and_wrong_field_are_rejected(self):
        opening = f"--{BOUNDARY}\r\n".encode()
        for headers in [
            b'Content-Disposition: form-data; name="wrong"; filename="image.iso"',
            b'Content-Disposition: form-data; name="file"',
            b'Content-Disposition: form-data; filename="image.iso"',
            b'Content-Disposition: attachment; name="file"; filename="image.iso"',
            b'Content-Disposition: form-data; name="file"; filename="image.iso"; filename="other.iso"',
            b'Content-Disposition: form-data; name="file"; filename="image.iso"\r\nContent-Disposition: form-data; name="file"; filename="other.iso"',
            b'Content-Disposition form-data; name="file"; filename="image.iso"',
            b'Content-Type: application/octet-stream',
        ]:
            with self.subTest(headers=headers):
                self.assert_error(self.server.multipart(opening + headers + b"\r\n\r\nx" + part_suffix()), 400)
                self.assert_no_files()

    def test_oversized_http_and_part_headers_are_rejected(self):
        self.assert_error(self.server.request(self.server.headers(extra=["X-Padding: " + "x" * 9000])), 431)
        prefix = part_prefix("large-header.iso").replace(b"\r\n\r\n", b"\r\nX-Padding: " + b"x" * 9000 + b"\r\n\r\n")
        self.assert_error(self.server.multipart(prefix + b"x" + part_suffix()), (400, 431))
        self.assert_no_files()

    def test_maximum_part_headers_accept_split_terminator(self):
        filename = "max-headers.iso"
        opening = f"--{BOUNDARY}\r\n".encode()
        fields = (f'Content-Disposition: form-data; name="file"; filename="{filename}"'
                  '\r\nX-Padding: ').encode()
        fields += b"x" * (8192 - len(fields))
        ending = b"\r\n\r\n"
        length = len(opening) + len(fields) + len(ending) + 1 + len(part_suffix())
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(length) + opening + fields)
            # The terminator is framing, not part of the 8192-byte header cap.
            # Wait between bytes so each incomplete terminator reaches a read.
            for byte in ending[:-1]:
                connection.sendall(bytes([byte]))
                self.assertFalse(select.select([connection], [], [], 0.03)[0],
                                 "Valid maximum-sized headers were rejected before their terminator")
            connection.sendall(ending[-1:] + b"x" + part_suffix())
            self.assert_success(self.server.response(connection), filename, 1)
        self.assertEqual((self.directory / filename).read_bytes(), b"x")

    def test_full_http_header_table_cannot_hide_framing_headers(self):
        # Mongoose retains only 30 headers. Keep one empty slot to prove that
        # header_count sees every header before accepting request framing.
        padding = [f"X-Padding-{index}: x" for index in range(27)]
        self.assert_success(self.server.upload("29-headers.iso", b"x", extra=padding[:-1]),
                            "29-headers.iso", 1)
        self.assertEqual((self.directory / "29-headers.iso").read_bytes(), b"x")
        (self.directory / "29-headers.iso").unlink()
        for hidden in (None, "Content-Length: 1", "Transfer-Encoding: chunked"):
            with self.subTest(hidden=hidden):
                extra = padding + ([hidden] if hidden else [])
                self.assert_error(self.server.upload("hidden-framing.iso", b"x", extra=extra), 431)
                self.assert_no_files()

    def test_existing_target_is_never_overwritten(self):
        target = self.directory / "existing.iso"
        target.write_bytes(b"original contents")
        self.assert_error(self.server.upload(target.name, BLOCK), 409)
        self.assertEqual(target.read_bytes(), b"original contents")
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_existing_symlink_is_never_followed_or_overwritten(self):
        source = self.directory / "source.txt"
        source.write_bytes(b"protected")
        target = self.directory / "link.iso"
        target.symlink_to(source)
        self.assert_error(self.server.upload(target.name, b"x"), 409)
        self.assertTrue(target.is_symlink())
        self.assertEqual(source.read_bytes(), b"protected")
        self.assertEqual(set(self.directory.iterdir()), {source, target})

    def test_target_created_during_upload_is_never_overwritten(self):
        target = self.directory / "race.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.start(target.name, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            target.write_bytes(b"another writer won")
            connection.sendall(BLOCK + part_suffix())
            self.assert_error(self.server.response(connection), 409)
        self.assertEqual(target.read_bytes(), b"another writer won")
        self.assertTrue(wait_for(lambda: list(self.directory.iterdir()) == [target]))

    def test_simultaneous_uploads(self):
        def upload(index):
            filename = f"parallel-{index}.iso"
            body = bytes([index]) * (2 * 1024 * 1024)
            self.assert_success(self.server.upload(filename, body), filename, len(body))
            self.assertEqual(file_sha256(self.directory / filename), hashlib.sha256(body).hexdigest())
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(upload, range(4)))
        self.assertEqual(len(list(self.directory.iterdir())), 4)

    def test_simultaneous_uploads_with_same_name_publish_one_complete_file(self):
        filename = "collision.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.start(filename, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: len(list(self.directory.iterdir())) == 1))
            self.assert_error(self.server.upload(filename, BLOCK), 409)
            connection.sendall(BLOCK + part_suffix())
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)
        self.assertEqual(len(list(self.directory.iterdir())), 1)

    def test_upload_concurrency_limit_releases_on_disconnect(self):
        connections = []
        try:
            for index in range(4):
                connection = self.server.connect()
                connections.append(connection)
                connection.sendall(self.server.start(f"waiting-{index}.iso", 1024) + b"x")
            self.assertTrue(wait_for(lambda: len(list(self.directory.iterdir())) == 4))
            self.assert_error(self.server.request(self.server.start("overflow.iso", 1)), 503)
        finally:
            for connection in connections:
                connection.close()
        self.assert_no_files()
        self.assert_success(self.server.upload("retry.iso", b"x"), "retry.iso", 1)

    def test_expect_continue_after_http_validation(self):
        body = part_prefix("continue.iso") + BLOCK + part_suffix()
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(len(body), extra=["Expect: 100-continue"]))
            self.assert_continue(connection)
            self.assert_no_files()
            connection.sendall(body)
            self.assert_success(self.server.response(connection), "continue.iso", len(BLOCK))
        self.assert_error(self.server.request(self.server.headers(
            MAX_REQUEST + 1, extra=["Expect: 100-continue"])), 413)

    def test_exact_request_size_limit_is_accepted_without_large_allocation(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(MAX_REQUEST, extra=["Expect: 100-continue"]))
            self.assert_continue(connection)
            self.assert_no_files()
        self.assert_no_files()

    def test_file_size_limit_excludes_multipart_envelope(self):
        if SMALL_LIMIT_SERVER_BINARY is None:
            skip(self, "Use --small-limit-server compiled with UPLOAD_MAX_FILE_BYTES=4096")
        self.restart(server_binary=SMALL_LIMIT_SERVER_BINARY)
        # Both requests fit beneath the 4096-byte file cap plus 64 KiB framing
        # allowance. Only the image bytes determine which one must be rejected.
        self.assert_error(self.server.upload("oversize.iso", BLOCK[:4097]), 413)
        self.assert_no_files()
        self.assert_success(self.server.upload("maximum.iso", BLOCK[:4096]), "maximum.iso", 4096)
        self.assertEqual((self.directory / "maximum.iso").read_bytes(), BLOCK[:4096])

    def test_upload_after_pipelined_nonupload_request(self):
        with self.server.connect() as connection:
            class UnbufferedSocket:
                def makefile(self, mode):
                    return connection.makefile(mode, buffering=0)
            connection.sendall(b"GET /not-found HTTP/1.1\r\nHost: localhost\r\n\r\n" +
                               self.server.start("pipelined.iso", len(BLOCK)) + BLOCK + part_suffix())
            self.assertEqual(self.server.response(UnbufferedSocket())[0], 404)
            self.assert_success(self.server.response(UnbufferedSocket()), "pipelined.iso", len(BLOCK))
        self.assertEqual((self.directory / "pipelined.iso").read_bytes(), BLOCK)

    def test_graceful_server_shutdown_cleans_partial_upload(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.start("shutdown.iso", len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.server.close()
        self.assert_no_files()

    def test_restart_after_sigkill_cleans_partial_upload_and_preserves_completed_image(self):
        completed = self.directory / "completed-before-crash.iso"
        self.assert_success(self.server.upload(completed.name, BLOCK), completed.name, len(BLOCK))
        with self.server.connect() as connection:
            connection.sendall(self.server.start("crashed.iso", len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: any(
                path.name.startswith(".upload-") and path.stat().st_size > 0
                for path in self.directory.iterdir())))
            partials = set(self.directory.iterdir()) - {completed}
            self.assertEqual(len(partials), 1)
            # SIGKILL bypasses all graceful shutdown and connection destructors.
            self.server.process.kill()
            self.server.process.wait(timeout=5)
            self.assertEqual(set(self.directory.iterdir()), partials | {completed})
        self.restart()
        self.assertEqual(set(self.directory.iterdir()), {completed})
        self.assertEqual(completed.read_bytes(), BLOCK)
        self.assert_success(self.server.upload("after-crash.img", BLOCK), "after-crash.img", len(BLOCK))
        self.assertEqual((self.directory / "after-crash.img").read_bytes(), BLOCK)

    def test_startup_cleanup_preserves_lookalikes_symlinks_and_nonregular_files(self):
        self.server.close()
        # Only this application's exact mkstemp names are eligible for recovery.
        stale = {self.directory / name for name in (
            ".upload-aB019z", ".upload-000000", ".upload-ZZZZZZ")}
        for path in stale:
            path.write_bytes(b"abandoned upload")
        lookalikes = {self.directory / name for name in (
            "completed.iso", ".upload-", ".upload-abc12", ".upload-abc1234",
            ".upload-abc_12", ".upload-abc-12", ".upload-abcdeé",
            ".upload-Abc123.iso", ".uploads-Abc123")}
        for path in lookalikes:
            path.write_bytes(b"preserve this file")

        outside = self.root / "outside.iso"
        outside.write_bytes(b"symlink target must survive")
        symlink = self.directory / ".upload-LINK12"
        symlink.symlink_to(outside)
        dangling = self.directory / ".upload-DANGLE"
        dangling.symlink_to(self.root / "does-not-exist.iso")
        nested = self.directory / ".upload-DIR123"
        nested.mkdir()
        nested_file = nested / ".upload-Abc123"
        nested_file.write_bytes(b"do not descend into directories")
        fifo = self.directory / ".upload-FIFO12"
        os.mkfifo(fifo)
        preserved = lookalikes | {symlink, dangling, nested, fifo}

        self.server = UploadServer(self.directory)
        self.assertEqual(set(self.directory.iterdir()), preserved)
        for path in lookalikes:
            self.assertEqual(path.read_bytes(), b"preserve this file")
        self.assertTrue(symlink.is_symlink())
        self.assertTrue(dangling.is_symlink())
        self.assertEqual(outside.read_bytes(), b"symlink target must survive")
        self.assertEqual(nested_file.read_bytes(), b"do not descend into directories")
        self.assert_success(self.server.upload("after-cleanup.iso", b"x"), "after-cleanup.iso", 1)

    def test_second_server_cannot_cleanup_an_active_upload(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.start("active.iso", len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: any(
                path.name.startswith(".upload-") and path.stat().st_size > 0
                for path in self.directory.iterdir())))
            partials = set(self.directory.iterdir())
            self.assertEqual(len(partials), 1)
            with self.assertRaisesRegex(RuntimeError, r"(?i)lock|in use"):
                other = UploadServer(self.directory)
                # If startup unexpectedly succeeds, avoid leaking its process.
                other.close()
            self.assertEqual(set(self.directory.iterdir()), partials)
            connection.sendall(BLOCK + part_suffix())
            self.assert_success(self.server.response(connection), "active.iso", len(BLOCK) * 2)
        self.assertEqual((self.directory / "active.iso").read_bytes(), BLOCK * 2)
        self.assertEqual(set(self.directory.iterdir()), {self.directory / "active.iso"})

    def test_separate_upload_directories_can_run_concurrently(self):
        other_directory = self.root / "other-uploads"
        other_directory.mkdir()
        other = UploadServer(other_directory)
        try:
            self.assert_success(other.upload("other.iso", BLOCK), "other.iso", len(BLOCK))
            self.assert_success(self.server.upload("primary.iso", BLOCK), "primary.iso", len(BLOCK))
            self.assertEqual((other_directory / "other.iso").read_bytes(), BLOCK)
            self.assertEqual((self.directory / "primary.iso").read_bytes(), BLOCK)
        finally:
            other.close()

    def test_failed_disk_write_removes_partial_file(self):
        self.restart(file_limit=4096)
        self.assert_error(self.server.upload("disk-full.iso", BLOCK), (500, 507))
        self.assert_no_files()
        self.assert_success(self.server.upload("small.iso", b"x"), "small.iso", 1)

    def test_idle_upload_timeout_cleans_up(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.start("idle.iso", 1024) + b"x")
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assert_error(self.server.response(connection), 408)
        self.assert_no_files()

    def test_auth_denial_precedes_continue_and_file_creation(self):
        self.restart(auth=True, audit_path=self.audit_path)
        for cookie in (None, "test_session=wrong"):
            with self.subTest(cookie=cookie):
                extra = ["Expect: 100-continue"]
                if cookie:
                    extra.append("Cookie: " + cookie)
                with self.server.connect() as connection:
                    connection.sendall(self.server.headers(1024, extra=extra))
                    # Inspect the wire directly: HTTPResponse skips interim 100s.
                    status_line = connection.makefile("rb", buffering=0).readline()
                    self.assertTrue(status_line.startswith(b"HTTP/1.1 401 "), status_line)
                self.assert_no_files()
        self.assertFalse(any(event["result"] == "ok" for event in self.audit_events()))

    def test_missing_authorization_hook_denies_upload(self):
        self.restart(no_auth_hook=True)
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(1024, extra=[
                "Expect: 100-continue", "Cookie: test_session=allowed"]))
            with connection.makefile("rb", buffering=0) as stream:
                status_line = stream.readline()
            self.assertTrue(status_line.startswith(b"HTTP/1.1 401 "), status_line)
        self.assert_no_files()

    def test_authorized_upload_audited_only_after_publication(self):
        self.restart(auth=True, audit_path=self.audit_path)
        filename = "audited.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.start(filename, len(BLOCK) * 2,
                               extra=["Cookie: test_session=allowed"]) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertEqual(self.audit_events(), [])
            connection.sendall(BLOCK + part_suffix())
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertTrue(wait_for(lambda: len(self.audit_events()) == 1))
        event = self.audit_events()[0]
        self.assertEqual(event, {"user": "test-user", "filename": filename,
                                 "result": "ok", "published": True})

    def test_interrupted_and_failed_upload_audits_preserve_actor(self):
        self.restart(auth=True, audit_path=self.audit_path, file_limit=4096)
        with self.server.connect() as connection:
            connection.sendall(self.server.start("interrupted.iso", 1024,
                               extra=["Cookie: test_session=allowed"]) + b"x")
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
        self.assert_no_files()
        self.assert_error(self.server.upload("failed.iso", BLOCK,
                          extra=["Cookie: test_session=allowed"]), (500, 507))
        self.assert_no_files()
        self.assertTrue(wait_for(lambda: len(self.audit_events()) == 2))
        self.assertEqual(self.audit_events(), [
            {"user": "test-user", "filename": "interrupted.iso", "result": "error", "published": False},
            {"user": "test-user", "filename": "failed.iso", "result": "error", "published": False},
        ])

    def check_control_responsiveness(self, syncing):
        marker = self.root / "io-marker"
        self.restart(write_delay_ms=0 if syncing else 750,
                     sync_delay_ms=750 if syncing else 0, io_marker=marker)
        control = ControlSocket(self.server)
        filename = "slow-sync.iso" if syncing else "slow-write.iso"
        payload = BLOCK[:1024]
        def health_probe():
            start = time.monotonic()
            status, _, body = self.server.request(
                b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual((status, body), (200, b"ok\n"))
            return time.monotonic() - start
        def control_probe():
            start = time.monotonic()
            self.assertEqual(control.echo(), b"control-latency-probe")
            return time.monotonic() - start
        try:
            with self.server.connect() as connection:
                connection.sendall(self.server.start(filename, len(payload)) +
                                   payload + part_suffix())
                self.assertTrue(wait_for(marker.exists), "Slow I/O hook was never reached")
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    health = pool.submit(health_probe)
                    websocket = pool.submit(control_probe)
                    health_seconds, websocket_seconds = health.result(), websocket.result()
                # The hook removes the marker once its 750 ms are up: both answered before that.
                io_pending = marker.exists()
                self.assert_success(self.server.response(connection), filename, len(payload))
            operation = "fsync" if syncing else "write"
            print(f"\n  During 750 ms {operation}: HTTP {health_seconds * 1000:.1f} ms, "
                  f"WebSocket echo {websocket_seconds * 1000:.1f} ms", flush=True)
            self.assertTrue(io_pending, "Slow disk I/O blocked HTTP or WebSocket handling")
            self.assertEqual((self.directory / filename).read_bytes(), payload)
        finally:
            control.close()

    def test_http_and_websocket_remain_responsive_during_slow_write(self):
        self.check_control_responsiveness(syncing=False)

    def test_http_and_websocket_remain_responsive_during_slow_sync(self):
        self.check_control_responsiveness(syncing=True)

    def test_slow_disk_applies_backpressure_with_bounded_memory(self):
        marker = self.root / "io-marker"
        self.restart(write_delay_ms=10, io_marker=marker)
        filename = "backpressure.iso"
        size = 32 * 1024 * 1024
        baseline = rss_kib(self.server.process.pid)
        peak = baseline
        request_sent = threading.Event()
        def send_upload():
            digest = hashlib.sha256()
            with self.server.connect() as connection:
                connection.sendall(self.server.start(filename, size))
                for _ in range(size // len(BLOCK)):
                    connection.sendall(BLOCK)
                    digest.update(BLOCK)
                connection.sendall(part_suffix())
                request_sent.set()
                return self.server.response(connection), digest.hexdigest()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(send_upload)
            self.assertTrue(wait_for(marker.exists), "Slow writer never started")
            # 32 MiB cannot be swallowed into a growing work queue while its
            # consumer is deliberately slow. A bounded queue must stall sender.
            time.sleep(0.15)
            self.assertFalse(request_sent.is_set(), "Slow disk did not apply sender backpressure")
            deadline = time.monotonic() + 25
            while not pending.done() and time.monotonic() < deadline:
                peak = max(peak, rss_kib(self.server.process.pid))
                time.sleep(0.025)
            response, checksum = pending.result(timeout=5)
        peak = max(peak, rss_kib(self.server.process.pid))
        self.assert_success(response, filename, size)
        self.assertEqual(file_sha256(self.directory / filename), checksum)
        self.assertLess(peak - baseline, 16 * 1024,
                        f"Slow-disk queue grew RSS by {(peak - baseline) / 1024:.1f} MiB")
        print(f"\n  Slow-disk 32 MiB upload; server RSS baseline {baseline / 1024:.1f} MiB, "
              f"peak {peak / 1024:.1f} MiB", flush=True)

    def test_disconnect_during_slow_io_cleans_up_without_blocking_event_loop(self):
        for syncing in (False, True):
            with self.subTest(operation="fsync" if syncing else "write"):
                marker = self.root / "io-marker"
                self.restart(write_delay_ms=0 if syncing else 750,
                             sync_delay_ms=750 if syncing else 0,
                             io_marker=marker, audit_path=self.audit_path)
                self.audit_path.unlink(missing_ok=True)
                filename = "cancelled-sync.iso" if syncing else "cancelled-write.iso"
                with self.server.connect() as connection:
                    connection.sendall(self.server.start(filename, 1024 if syncing else 2048) +
                                       BLOCK[:1024] + (part_suffix() if syncing else b""))
                    self.assertTrue(wait_for(marker.exists), "Slow I/O hook was never reached")
                status, _, body = self.server.request(
                    b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
                self.assertEqual((status, body), (200, b"ok\n"))
                # The hook removes the marker once its 750 ms are up: /health answered before that.
                self.assertTrue(marker.exists(), "Cancelling an upload blocked the event loop")
                self.assertTrue(wait_for(lambda: not marker.exists()))
                self.assert_no_files()
                self.assertTrue(wait_for(lambda: len(self.audit_events()) == 1))
                self.assertEqual(self.audit_events(), [{
                    "user": "test-user", "filename": filename,
                    "result": "error", "published": False}])

    def test_cancelled_workers_still_count_toward_upload_limit_until_cleanup(self):
        io_events = self.root / "io-events"
        self.restart(write_delay_ms=750, io_events=io_events)
        connections = []
        def all_workers_are_writing():
            if not io_events.exists():
                return False
            return len({line.split()[1] for line in io_events.read_text().splitlines()
                        if len(line.split()) == 2 and line.startswith("write ")}) == 4
        try:
            for index in range(4):
                connection = self.server.connect()
                connections.append(connection)
                connection.sendall(self.server.start(f"cancelled-{index}.iso", 2048) + BLOCK[:1024])
            # The hook logs distinct worker IDs before sleeping. One shared
            # overwritten marker cannot establish that all four are occupied.
            self.assertTrue(wait_for(all_workers_are_writing))
            self.assertEqual(len(list(self.directory.iterdir())), 4)
            self.assertTrue(all(path.stat().st_size == 0 for path in self.directory.iterdir()))
        finally:
            for connection in connections:
                connection.close()
        # A disconnect cannot release its capacity while the disk worker is
        # still alive, or repeated cancellation could create unlimited threads.
        self.assert_error(self.server.upload("too-many.iso", b"x"), 503)
        self.assert_no_files()
        self.assert_success(self.server.upload("after-cleanup.iso", b"x"), "after-cleanup.iso", 1)

    def wait_for_writers(self, io_events, count, timeout=4):
        def enough_writers():
            if not io_events.exists():
                return False
            return len({line.split()[1] for line in io_events.read_text().splitlines()
                        if len(line.split()) == 2 and line.startswith("write ")}) >= count
        self.assertTrue(wait_for(enough_writers, timeout=timeout),
                        f"Expected {count} concurrent upload writers in {io_events}")

    def poll_health_and_control(self, control, done, timeout=10, interval=0.025):
        max_health_ms = 0.0
        max_control_ms = 0.0
        polls = 0
        peak = rss_kib(self.server.process.pid)
        deadline = time.monotonic() + timeout
        while True:
            start = time.monotonic()
            status, _, body = self.server.request(
                b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            max_health_ms = max(max_health_ms, (time.monotonic() - start) * 1000)
            self.assertEqual((status, body), (200, b"ok\n"))

            start = time.monotonic()
            self.assertEqual(control.echo(), b"control-latency-probe")
            max_control_ms = max(max_control_ms, (time.monotonic() - start) * 1000)

            polls += 1
            peak = max(peak, rss_kib(self.server.process.pid))
            if done():
                break
            self.assertLess(time.monotonic(), deadline,
                            "Timed out waiting for upload cleanup while polling")
            time.sleep(interval)
        return max_health_ms, max_control_ms, polls, peak

    def test_disconnect_during_concurrent_upload_keeps_polling_and_audits(self):
        io_events = self.root / "io-events"
        self.restart(auth=True, audit_path=self.audit_path,
                     write_delay_ms=750, io_events=io_events)
        auth_header = ["Cookie: test_session=allowed"]
        payload_b = BLOCK[:4096]
        expected_b = hashlib.sha256(payload_b).hexdigest()
        baseline = rss_kib(self.server.process.pid)
        control = ControlSocket(self.server)
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                connection_a = self.server.connect()
                try:
                    connection_a.sendall(self.server.start(
                        "aborted-a.iso", len(BLOCK), extra=auth_header) + BLOCK[:1024])
                    self.wait_for_writers(io_events, 1)
                    self.assertFalse((self.directory / "aborted-a.iso").exists())
                    self.assertTrue(all(p.name.startswith(".upload-")
                                        for p in self.directory.iterdir()))
                    future_b = pool.submit(self.server.upload, "queued-b.iso",
                                           payload_b, auth_header)
                    self.wait_for_writers(io_events, 2)
                finally:
                    connection_a.close()
                max_health_ms, max_control_ms, polls, peak = self.poll_health_and_control(
                    control,
                    lambda: (future_b.done() and
                             not any(p.name.startswith(".upload-")
                                     for p in self.directory.iterdir())))
                self.assert_success(future_b.result(timeout=5),
                                    "queued-b.iso", len(payload_b))
        finally:
            control.close()
        self.assertGreaterEqual(polls, 2)
        self.assertLess(max_health_ms, 500)
        self.assertLess(max_control_ms, 500)
        self.assertFalse((self.directory / "aborted-a.iso").exists())
        self.assertEqual(list(self.directory.iterdir()), [self.directory / "queued-b.iso"])
        self.assertEqual(file_sha256(self.directory / "queued-b.iso"), expected_b)
        self.assertTrue(wait_for(lambda: len(self.audit_events()) == 2))
        self.assertEqual(sorted(self.audit_events(), key=lambda e: e["filename"]), [
            {"user": "test-user", "filename": "aborted-a.iso",
             "result": "error", "published": False},
            {"user": "test-user", "filename": "queued-b.iso",
             "result": "ok", "published": True},
        ])
        print(f"\n  Concurrent disconnect cleanup ({polls} polls): "
              f"max HTTP {max_health_ms:.1f} ms, max WebSocket {max_control_ms:.1f} ms, "
              f"RSS baseline {baseline / 1024:.1f} MiB, peak {peak / 1024:.1f} MiB",
              flush=True)

    def test_queued_upload_after_disconnect_retries_and_audits_each_attempt(self):
        io_events = self.root / "io-events"
        self.restart(auth=True, audit_path=self.audit_path,
                     write_delay_ms=750, io_events=io_events)
        auth_header = ["Cookie: test_session=allowed"]
        payload_b = BLOCK[:4096]
        expected_b = hashlib.sha256(payload_b).hexdigest()
        baseline = rss_kib(self.server.process.pid)
        control = ControlSocket(self.server)
        connections = []
        try:
            try:
                for index in range(4):
                    connection = self.server.connect()
                    connections.append(connection)
                    connection.sendall(self.server.start(
                        f"aborted-{index}.iso", 2048, extra=auth_header) + BLOCK[:1024])
                self.wait_for_writers(io_events, 4)
            finally:
                for connection in connections:
                    connection.close()
            # While all four cancelled workers are still retiring, a queued upload B gets 503.
            self.assert_error(self.server.upload("queued-b.iso", payload_b, auth_header), 503)
            max_health_ms, max_control_ms, polls, peak = self.poll_health_and_control(
                control, lambda: not list(self.directory.iterdir()))
            self.assertTrue(wait_for(lambda: len(self.audit_events()) == 5))
            self.assert_success(self.server.upload("queued-b.iso", payload_b, auth_header),
                                "queued-b.iso", len(payload_b))
            peak = max(peak, rss_kib(self.server.process.pid))
        finally:
            control.close()
        self.assertGreaterEqual(polls, 2)
        self.assertLess(max_health_ms, 500)
        self.assertLess(max_control_ms, 500)
        for index in range(4):
            self.assertFalse((self.directory / f"aborted-{index}.iso").exists())
        self.assertEqual(list(self.directory.iterdir()), [self.directory / "queued-b.iso"])
        self.assertEqual(file_sha256(self.directory / "queued-b.iso"), expected_b)
        self.assertTrue(wait_for(lambda: len(self.audit_events()) == 6))
        expected_audit = [
            {"user": "test-user", "filename": "",
             "result": "error", "published": False},
            *[
                {"user": "test-user", "filename": f"aborted-{index}.iso",
                 "result": "error", "published": False}
                for index in range(4)
            ],
            {"user": "test-user", "filename": "queued-b.iso",
             "result": "ok", "published": True},
        ]
        self.assertEqual(sorted(self.audit_events(), key=lambda e: e["filename"]),
                         expected_audit)
        print(f"\n  Queued retry after 4 disconnects ({polls} polls): "
              f"max HTTP {max_health_ms:.1f} ms, max WebSocket {max_control_ms:.1f} ms, "
              f"RSS baseline {baseline / 1024:.1f} MiB, peak {peak / 1024:.1f} MiB",
              flush=True)

    def test_simulated_storage_full_cleans_up_with_concurrent_upload_and_audit(self):
        io_events = self.root / "io-events"
        # Simulate full storage via RLIMIT_FSIZE (EFBIG -> HTTP 507), never by filling disk.
        self.restart(auth=True, audit_path=self.audit_path, file_limit=4096,
                     write_delay_ms=500, io_events=io_events)
        auth_header = ["Cookie: test_session=allowed"]
        payload_b = BLOCK[:4096]
        expected_b = hashlib.sha256(payload_b).hexdigest()
        baseline = rss_kib(self.server.process.pid)
        control = ControlSocket(self.server)
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                future_a = pool.submit(self.server.upload, "disk-full-a.iso",
                                       BLOCK, auth_header)
                self.wait_for_writers(io_events, 1)
                future_b = pool.submit(self.server.upload, "within-limit-b.iso",
                                       payload_b, auth_header)
                self.wait_for_writers(io_events, 2)
                max_health_ms, max_control_ms, polls, peak = self.poll_health_and_control(
                    control,
                    lambda: (future_a.done() and future_b.done() and
                             not any(p.name.startswith(".upload-")
                                     for p in self.directory.iterdir())))
                self.assert_error(future_a.result(timeout=5), 507)
                self.assert_success(future_b.result(timeout=5),
                                    "within-limit-b.iso", len(payload_b))
        finally:
            control.close()
        self.assertGreaterEqual(polls, 2)
        self.assertLess(max_health_ms, 450)
        self.assertLess(max_control_ms, 450)
        self.assertFalse((self.directory / "disk-full-a.iso").exists())
        self.assertEqual(list(self.directory.iterdir()),
                         [self.directory / "within-limit-b.iso"])
        self.assertEqual(file_sha256(self.directory / "within-limit-b.iso"), expected_b)
        self.assertTrue(wait_for(lambda: len(self.audit_events()) == 2))
        self.assertEqual(sorted(self.audit_events(), key=lambda e: e["filename"]), [
            {"user": "test-user", "filename": "disk-full-a.iso",
             "result": "error", "published": False},
            {"user": "test-user", "filename": "within-limit-b.iso",
             "result": "ok", "published": True},
        ])
        print(f"\n  Simulated storage-full cleanup ({polls} polls): "
              f"max HTTP {max_health_ms:.1f} ms, max WebSocket {max_control_ms:.1f} ms, "
              f"RSS baseline {baseline / 1024:.1f} MiB, peak {peak / 1024:.1f} MiB",
              flush=True)

    def test_shutdown_during_slow_io_cleans_unpublished_upload(self):
        for syncing in (False, True):
            with self.subTest(operation="fsync" if syncing else "write"):
                marker = self.root / "io-marker"
                self.restart(write_delay_ms=0 if syncing else 750,
                             sync_delay_ms=750 if syncing else 0,
                             io_marker=marker, audit_path=self.audit_path)
                self.audit_path.unlink(missing_ok=True)
                filename = "shutdown-sync.iso" if syncing else "shutdown-write.iso"
                with self.server.connect() as connection:
                    connection.sendall(self.server.start(filename, 1024 if syncing else 2048) +
                                       BLOCK[:1024] + (part_suffix() if syncing else b""))
                    self.assertTrue(wait_for(marker.exists), "Slow I/O hook was never reached")
                    self.server.close()
                self.assertEqual(self.server.process.returncode, 0,
                                 "Graceful shutdown required a forced kill")
                self.assert_no_files()
                self.assertEqual(self.audit_events(), [{
                    "user": "test-user", "filename": filename,
                    "result": "error", "published": False}])

    def test_slow_disk_does_not_trigger_client_idle_timeout(self):
        # The harness has a 2000 ms client idle timeout. Once a complete body
        # arrived, spending longer in disk I/O must not turn it into HTTP 408.
        for syncing in (False, True):
            with self.subTest(operation="fsync" if syncing else "write"):
                self.restart(write_delay_ms=0 if syncing else 2500,
                             sync_delay_ms=2500 if syncing else 0)
                filename = "patient-sync.iso" if syncing else "patient-write.iso"
                self.assert_success(self.server.upload(filename, BLOCK[:1024]), filename, 1024)
                self.assertEqual((self.directory / filename).read_bytes(), BLOCK[:1024])

    def test_stalled_server_does_not_blame_the_client_for_idling(self):
        # A loaded host can hold the server up for longer than the harness's
        # 2000 ms idle limit while the client keeps sending. Its bytes wait in
        # the socket, so the upload is not idle. (A likely cause of a one-off
        # "timed out" failure of test_simultaneous_uploads under load.)
        filename = "stalled.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.start(filename, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            os.kill(self.server.process.pid, signal.SIGSTOP)
            try:
                connection.sendall(BLOCK + part_suffix())
                time.sleep(2.5)
            finally:
                os.kill(self.server.process.pid, signal.SIGCONT)
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)

    def check_bounded_memory_upload(self, mebibytes):
        size = mebibytes * 1024 * 1024
        filename = "memory-test.iso"
        baseline = rss_kib(self.server.process.pid)
        peak = baseline
        digest = hashlib.sha256()
        with self.server.connect() as connection:
            connection.sendall(self.server.start(filename, size))
            for offset in range(0, size, len(BLOCK)):
                chunk = BLOCK[:min(len(BLOCK), size - offset)]
                connection.sendall(chunk)
                digest.update(chunk)
                if offset % (1024 * 1024) == 0:
                    peak = max(peak, rss_kib(self.server.process.pid))
            connection.sendall(part_suffix())
            if mebibytes >= 1024:
                # A multi-GiB upload can spend longer than the normal socket
                # timeout in the server's final disk sync on a shared CI host.
                connection.settimeout(300)
            self.assert_success(self.server.response(connection), filename, size)
        peak = max(peak, rss_kib(self.server.process.pid))
        self.assertEqual((self.directory / filename).stat().st_size, size)
        self.assertEqual(file_sha256(self.directory / filename), digest.hexdigest())
        self.assertLess(peak - baseline, 16 * 1024,
                        f"RSS increased by {(peak - baseline) / 1024:.1f} MiB for {mebibytes} MiB upload")
        print(f"\n  Uploaded {mebibytes} MiB; server RSS baseline {baseline / 1024:.1f} MiB, "
              f"peak {peak / 1024:.1f} MiB", flush=True)

    def test_bounded_memory_upload(self):
        self.check_bounded_memory_upload(32)

    def test_optional_stress_upload(self):
        if not STRESS_MIB:
            self.skipTest("Use --stress-mib 2048 for an optional 2 GiB upload")
        self.check_bounded_memory_upload(STRESS_MIB)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--small-limit-server", type=Path,
                        help="Optional harness compiled with UPLOAD_MAX_FILE_BYTES=4096")
    parser.add_argument("--stress-mib", type=int, default=0)
    args, remaining = parser.parse_known_args()
    SERVER_BINARY = args.server.resolve()
    if args.small_limit_server is not None:
        SMALL_LIMIT_SERVER_BINARY = args.small_limit_server.resolve()
        if not SMALL_LIMIT_SERVER_BINARY.is_file():
            parser.error(f"Small-limit server binary not found: {SMALL_LIMIT_SERVER_BINARY}")
    STRESS_MIB = args.stress_mib
    if not SERVER_BINARY.is_file():
        parser.error(f"Server binary not found: {SERVER_BINARY}")
    if not 0 <= STRESS_MIB <= 10 * 1024:
        parser.error("--stress-mib must be between 0 and 10240")
    unittest.main(argv=[__file__, *remaining], verbosity=2)
