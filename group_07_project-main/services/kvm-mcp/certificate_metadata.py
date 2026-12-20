"""Metadata-only X.509 certificate inspection behind the redacting read boundary."""

from datetime import datetime, timezone

import read_adapter

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import NameOID
except ImportError:  # the adapter reports this explicitly instead of failing at import time
    x509 = None
    hashes = None
    NameOID = None


OPERATION = "certificate_metadata"

ALLOWLIST = {
    "identity": {
        "subject": {"common_name": True, "organization": True},
        "issuer": {"common_name": True, "organization": True},
        "subject_alt_names": [{"type": True, "value": True}],
        "serial_number": True,
    },
    "fingerprint_sha256": True,
    "validity": {"not_before": True, "not_after": True, "status": True},
}
REQUIRED = ("fingerprint_sha256", "validity.not_before", "validity.not_after", "validity.status")


def _parser():
    if x509 is None or hashes is None or NameOID is None:
        raise read_adapter.ReadFailure("unsupported", "capability_absent")
    return x509


def _load_certificate(data):
    """Parse one PEM or DER X.509 certificate, never retaining the encoded bytes."""
    x509_module = _parser()
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
    else:
        raise read_adapter.ReadFailure("unsupported", "unsupported_format")

    if b"PRIVATE KEY-----" in raw:
        raise read_adapter.ReadFailure("unsupported", "unsupported_format")
    stripped = raw.strip()
    if stripped.startswith(b"-----BEGIN"):
        first_line = stripped.splitlines()[0] if stripped.splitlines() else b""
        if first_line != b"-----BEGIN CERTIFICATE-----":
            raise read_adapter.ReadFailure("unsupported", "unsupported_format")
        if raw.count(b"-----BEGIN CERTIFICATE-----") != 1 or raw.count(b"-----END CERTIFICATE-----") != 1:
            raise ValueError("certificate input must contain exactly one PEM certificate")
        return x509_module.load_pem_x509_certificate(raw)
    return x509_module.load_der_x509_certificate(raw)


def _name_summary(name):
    output = {}
    for key, oid in (("common_name", NameOID.COMMON_NAME), ("organization", NameOID.ORGANIZATION_NAME)):
        values = name.get_attributes_for_oid(oid)
        if values:
            output[key] = values[0].value
    return output


def _alternative_names(certificate):
    try:
        extension = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        return []
    names = []
    for name in extension.value:
        if isinstance(name, x509.DNSName):
            names.append({"type": "dns", "value": name.value})
        elif isinstance(name, x509.IPAddress):
            names.append({"type": "ip", "value": str(name.value)})
        elif isinstance(name, x509.RFC822Name):
            names.append({"type": "email", "value": name.value})
        elif isinstance(name, x509.UniformResourceIdentifier):
            names.append({"type": "uri", "value": name.value})
    return names


def _utc(day):
    return day.replace(tzinfo=timezone.utc)


def _iso(day):
    return _utc(day).isoformat().replace("+00:00", "Z")


def _validity_status(not_before, not_after, observed_at):
    if observed_at is None:
        return "unknown_time"
    try:
        instant = datetime.fromtimestamp(float(observed_at), timezone.utc)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("observation time must be a POSIX timestamp or None") from error
    if instant < _utc(not_before):
        return "not_yet_valid"
    if instant > _utc(not_after):
        return "expired"
    return "current"


def inspect_certificate(data, observed_at):
    """Return the public identity summary and validity state for one certificate.

    `observed_at` must be supplied explicitly. Passing `None` means there is no
    trusted observation time; the certificate can still be identified but its
    temporal status remains `unknown_time`.
    """
    certificate = _load_certificate(data)
    not_before = certificate.not_valid_before
    not_after = certificate.not_valid_after
    return {
        "identity": {
            "subject": _name_summary(certificate.subject),
            "issuer": _name_summary(certificate.issuer),
            "subject_alt_names": _alternative_names(certificate),
            "serial_number": format(certificate.serial_number, "x"),
        },
        "fingerprint_sha256": certificate.fingerprint(hashes.SHA256()).hex(),
        "validity": {
            "not_before": _iso(not_before),
            "not_after": _iso(not_after),
            "status": _validity_status(not_before, not_after, observed_at),
        },
    }


def adapt_certificate_metadata(read, *, server, driver, source, observed_at,
                               permitted=True, supported=True):
    """Read and inspect certificate metadata through the shared bounded result shape."""
    def parsed():
        return inspect_certificate(read(), observed_at)

    parser_available = x509 is not None and hashes is not None and NameOID is not None
    return read_adapter.adapt_read(
        OPERATION,
        parsed,
        server=server,
        driver=driver,
        source=source,
        allowlist=ALLOWLIST,
        required=REQUIRED,
        permitted=permitted,
        supported=supported and parser_available,
        clock=lambda: observed_at,
    )
