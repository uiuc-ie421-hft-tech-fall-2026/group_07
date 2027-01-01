"""Offline tests for BMC certificate replacement modeling (ADM04).

All certificates and keys are generated transiently in memory with cryptography.
No private key bytes or static PEM fixtures are checked into the repository.
"""

from datetime import datetime, timedelta, timezone
import ipaddress
import sys
import unittest
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import cert_replacement  # noqa: E402
import certificate_metadata  # noqa: E402


NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
NOW_TS = NOW.timestamp()


def _make_pair(
    *,
    cn="bmc-01.example.invalid",
    dns_sans=("bmc-01.example.invalid",),
    ip_sans=("192.0.2.10",),
    not_before=NOW - timedelta(days=1),
    not_after=NOW + timedelta(days=90),
    key_type="ec",
    passphrase=None,
):
    if key_type == "rsa":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    else:
        key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, cn),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Example Lab"),
    ])
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
    )
    san_items = [x509.DNSName(name) for name in dns_sans]
    san_items.extend(x509.IPAddress(ipaddress.ip_address(addr)) for addr in ip_sans)
    if san_items:
        builder = builder.add_extension(x509.SubjectAlternativeName(san_items), critical=False)
    cert = builder.sign(key, hashes.SHA256())
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    encryption = (
        serialization.BestAvailableEncryption(passphrase)
        if passphrase is not None
        else serialization.NoEncryption()
    )
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=encryption,
    )
    return cert_pem, key_pem


class CertValidationTest(unittest.TestCase):
    def test_valid_pair_passes_and_excludes_secrets(self):
        cert_pem, key_pem = _make_pair()
        report = cert_replacement.validate_certificate_pair(
            cert_pem,
            key_pem,
            expected_identities=["bmc-01.example.invalid", "192.0.2.10"],
            observed_at=NOW_TS,
        )
        self.assertTrue(report["valid"], report["reasons"])
        self.assertEqual(report["status"], "validated")
        self.assertEqual(report["key_summary"]["algorithm"], "ec")
        serialized = cert_replacement.serialize_rotation(report)
        self.assertNotIn("PRIVATE KEY", serialized)
        self.assertNotIn("BEGIN CERTIFICATE", serialized)
        self.assertFalse(cert_replacement.contains_secret_material(report))

    def test_mismatched_key_is_rejected(self):
        cert_pem, _ = _make_pair()
        _, other_key_pem = _make_pair(key_type="rsa")
        report = cert_replacement.validate_certificate_pair(
            cert_pem,
            other_key_pem,
            expected_identities=["bmc-01.example.invalid"],
            observed_at=NOW_TS,
        )
        self.assertFalse(report["valid"])
        self.assertIn("certificate_key_mismatch", report["reasons"])

    def test_wrong_identity_is_rejected(self):
        cert_pem, key_pem = _make_pair(
            cn="other-bmc.example.invalid",
            dns_sans=("other-bmc.example.invalid",),
            ip_sans=("192.0.2.99",),
        )
        report = cert_replacement.validate_certificate_pair(
            cert_pem,
            key_pem,
            expected_identities=["bmc-01.example.invalid", "192.0.2.10"],
            observed_at=NOW_TS,
        )
        self.assertFalse(report["valid"])
        self.assertTrue(any(r.startswith("identity_mismatch:") for r in report["reasons"]))

    def test_expired_not_yet_valid_and_unknown_time_rejected(self):
        expired_cert, expired_key = _make_pair(
            not_before=NOW - timedelta(days=30),
            not_after=NOW - timedelta(seconds=1),
        )
        r_exp = cert_replacement.validate_certificate_pair(
            expired_cert, expired_key,
            expected_identities=["bmc-01.example.invalid"],
            observed_at=NOW_TS,
        )
        self.assertFalse(r_exp["valid"])
        self.assertIn("certificate_expired", r_exp["reasons"])

        future_cert, future_key = _make_pair(
            not_before=NOW + timedelta(days=2),
            not_after=NOW + timedelta(days=30),
        )
        r_fut = cert_replacement.validate_certificate_pair(
            future_cert, future_key,
            expected_identities=["bmc-01.example.invalid"],
            observed_at=NOW_TS,
        )
        self.assertFalse(r_fut["valid"])
        self.assertIn("certificate_not_yet_valid", r_fut["reasons"])

        cert_pem, key_pem = _make_pair()
        r_unk = cert_replacement.validate_certificate_pair(
            cert_pem, key_pem,
            expected_identities=["bmc-01.example.invalid"],
            observed_at=None,
        )
        self.assertFalse(r_unk["valid"])
        self.assertIn("unknown_observation_time", r_unk["reasons"])

    def test_encrypted_key_works_with_transient_passphrase_and_never_serializes_it(self):
        secret_pass = b"transient-test-passphrase-never-logged"
        cert_pem, key_pem = _make_pair(passphrase=secret_pass)
        report = cert_replacement.validate_certificate_pair(
            cert_pem,
            key_pem,
            passphrase=secret_pass,
            expected_identities=["bmc-01.example.invalid"],
            observed_at=NOW_TS,
        )
        self.assertTrue(report["valid"])
        serialized = cert_replacement.serialize_rotation(report)
        self.assertNotIn("transient-test-passphrase", serialized)

        bad = cert_replacement.validate_certificate_pair(
            cert_pem,
            key_pem,
            passphrase=b"wrong-passphrase",
            expected_identities=["bmc-01.example.invalid"],
            observed_at=NOW_TS,
        )
        self.assertFalse(bad["valid"])
        self.assertIn("malformed_or_locked_private_key", bad["reasons"])


