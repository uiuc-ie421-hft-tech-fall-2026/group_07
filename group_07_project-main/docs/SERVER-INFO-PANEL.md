# Server information panel

The Servers page, focused on one server, shows a Server information panel (`web/server_info.js`,
mounted at `#server-info-panel` in `web/servers.html`). It reads only the hub's named PAR10
routes — `inventory/bmc/<server>`, `bmc/<server>/boot-device`, `bmc/<server>/network`,
`bmc/<server>/users` and `bmc/<server>/sensors` — and renders one independent section per
domain: System, Boot override, Management network, BMC accounts, Fans.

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
hidden. One submission at a time; viewers never see the form.

## Further adapters to register

The panel is the display half of PAR10's narrow gateway. As more PAR02 adapters land
(storage PAR16, power detail PAR17, identity policy PAR08, POST codes PAR18, thresholds
PAR09, clock/event destinations PAR04, service policy PAR06), each gets a named route in
`services/kvm-hub/hub.py` beside the existing three, a role-policy row in
`tests/role_route_matrix.json`, and one more domain entry in `DOMAINS` here — same states,
same generation tracking, same field-by-field rendering.
