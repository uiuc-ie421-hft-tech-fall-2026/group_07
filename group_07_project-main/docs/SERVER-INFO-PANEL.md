# Server information panel

The Servers page, focused on one server, shows a Server information panel (`web/server_info.js`,
mounted at `#server-info-panel` in `web/servers.html`). It reads only the hub's named PAR10
routes — `inventory/bmc/<server>`, `bmc/<server>/boot-device`, `bmc/<server>/network`,
`bmc/<server>/users` and `bmc/<server>/sensors` — and renders one independent section per
domain: System, Boot override, Management network, BMC accounts, Fans.

## Fans: readback vs last requested, ownership, guarded writes (PAR14)

The fan domain reads `GET /hub/api/bmc/<server>/fan-status`, which augments the driver's
`get_fan_status` with the gateway's sidecar ownership probe and write-eligibility verdict.

- **Mode** is always a readback. **Zone duty** is a readback only where the firmware reports
  one (X10); X9 cannot report duty, so its number renders as *last requested, not readback* —
  it is what this hub last asked for, never a measurement. An unreadable or unknown duty says
  so in words rather than inventing zero.
- **Automatic controller** rows state the ownership evidence: engaged on this target (manual
  writes would compete), not writing to this target, or unknown because the sidecar did not
  answer. Unknown ownership is never permission.
- **Write eligibility** is computed once, server-side (`fan_write_eligibility`), and the
  panel's controls render dead with exactly those reasons: ownership unknown, controller
  owns this target, damaged ownership evidence, missing fan telemetry, missing mode or duty
  readback. Writes additionally require the operator role, the exact target-bound confirmation
  echo, and the reviewed-state echo re-checked under the hub's fan lock. The matrix of roles,
  gates and audits lives in `docs/ROLE-ROUTE-COVERAGE.md`; a duty write is an acknowledged
  command, not a measurement — the after-write comparison belongs to the readback row.

States per section: loading, rows with an age note ("N s ago from the BMC via the hub"),
empty, denied (401 sign-in-again, or 403 explained from the route's role policy — users is
admin-only, network operator-only), unsupported (409, the driver cannot answer), error
(anything else, bounded). One failed section never blanks the others.

Two invariants are pinned by tests in `tests/server_info_ui.test.cjs`:

- Every load is generation-tracked. A slow reply for server A resolving after the operator
  switched to server B is dropped before it can touch the view — no A row can appear in B.
- Rows are built field by field from a reviewed key list. Driver keys outside the schema never
  render, so no credential-shaped value could ever reach the panel even if a future driver
  emitted one. The users read carries account metadata only; the tools themselves have no
  passwords.

Restricted data disappears when the session loses the role: a refresh after revocation gets
403 from the hub and the section replaces its rows with the denial explanation. The panel
never decides access from a cached client-side role copy — it always asks the hub.

## Boot editing (PAR12)

Under a successful boot read, a session the fleet marked able to control gets the edit form:
canonical device list, persistent and EFI checkboxes, one "Review and apply" button. The
confirm dialog names server, BMC address, device, persistence and firmware mode and states
that applying never restarts the server. The POST carries the reviewed echo — exactly the
state the panel displays, since the display is the review — and the hub re-validates it
against a live re-read. A 409 refreshes the domain instead of retrying, so the operator
always reviews the state that is actually current. Readback mismatches are displayed, never
hidden, and a write the BMC accepted but that could not be read back is shown as sent but
unconfirmed, not as failed. One submission at a time; viewers never see the form.

## Further adapters to register

The panel is the display half of PAR10's narrow gateway. As more PAR02 adapters land
(storage PAR16, power detail PAR17, identity policy PAR08, POST codes PAR18, thresholds
PAR09, clock/event destinations PAR04, service policy PAR06), each gets a named route in
`services/kvm-hub/hub.py` beside the existing three, a role-policy row in
`tests/role_route_matrix.json`, and one more domain entry in `DOMAINS` here — same states,
same generation tracking, same field-by-field rendering.
