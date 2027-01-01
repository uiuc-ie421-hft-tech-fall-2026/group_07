"""Offline TLS fixtures for the read-only certificate chain probe."""

import datetime
import socket
import ssl
import threading
import unittest
from unittest import mock

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

import cert_chain_probe  # noqa: E402

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
except ImportError:
    x509 = None


def make_certificate(common_name, not_before, not_after):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Fixture BMC")])
    certificate = (x509.CertificateBuilder()
                   .subject_name(name).issuer_name(name)
                   .public_key(key.public_key())
                   .serial_number(1000)
                   .not_valid_before(not_before)
                   .not_valid_after(not_after)
                   .sign(key, hashes.SHA256()))
    return key, certificate


def pem(key, certificate):
    return (certificate.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                              serialization.NoEncryption()))


class TlsServer:
    """One listening TLS endpoint presenting the fixture certificate."""

    def __init__(self, certificate_pem, key_pem, mode="tls"):
        self.mode = mode
        self.ready = threading.Event()
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.port = self.listener.getsockname()[1]
        self.errors = []
        import tempfile
        import os
        self.temp = tempfile.TemporaryDirectory()
        cert_path = Path(self.temp.name) / "cert.pem"
        key_path = Path(self.temp.name) / "key.pem"
        cert_path.write_bytes(certificate_pem)
        key_path.write_bytes(key_pem)
        self.context = None
        if mode == "tls":
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.set_ciphers("ALL:@SECLEVEL=0")
            try:
                self.context.minimum_version = ssl.TLSVersion.TLSv1
            except (ValueError, AttributeError):
                pass
            self.context.load_cert_chain(str(cert_path), str(key_path))
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.ready.set()
        try:
            while True:
                conn, _ = self.listener.accept()
                threading.Thread(target=self._handle, args=(conn,), daemon=True).start()
        except OSError:
            pass

    def _handle(self, conn):
        try:
            if self.mode == "tls":
                with self.context.wrap_socket(conn, server_side=True) as tls:
                    tls.recv(64)
            elif self.mode == "silent":
                import time
                time.sleep(30)
            elif self.mode == "plain":
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\nplain text, not TLS")
                conn.close()
        except (OSError, ssl.SSLError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        self.listener.close()
        self.temp.cleanup()


@unittest.skipIf(x509 is None, "cryptography is required for the fixture")
class ProbeTest(unittest.TestCase):
    def fixture(self, days_before=10, days_after=365):
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        key, certificate = make_certificate("fixture-bmc.example",
                                            now - datetime.timedelta(days=days_before),
                                            now + datetime.timedelta(days=days_after))
        cert_pem, key_pem = pem(key, certificate)
        return TlsServer(cert_pem, key_pem)

    def test_current_certificate_reports_identity_and_validity(self):
        server = self.fixture()
        self.addCleanup(server.close)
        report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=5)
        self.assertEqual(report["outcome"], "ok", report)
        self.assertEqual(len(report["certificates"]), 1)
        leaf = report["certificates"][0]
        self.assertEqual(leaf["role"], "leaf")
        self.assertEqual(leaf["identity"]["subject"]["common_name"], "fixture-bmc.example")
        self.assertEqual(leaf["validity"]["status"], "current")
        self.assertTrue(leaf["fingerprint_sha256"])
        self.assertIsInstance(report["observed_at"], float)

    def test_expired_certificate_is_still_inventory(self):
        server = self.fixture(days_before=400, days_after=-10)
        self.addCleanup(server.close)
        report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=5)
        self.assertEqual(report["outcome"], "ok", report)
        self.assertEqual(report["certificates"][0]["validity"]["status"], "expired")

    def test_refused_connection_is_unreachable_not_missing_certificate(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()  # nothing listening now
        report = cert_chain_probe.probe_certificate("127.0.0.1", port, timeout=3)
        self.assertEqual(report["outcome"], "unreachable")
        self.assertEqual(report["certificates"], [])

    def test_unresolvable_host_is_unreachable(self):
        report = cert_chain_probe.probe_certificate("no-such-host.invalid.", 443, timeout=3)
        self.assertEqual(report["outcome"], "unreachable")

    def test_plain_http_listener_is_handshake_refused(self):
        key, certificate = make_certificate("unused", datetime.datetime(2020, 1, 1), datetime.datetime(2030, 1, 1))
        cert_pem, key_pem = pem(key, certificate)
        server = TlsServer(cert_pem, key_pem, mode="plain")
        self.addCleanup(server.close)
        report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=5)
        self.assertEqual(report["outcome"], "handshake_refused", report)
        self.assertEqual(report["certificates"], [])

    def test_silent_listener_times_out(self):
        key, certificate = make_certificate("unused", datetime.datetime(2020, 1, 1), datetime.datetime(2030, 1, 1))
        cert_pem, key_pem = pem(key, certificate)
        server = TlsServer(cert_pem, key_pem, mode="silent")
        self.addCleanup(server.close)
        report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=1.0)
        self.assertEqual(report["outcome"], "timeout", report)

    def test_handshake_without_peer_certificate_is_distinct(self):
        server = self.fixture()
        self.addCleanup(server.close)
        with mock.patch.object(cert_chain_probe, "_chain_der", return_value=[]):
            report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=5)
        self.assertEqual(report["outcome"], "no_certificate")
        self.assertEqual(report["certificates"], [])

    def test_no_der_bytes_or_key_material_in_report(self):
        server = self.fixture()
        self.addCleanup(server.close)
        report = cert_chain_probe.probe_certificate("127.0.0.1", server.port, timeout=5)
        text = repr(report)
        self.assertNotIn("PRIVATE KEY", text)
        self.assertNotIn("-----BEGIN", text)
        for certificate in report["certificates"]:
            self.assertNotIn("der", certificate)
            self.assertNotIn("pem", certificate)
            self.assertNotIn("raw", certificate)


if __name__ == "__main__":
    unittest.main()
