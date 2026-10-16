#!/usr/bin/env python3
"""Loopback integration checks for the production upload handler (stdlib only).

Usage: python3 tests/test_upload.py --server build/tests/upload-server
       python3 tests/test_upload.py --server build/tests/upload-server --stress-mib 2048

The harness should use UPLOAD_IDLE_TIMEOUT_MS=2000 for the idle cleanup check.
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
import socket
import subprocess
import tempfile
import time
import unittest
from urllib.parse import quote


SERVER_BINARY = None
STRESS_MIB = 0
BLOCK = bytes(range(256)) * 256  # 64 KiB, includes NUL and non-ASCII bytes.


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
    output = subprocess.check_output(
        ["ps", "-o", "rss=", "-p", str(pid)], text=True
    )
    return int(output.strip())


class UploadServer:
    def __init__(self, directory, file_limit=None):
        env = os.environ.copy()
        if file_limit is not None:
            env["UPLOAD_TEST_MAX_FILE_BYTES"] = str(file_limit)
        self.log = tempfile.TemporaryFile(mode="w+b")
        self.process = subprocess.Popen(
            [str(SERVER_BINARY), str(directory)],
            stdout=subprocess.PIPE,
            stderr=self.log,
            env=env,
        )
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
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        connection.settimeout(5)
        return connection

    def headers(self, filename="image.iso", length=1, extra=(), content_type=True):
        headers = [
            f"POST /api/upload?filename={quote(filename, safe='')} HTTP/1.1",
            f"Host: 127.0.0.1:{self.port}",
        ]
        if content_type:
            headers.append("Content-Type: application/octet-stream")
        if length is not None:
            headers.append(f"Content-Length: {length}")
        headers.extend(extra)
        return ("\r\n".join(headers) + "\r\n\r\n").encode("ascii")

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


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kvm-upload-test-")
        self.directory = Path(self.temp.name)
        self.server = UploadServer(self.directory)

    def tearDown(self):
        self.server.close()
        self.temp.cleanup()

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

    def test_binary_checksum_and_encoded_filename(self):
        filename = "Installer 2026-10_16.IMG"
        body = BLOCK * 128 + b"\x00tail\xff"
        response = self.server.request(self.server.headers(filename, len(body)), [body])
        self.assert_success(response, filename, len(body))
        self.assertEqual(file_sha256(self.directory / filename), hashlib.sha256(body).hexdigest())
        self.assertEqual(list(self.directory.iterdir()), [self.directory / filename])

    def test_fragmented_headers_and_body(self):
        filename = "fragmented.iso"
        body = BLOCK[:1027]
        with self.server.connect() as connection:
            headers = self.server.headers(filename, len(body))
            for offset in range(0, len(headers), 7):
                connection.sendall(headers[offset:offset + 7])
                time.sleep(0.001)
            for offset in range(0, len(body), 13):
                connection.sendall(body[offset:offset + 13])
                time.sleep(0.001)
            self.assert_success(self.server.response(connection), filename, len(body))
        self.assertEqual((self.directory / filename).read_bytes(), body)

    def test_partial_upload_is_hidden_then_disconnection_cleans_up(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("incomplete.iso", len(BLOCK) * 8) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertFalse((self.directory / "incomplete.iso").exists())
            self.assertTrue(all(path.name.startswith(".") for path in self.directory.iterdir()))
        self.assert_no_files()

    def test_partial_upload_is_published_only_when_complete(self):
        filename = "completed.img"
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(filename, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assertFalse((self.directory / filename).exists())
            connection.sendall(BLOCK)
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)
        self.assertEqual(len(list(self.directory.iterdir())), 1)

    def test_empty_missing_and_oversize_lengths_rejected_before_body(self):
        for length, status in [(0, 400), (None, 411), (10 * 1024**3 + 1, 413)]:
            with self.subTest(length=length):
                self.assert_error(self.server.request(self.server.headers(length=length)), status)
                self.assert_no_files()

    def test_unsafe_filenames_and_extensions(self):
        for filename in ["", "../escape.iso", "sub/file.iso", "sub\\file.iso", ".hidden.iso",
                         "two..dots.iso", "quote'file.iso", "semi;colon.iso", "newline\n.iso",
                         "nul\x00.iso", "image.txt", "missing-extension", "a" * 252 + ".iso"]:
            with self.subTest(filename=filename):
                self.assert_error(self.server.request(self.server.headers(filename)), 400)
                self.assert_no_files()

    def test_duplicate_length_transfer_encoding_and_content_type(self):
        cases = [
            (self.server.headers(extra=["Content-Length: 1"]), 400),
            (self.server.headers(extra=["Content-Length: 2"]), 400),
            (self.server.headers(extra=["Transfer-Encoding: chunked"]), 400),
            (self.server.headers(extra=["Transfer-Encoding: identity"]), 400),
            (self.server.headers(content_type=False), 415),
            (self.server.headers(content_type=False, extra=["Content-Type: multipart/form-data; boundary=x"]), 415),
            (self.server.headers(extra=["Content-Type: application/octet-stream"]), 415),
        ]
        for headers, status in cases:
            with self.subTest(headers=headers):
                self.assert_error(self.server.request(headers), status)
                self.assert_no_files()

    def test_wrong_method_and_unsupported_expectation(self):
        headers = self.server.headers().replace(b"POST ", b"PUT ", 1)
        self.assert_error(self.server.request(headers), 405)
        self.assert_error(self.server.request(self.server.headers(
            extra=["Expect: unsupported"])), 417)
        self.assert_no_files()

    def test_body_exceeding_declared_length_in_same_packet_is_rejected(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("extra.iso", 1) + b"xy")
            self.assert_error(self.server.response(connection), 400)
        self.assert_no_files()

    def test_malformed_content_lengths_never_create_files(self):
        # Mongoose rejects malformed framing before dispatching HTTP headers;
        # either a 4xx or a closed connection is valid at this parser boundary.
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

    def test_existing_target_is_never_overwritten(self):
        target = self.directory / "existing.iso"
        target.write_bytes(b"original contents")
        self.assert_error(self.server.request(self.server.headers(target.name, 1024)), 409)
        self.assertEqual(target.read_bytes(), b"original contents")
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_existing_symlink_is_never_followed_or_overwritten(self):
        source = self.directory / "source.txt"
        source.write_bytes(b"protected")
        target = self.directory / "link.iso"
        target.symlink_to(source)
        self.assert_error(self.server.request(self.server.headers(target.name)), 409)
        self.assertTrue(target.is_symlink())
        self.assertEqual(source.read_bytes(), b"protected")
        self.assertEqual(set(self.directory.iterdir()), {source, target})

    def test_target_created_during_upload_is_never_overwritten(self):
        target = self.directory / "race.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(target.name, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            target.write_bytes(b"another writer won")
            connection.sendall(BLOCK)
            self.assert_error(self.server.response(connection), 409)
        self.assertEqual(target.read_bytes(), b"another writer won")
        self.assertTrue(wait_for(lambda: list(self.directory.iterdir()) == [target]))

    def test_simultaneous_uploads(self):
        def upload(index):
            filename = f"parallel-{index}.iso"
            body = bytes([index]) * (2 * 1024 * 1024)
            response = self.server.request(self.server.headers(filename, len(body)), [body])
            self.assert_success(response, filename, len(body))
            self.assertEqual(file_sha256(self.directory / filename), hashlib.sha256(body).hexdigest())

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(upload, range(4)))
        self.assertEqual(len(list(self.directory.iterdir())), 4)

    def test_simultaneous_uploads_with_same_name_publish_one_complete_file(self):
        filename = "collision.iso"
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(filename, len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: len(list(self.directory.iterdir())) == 1))
            self.assert_error(self.server.request(self.server.headers(filename, len(BLOCK))), 409)
            connection.sendall(BLOCK)
            self.assert_success(self.server.response(connection), filename, len(BLOCK) * 2)
        self.assertEqual((self.directory / filename).read_bytes(), BLOCK * 2)
        self.assertEqual(len(list(self.directory.iterdir())), 1)

    def test_upload_concurrency_limit_releases_on_disconnect(self):
        connections = []
        try:
            for index in range(4):
                connection = self.server.connect()
                connections.append(connection)
                connection.sendall(self.server.headers(f"waiting-{index}.iso", 1024) + b"x")
            self.assertTrue(wait_for(lambda: len(list(self.directory.iterdir())) == 4))
            self.assert_error(self.server.request(self.server.headers("overflow.iso", 1)), 503)
        finally:
            for connection in connections:
                connection.close()
        self.assert_no_files()
        self.assert_success(self.server.request(self.server.headers("retry.iso", 1), [b"x"]),
                            "retry.iso", 1)

    def test_expect_continue_after_validation(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("continue.iso", len(BLOCK),
                                                   extra=["Expect: 100-continue"]))
            interim = b""
            while not interim.endswith(b"\r\n\r\n"):
                piece = connection.recv(1)
                self.assertTrue(piece, interim)
                interim += piece
            self.assertTrue(interim.startswith(b"HTTP/1.1 100 "), interim)
            connection.sendall(BLOCK)
            self.assert_success(self.server.response(connection), "continue.iso", len(BLOCK))
        self.assert_error(self.server.request(self.server.headers(
            "bad.txt", 1024, extra=["Expect: 100-continue"])), 400)

    def test_exact_size_limit_is_accepted_without_allocating_a_large_body(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("maximum.iso", 10 * 1024**3,
                                                   extra=["Expect: 100-continue"]))
            interim = b""
            while not interim.endswith(b"\r\n\r\n"):
                piece = connection.recv(1)
                self.assertTrue(piece, interim)
                interim += piece
            self.assertTrue(interim.startswith(b"HTTP/1.1 100 "), interim)
            self.assertFalse((self.directory / "maximum.iso").exists())
        self.assert_no_files()

    def test_upload_after_pipelined_nonupload_request(self):
        with self.server.connect() as connection:
            # An unbuffered makefile keeps HTTPResponse from reading bytes from
            # the second response into the first response's private buffer.
            class UnbufferedSocket:
                def makefile(self, mode):
                    return connection.makefile(mode, buffering=0)

            connection.sendall(
                b"GET /not-found HTTP/1.1\r\nHost: localhost\r\n\r\n" +
                self.server.headers("pipelined.iso", len(BLOCK)) + BLOCK
            )
            self.assertEqual(self.server.response(UnbufferedSocket())[0], 404)
            self.assert_success(self.server.response(UnbufferedSocket()),
                                "pipelined.iso", len(BLOCK))
        self.assertEqual((self.directory / "pipelined.iso").read_bytes(), BLOCK)

    def test_graceful_server_shutdown_cleans_partial_upload(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("shutdown.iso", len(BLOCK) * 2) + BLOCK)
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.server.close()
        self.assert_no_files()

    def test_failed_disk_write_removes_partial_file(self):
        self.server.close()
        self.server = UploadServer(self.directory, file_limit=4096)
        response = self.server.request(self.server.headers("disk-full.iso", len(BLOCK)), [BLOCK])
        self.assert_error(response, (500, 507))
        self.assert_no_files()
        # The process survives EFBIG and serves another upload within the limit.
        self.assert_success(self.server.request(self.server.headers("small.iso", 1), [b"x"]),
                            "small.iso", 1)

    def test_idle_upload_timeout_cleans_up(self):
        with self.server.connect() as connection:
            connection.sendall(self.server.headers("idle.iso", 1024) + b"x")
            self.assertTrue(wait_for(lambda: bool(list(self.directory.iterdir()))))
            self.assert_error(self.server.response(connection), 408)
        self.assert_no_files()

    def check_bounded_memory_upload(self, mebibytes):
        size = mebibytes * 1024 * 1024
        filename = "memory-test.iso"
        baseline = rss_kib(self.server.process.pid)
        peak = baseline
        digest = hashlib.sha256()
        with self.server.connect() as connection:
            connection.sendall(self.server.headers(filename, size))
            for offset in range(0, size, len(BLOCK)):
                chunk = BLOCK[:min(len(BLOCK), size - offset)]
                connection.sendall(chunk)
                digest.update(chunk)
                if offset % (1024 * 1024) == 0:
                    peak = max(peak, rss_kib(self.server.process.pid))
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
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--stress-mib", type=int, default=0)
    args, remaining = parser.parse_known_args()
    SERVER_BINARY = args.server.resolve()
    STRESS_MIB = args.stress_mib
    if not SERVER_BINARY.is_file():
        parser.error(f"Server binary not found: {SERVER_BINARY}")
    if not 0 <= STRESS_MIB <= 10 * 1024:
        parser.error("--stress-mib must be between 0 and 10240")
    unittest.main(argv=[__file__, *remaining], verbosity=2)