class ActivationPlanAndVerificationTest(unittest.TestCase):
    def setUp(self):
        self.old_cert_pem, _ = _make_pair()
        self.new_cert_pem, self.new_key_pem = _make_pair()
        self.old_meta = certificate_metadata.inspect_certificate(self.old_cert_pem, NOW_TS)
        self.new_meta = certificate_metadata.inspect_certificate(self.new_cert_pem, NOW_TS)
        self.valid_report = cert_replacement.validate_certificate_pair(
            self.new_cert_pem,
            self.new_key_pem,
            expected_identities=["bmc-01.example.invalid", "192.0.2.10"],
            observed_at=NOW_TS,
        )

    def _plan(self, **overrides):
        kwargs = dict(
            target_id="srv-x10-01",
            target_revision="rev-42",
            actor="operator-alice",
            validation_report=self.valid_report,
            current_certificate=self.old_meta,
            device_observed_at=NOW_TS - 10,
            recovery_owner="oncall-bob",
            recovery_path="ipmi-lan-and-serial-console",
            now=NOW_TS,
        )
        kwargs.update(overrides)
        return cert_replacement.plan_activation(**kwargs)

    def test_stale_device_and_missing_recovery_denied(self):
        stale = self._plan(device_observed_at=NOW_TS - 600)
        self.assertEqual(stale["status"], "denied")
        self.assertIn("stale_device_observation", stale["reasons"])

        no_rec = self._plan(recovery_owner="", recovery_path=None)
        self.assertEqual(no_rec["status"], "denied")
        self.assertIn("missing_recovery_owner", no_rec["reasons"])
        self.assertIn("missing_recovery_path", no_rec["reasons"])

    def test_approval_rejects_tamper_wrong_actor_expiry_and_replay(self):
        plan = self._plan()
        self.assertEqual(plan["status"], "reviewable")
        digest = plan["confirmation_digest"]

        # Wrong actor
        wrong = cert_replacement.approve_activation(
            plan, approver="operator-eve", confirmation_digest=digest, now=NOW_TS + 5
        )
        self.assertFalse(wrong["approved"])
        self.assertIn("wrong_principal", wrong["reasons"])

        # Expired approval
        expired = cert_replacement.approve_activation(
            plan, approver="operator-alice", confirmation_digest=digest, now=NOW_TS + 3600
        )
        self.assertFalse(expired["approved"])
        self.assertIn("approval_expired", expired["reasons"])

        # Tampered plan
        tampered = dict(plan)
        tampered["envelope"] = dict(plan["envelope"], target_id="srv-other")
        bad_tamper = cert_replacement.approve_activation(
            tampered, approver="operator-alice", confirmation_digest=digest, now=NOW_TS + 5
        )
        self.assertFalse(bad_tamper["approved"])
        self.assertIn("plan_tampered", bad_tamper["reasons"])

        # Valid approval then replay rejected
        used = set()
        ok = cert_replacement.approve_activation(
            plan, approver="operator-alice", confirmation_digest=digest,
            now=NOW_TS + 5, used_digests=used,
        )
        self.assertTrue(ok["approved"])
        replay = cert_replacement.approve_activation(
            plan, approver="operator-alice", confirmation_digest=digest,
            now=NOW_TS + 6, used_digests=used,
        )
        self.assertFalse(replay["approved"])
        self.assertIn("replayed_approval", replay["reasons"])

    def test_interrupted_activation_requires_independent_verification(self):
        plan = self._plan()
        record = cert_replacement.approve_activation(
            plan, approver="operator-alice",
            confirmation_digest=plan["confirmation_digest"],
            now=NOW_TS + 5,
        )
        record = cert_replacement.record_activation_started(record, started_at=NOW_TS + 10)
        record = cert_replacement.record_activation_interrupted(
            record, interrupted_at=NOW_TS + 15, reason="bmc_https_connection_reset"
        )
        self.assertEqual(record["state"], "interrupted")
        self.assertFalse(record["interruption"]["auto_retry_allowed"])

        # Non-independent source cannot mark verified
        not_indep = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=self.new_meta,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 30,
            verification_source="upload",
        )
        self.assertNotEqual(not_indep["state"], "verified")
        self.assertIn("verification_source_not_independent", not_indep["verification"]["reasons"])

        # Independent readback still showing old cert -> verification_mismatch
        still_old = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=self.old_meta,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 30,
            verification_source="par07_independent_tls_probe",
        )
        self.assertEqual(still_old["state"], "verification_mismatch")
        self.assertIn("previous_certificate_still_active", still_old["verification"]["reasons"])

        # Unreachable / missing cert -> recovery_required with recovery owner preserved
        unreachable = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=None,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 30,
            verification_source="par07_independent_tls_probe",
        )
        self.assertEqual(unreachable["state"], "recovery_required")
        self.assertEqual(unreachable["verification"]["recovery_owner"], "oncall-bob")

        # Independent readback confirming new cert after restart -> verified
        verified = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=self.new_meta,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 35,
            verification_source="par07_independent_tls_probe",
        )
        self.assertEqual(verified["state"], "verified")
        self.assertTrue(verified["verification"]["verified"])
        serialized = cert_replacement.serialize_rotation(verified)
        self.assertNotIn("PRIVATE KEY", serialized)

    def test_happy_path_restart_then_independent_verification(self):
        plan = self._plan()
        record = cert_replacement.approve_activation(
            plan, approver="operator-alice",
            confirmation_digest=plan["confirmation_digest"],
            now=NOW_TS + 2,
        )
        record = cert_replacement.record_activation_started(record, started_at=NOW_TS + 5)
        record = cert_replacement.record_restart_completed(record, restarted_at=NOW_TS + 20)
        self.assertEqual(record["state"], "awaiting_verification")

        # Stale readback from before restart is rejected
        stale_read = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=self.new_meta,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 15,
            verification_source="par07_independent_tls_probe",
        )
        self.assertEqual(stale_read["state"], "verification_mismatch")
        self.assertIn("stale_readback_before_activation", stale_read["verification"]["reasons"])

        ok = cert_replacement.verify_post_restart_readback(
            record,
            observed_certificate=self.new_meta,
            observed_target_id="srv-x10-01",
            observed_at=NOW_TS + 25,
            verification_source="par07_independent_tls_probe",
        )
        self.assertEqual(ok["state"], "verified")

    def test_secret_guard_rejects_leaked_key_in_serialization(self):
        with self.assertRaises(ValueError):
            cert_replacement.serialize_rotation({"private_key_pem": "-----BEGIN PRIVATE KEY-----"})


if __name__ == "__main__":
    unittest.main()
