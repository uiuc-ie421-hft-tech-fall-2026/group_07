# BMC certificate metadata reads (PAR07)

`services/kvm-mcp/certificate_metadata.py` is a dedicated read adapter for
inspecting one X.509 certificate without changing TLS connection verification.
It uses the established `cryptography` X.509 parser; `install.sh` now installs
`python3-cryptography`. If the parser is absent on an older installation, the
adapter returns `unsupported`/`capability_absent` rather than failing import or
falling back to ad-hoc parsing.

The result keeps only this allowlisted public summary:

- subject and issuer common name/organization;
- DNS, IP, email and URI subject alternative names;
- serial number and SHA-256 fingerprint;
- UTC `not_before`/`not_after` validity bounds and the evaluated validity status.

The encoded certificate is never copied into the result. PEM and DER X.509
certificates are accepted. Non-certificate PEM objects, private-key material
and other input types return `unsupported`/`unsupported_format`; malformed
certificate bytes return `unavailable`/`malformed_response`. Fixtures must be
public certificates only and must not include private keys.

## Expiry display semantics

Validity times are displayed as UTC ISO-8601 strings. The X.509 bounds are
treated as inclusive: an observation exactly at `not_before` or `not_after` is
`current`. The status is one of:

- `current` — the explicit observation time is inside the inclusive window;
- `not_yet_valid` — it is before the window;
- `expired` — it is after the window;
- `unknown_time` — no trusted observation time was supplied.

Callers pass the observation time explicitly. A display must not silently use
its own local clock when presenting a freshness or expiry conclusion; if no
trusted time is available, it should display the window with `unknown_time`.

## Rotation prerequisite

Certificate replacement is deliberately not part of this read. A future
rotation flow needs a separate reviewed write path that validates a certificate
and matching key without serializing private material, confirms the target and
activation intent, then independently rereads this public metadata after the
change. The fixed fingerprint and validity summary from this adapter are the
baseline for that post-change verification.
