"""Read-only retrieval of a BMC HTTPS certificate through its own TLS handshake.

The certificate a BMC presents is inventory: this probe connects, completes
one handshake with certificate verification disabled — verification is a
separate trust decision, and an expired, self-signed or mismatched
certificate is exactly what inventory must still see — captures the peer
certificate in DER, and summarizes it through certificate_metadata. Nothing
is written, no credentials are sent, and at most one handshake is attempted
per call.

Outcomes are deliberately distinct: "unreachable" (no TCP service),
"timeout" (the handshake did not finish in time), "handshake_refused" (the
listener is not TLS or rejects the offered parameters), "no_certificate"
(the handshake completed without a peer certificate) and "ok". None of them
is ever conflated with another, and an unreachable host is never reported as
a missing certificate.

Chain depth is honest about the runtime: Python before 3.13 exposes only the
leaf through getpeercert; where get_unverified_chain exists every presented
certificate is inspected. The leaf is always first.
"""

import socket
import ssl
import time

import certificate_metadata


OPERATION = "certificate_chain_probe"


def _context():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    # Inventory must see whatever the BMC offers, including old firmware whose
    # only cipher or protocol is deprecated. The probe writes nothing and
    # sends no credentials, so a weak handshake exposes nothing.
    context.set_ciphers("ALL:@SECLEVEL=0")
    try:
        context.minimum_version = ssl.TLSVersion.TLSv1
    except (ValueError, AttributeError):
        pass
    return context


def _chain_der(ssl_socket):
    """The presented chain in DER, leaf first, within the runtime's capability."""
    get_chain = getattr(ssl_socket, "get_unverified_chain", None)
    if get_chain is not None:
        try:
            chain = []
            for certificate in get_chain():
                # 3.13 exposes DER bytes directly; backports may wrap them.
                if isinstance(certificate, (bytes, bytearray)):
                    chain.append(bytes(certificate))
                elif hasattr(certificate, "public_bytes"):
                    chain.append(bytes(certificate.public_bytes()))
            if chain:
                return chain
        except (ssl.SSLError, ValueError, TypeError, AttributeError):
            pass
    leaf = ssl_socket.getpeercert(binary_form=True)
    return [leaf] if leaf else []


def probe_certificate(host, port=443, timeout=5.0, now=None):
    """Probe one endpoint once and report the presented certificate inventory.

    `now` overrides the observation clock (tests); real callers leave it None
    and the probe stamps its own handshake moment, which is the honest
    observation time for a live read. The host is addressing input from the
    caller's own inventory and is echoed only as the probed endpoint identity.
    """
    clock = time.time if now is None else now
    observed_at = clock()
    report = {"operation": OPERATION, "outcome": None, "observed_at": observed_at,
              "endpoint": {"host": str(host), "port": int(port)}, "certificates": [],
              "chain_complete": False, "detail": None}
    deadline = observed_at + max(0.5, float(timeout))
    try:
        tcp = socket.create_connection((str(host), int(port)), timeout=max(0.5, deadline - clock()))
    except socket.timeout:
        report.update(outcome="timeout", detail="tcp_connect")
        return report
    except (ConnectionRefusedError, socket.gaierror, OSError) as error:
        report.update(outcome="unreachable", detail=type(error).__name__)
        return report
    try:
        tcp.settimeout(max(0.5, deadline - clock()))
        try:
            with _context().wrap_socket(tcp, server_hostname=str(host)) as tls:
                chain = _chain_der(tls)
        except socket.timeout:
            report.update(outcome="timeout", detail="tls_handshake")
            return report
        except ssl.SSLError as error:
            report.update(outcome="handshake_refused", detail=str(error.reason or "ssl_error"))
            return report
    finally:
        try:
            tcp.close()
        except OSError:
            pass
    if not chain:
        report.update(outcome="no_certificate")
        return report
    observed_at = clock()
    report["observed_at"] = observed_at
    certificates = []
    for position, der in enumerate(chain):
        summary = certificate_metadata.inspect_certificate(der, observed_at)
        summary["position"] = position
        summary["role"] = "leaf" if position == 0 else "intermediate"
        certificates.append(summary)
    report["certificates"] = certificates
    report["chain_complete"] = len(chain) > 1
    report["outcome"] = "ok"
    return report
