# BMC Certificate Replacement Model (ADM04)

`services/kvm-hub/cert_replacement.py` implements the offline certificate
replacement planning, validation, and post-restart verification model for plan
card **ADM04** (`plans/AGENT-TASKS-2026-12-19.md#adm04`). It reuses the PAR07
public metadata view (`services/kvm-mcp/certificate_metadata.py`) and supplies
no live upload, restart, or execution transport.

## Design Boundaries

1. **Local validation (`validate_certificate_pair`)** — Parses one PEM/DER
   certificate and one PEM/DER private key in memory using `cryptography`.
   Checks public-key equality, intended DNS/IP SAN (or CN fallback) identity,
   inclusive validity window against an explicit `observed_at` timestamp,
   minimum remaining lifetime, and maximum validity span. Private key bytes,
   passphrases, and raw certificate bytes are dropped before returning.
2. **Reviewed activation intent (`plan_activation`, `approve_activation`)** —
   Binds the validated public summary (`after`) to the observed current device
   certificate (`before`), target ID, upstream revision, freshness window,
   operator recovery owner/path, principal, and expiry via a canonical SHA-256
   `confirmation_digest`. Rejects stale device reads, missing recovery
   metadata, tampered envelopes, wrong principals, expired approvals, and
   replayed digests.
3. **Independent post-restart verification (`verify_post_restart_readback`)** —
   Success (`verified`) is recorded only after an independent post-restart
   PAR07 readback confirms the target ID, expected fingerprint, intended
   identity, and `current` validity strictly after activation/restart.

## Rotation States and Recovery Owner

| State | Meaning | Next allowed transitions | Recovery owner action |
|---|---|---|---|
| `validated` | Local cert/key pair passed cryptographic, identity, and validity checks | `planned` | None (not yet planned) |
| `planned` | Reviewable activation envelope created with `confirmation_digest` | `approved`, `aborted` | Verify `recovery.owner` and `recovery.path` before approving |
| `approved` | Exact confirmation digest approved by matching principal before expiry | `activating`, `aborted` | Ready for future supervised execution path |
| `activating` | Activation in flight; BMC HTTPS restart expected | `awaiting_verification`, `interrupted` | Monitor out-of-band reachability |
| `interrupted` | Upload/restart interrupted (`auto_retry_allowed: false`) | `verified`, `verification_mismatch`, `recovery_required` | Do **not** auto-retry; run independent PAR07 probe |
| `awaiting_verification` | Restart completed; awaiting independent TLS metadata readback | `verified`, `verification_mismatch`, `recovery_required` | Run independent PAR07 probe after restart |
| `verified` | Independent post-restart readback matched intended fingerprint, identity, and `current` validity | Terminal | Record completion |
| `verification_mismatch` | Readback returned old/unexpected fingerprint, stale timestamp, or invalid cert | Manual re-plan | `recovery.owner` inspects board via `recovery.path` before any new plan |
| `recovery_required` | Target unreachable or target identity mismatch after restart | Manual recovery | `recovery.owner` restores access via `recovery.path` (e.g., IPMI LAN / serial / physical console) |
| `aborted` | Denied plan or rejected approval | Terminal | Fix rejection reasons and create a fresh plan |

## Secret Hygiene Invariants

- Private key bytes, passphrases, and raw PEM/DER blobs are never stored in
  validation reports, activation plans, approval records, or history entries.
- `contains_secret_material` and `serialize_rotation` fail closed with
  `ValueError` if any secret key name, raw bytes object, or PEM marker appears
  anywhere in serialized output.
- Offline tests (`tests/test_cert_replacement.py`) generate disposable keys in
  memory; no static keys or live BMC endpoints exist in the repository.

## Evidence Status

- **Offline fixture evidence only** (`tests/test_cert_replacement.py`). Not
  deployed or Live-verified on real hardware.
