# Management console

The video stage has a source selector: Auto runs capture while the BMC console connects and switches after its first drawn frame; Capture keeps the capture stream; BMC retries readiness and its viewer. When the BMC is busy or fails before drawing, capture remains visible. This does not prove remote mouse input is healthy.

A connected BMC session has completed the handshake. The viewer waits up to 20 seconds
for a complete frame before showing it. The empty stage distinguishes no decoded video
updates from partial updates that never yielded a complete picture. A sleeping display
has its own Wake state. A preview on the dashboard may be cached or come from a separate
BMC screenshot request. It does not establish that live video is flowing. When HDMI is
cabled to a different machine, it cannot serve as a fallback for this server.

`web/index.html` is the management console for the hub. The hub is meant for day-to-day management of a server, not only recovery: it prefers the BMC when one is verified and answering, and otherwise works as an IP-KVM through its own video capture, emulated input and front-panel pins. It follows the layout in `plans/13-frontend-gui/`: a top bar with live status, the video stage on the left, and the console beside it. Below 1100 px the console becomes a drawer opened from the top-bar button. It is plain HTML, CSS and JavaScript served by kvm-web; there is no build step and no third-party dependency.

## Layout

| Area | Contents |
|---|---|
| Top bar | Target identity from the latest reviewed inventory, status pills (attention count, power, video, netboot, and BMC when verified), signed-in user, sign out, console toggle. |
| Stage | WHEP video, HID capture overlay, connection state, frame heartbeat, KVM address, and a short-lived capture link for another WHEP-capable player. The link is copied on request, requires a signed-in session to issue, and must be used within its stated lifetime. |
| Overview | "Needs attention" lists only observed problems (unreachable or stale BMC, flagged BMC sensors, missing video on a target that is not off, a failed netboot change, a boot catalog kvm-web did not load, unavailable keyboard and mouse output, a confident memory finding) and is otherwise a single all-clear line. "Managed via" states whether the BMC or the IP-KVM fallback is in use. Then one row per subsystem with what was observed and its source, plus the suggested first test. Rows open the matching section. |
| Control | Power on, shut down, power cycle, reset, state-independent button press, CMOS clear, input settings. When the BMC offers power control these go through it, follow its power state, and add Force off. |
| Boot | Netboot state and toggle, boot catalog, the five ways to add a boot source, rescue work-storage preparation checks. |
| Media | USB virtual media and USB passthrough. |
| Inventory | Reviewed DMI snapshots with their identity fields; import form. |
| BMC | Fan control (mode, profile, per-zone duty with the reason, unstable-fan warnings, recent decisions; `docs/FANS.md`), cached sensors with a one-hour trend line each, and events. Shown when `KVM_BMC_VERIFIED=1`. Otherwise it shows only when `/hub/api/fleet` lists exactly one named server, and then has that server's sensors and events from the hub, with no trend lines or fan control. |
| Thermal | The thermal camera's false-colour preview (polled about once a second), its colour scale, named regions drawn over it with their temperatures and states, and Save snapshot for operators (`docs/THERMAL-CAMERA.md`). Shown only when the `kvm-thermal-camera` service is on. |
| Diagnose | Memory findings (EDAC draft, record form, history with a Resolve action) and the maintenance report download. |
| Activity | Audit history, and the hub monitor's recent raised and cleared alerts. |

## Scripts

| File | Role |
|---|---|
| `console_status.js` | The one status poller. Reads `/api/agent/observation` every 3 s and `/api/auth/me`, `/api/netboot`, `/api/netdisk/status`, `/api/inventory`, `/api/audit?limit=1` and (when verified) `/api/bmc/health` every 15 s, then publishes a `console:status` event. Identity reads bypass the short shared cache and out-of-order older answers are discarded. Other views request an immediate refresh with a `console:refresh` event. |
| `overview.js` | Renders the Overview rows, the triage card and the rescue storage checks from `console:status`. |
| `triage_rules.js` | The console copy of `agent/triage.py`. Both are tested against `agent/triage-cases.json`. |
| `power_controls.js` | Control tab actions and the shared confirmation dialog. |
| `edac_finding.js` | Turns a pasted `rescue-edac` snapshot into a draft memory finding. |
| `memory_findings_ui.js`, `inventory_ui.js`, `bmc_monitoring.js`, `thermal_camera.js`, `audit.js`, `video_health.js`, `panel_tabs.js` | One view each. |
| `app.js` | Video, HID capture, USB media and the boot catalog (the original KVM client). |

## Keeping it light

The console is meant to run all day on a modest laptop or next to the video stream, so it stays cheap:

- Flat styling: solid colours, no blur, translucent "glass" panels, drop shadows or transitions. The only animation is the loading spinner, which is off under reduced motion.
- One background poller (`console_status.js`). Video frame health comes from the observation it already reads rather than its own request.
- The BMC and Activity tabs poll only while they are on screen and refresh the moment they are opened. BMC trends are refetched at most every 30 s, the rate the sidecar records them. Nothing polls while the browser tab is hidden.
- Lists and Overview rows are rebuilt only when their data changed, so an idle console mostly updates a timestamp.
- Video reconnects back off from 1 s to 30 s and wait while the browser tab is hidden; the hub address is looked up once.
- Mouse motion is batched to one message per 8 ms (see `docs/HID-LINK.md`), in absolute pointer mode too. The lock-key note in the video bar and the absolute pointer option come from the observation the poller already reads.
- On the hub, the polled endpoints stay cheap as data grows: `/api/audit` reads backwards from the end of the log and stops once it has enough entries, and the log rotates at 16 MiB (`KVM_AUDIT_MAX_BYTES`). `/api/inventory` reuses its parsed snapshot until the file changes.

With the console idle on Overview this is about 48 requests a minute, down from about 116 (the BMC view used to poll its four endpoints every 5 s from any tab, and video health had its own 3 s poll).

## Power and CMOS

Power actions use the BMC when it is verified, answering, fresh and reports `powerControl`; the Control tab then shows the BMC's power state and offers Force off. Otherwise, and always for the raw button press and CMOS clear, they use the hub's pins. If the BMC stops answering the controls fall back to the pins on the next status update.

Every action opens a confirmation dialog before any request is sent. Power on, shut down and cycle are enabled only for the power state that makes sense, and all three are disabled while the power LED sense line is unknown; "Press power button" and reset stay available. Server refusals such as `already_on`, `state_unknown` or `not_configured` are shown in plain language.

On a named server's console (`#console=<name>`) these controls follow the capture rule: they are off unless the rack layout marks that server as the machine the hub is cabled to, and they use only the hub's pins, because the page cannot tell which server the BMC sidecar watches. Switching server cancels an open confirmation. Per-server BMC power is on the Servers page.

CMOS clear is offered to administrators only. The operator types `CLEAR CMOS`, the console requests a one-time token from `POST /api/auth/confirm`, and sends it to `POST /api/cmos-clear`. The server remains the authority: it checks the role, the token and that the power LED reads off.

### Role changes while the page is open

The browser generation is only a staleness guard; it never grants authority. `console_status.js` re-reads `/api/auth/me` with the slow status refresh and `power_controls.js` captures the current generation when a confirmation opens.

| Transition or late answer | Console behavior |
|---|---|
| No current identity answer | Power controls stay disabled; CMOS clear stays disabled. |
| Admin/operator becomes viewer, or the signed-in user changes | The generation changes, any open confirmation closes as cancelled, no captured confirmation can dispatch, and every power control disables. |
| Viewer becomes operator/admin again | Only a fresh `/api/auth/me` answer repaints the controls for that role. |
| A mutation receives 401 | The pending generation expires, the dialog closes, controls disable, and the page goes to login. |
| A mutation receives 403 | The pending generation expires, the dialog closes, controls disable, and a status refresh re-reads `/api/auth/me`; they remain disabled until that fresh answer proves a control role. |
| A mutation succeeds late after the identity changed | The answer is discarded: no success repaint, follow-up mutation or stale refresh is dispatched. |
| An older overlapping identity poll succeeds after a newer one | The older answer is ignored and cannot restore the prior role. |

Outstanding browser checks: repeat sign-out, demotion and delayed-answer cases in a real browser against the deployed product path; the offline suite uses DOM doubles and does not exercise modal-focus behavior or real network timing.

## What the console does not claim

- An empty attention list means no fault was observed, not that the machine is healthy. The list is computed in the browser from the latest poll. Notifications to people who do not have the console open come from the hub monitor (`docs/MONITOR.md`); the Overview's Monitor row says whether it is running and whether its last delivery worked, and a confident memory finding stays listed until it is resolved on the Diagnose tab.
- The X9 BMC console relays video and input through the hub. Other vendors' remote consoles are not implemented. Power goes through the BMC only when its sidecar has power actions enabled.
- Status rows report what an endpoint returned. Unknown stays unknown; a missing power LED line is not shown as "off".
- The suggested first test is a deterministic rule result. Nothing is run automatically.
- Rescue storage rows are preparation checks on the Pi. Target mount and persistence are never shown as verified by the console.
- A memory finding is recorded evidence. An EDAC draft is capped below certainty and is only recorded when the operator submits the form.

## How one viewer's identity follows it from selection to takeover or expiry

BMC video moves through three hands — the dashboard (`web/app.js`), the console
page (`web/bmc-console.html`) and the frame sharing (`web/console_frames.js`) —
and each hand re-validates who it is acting for before consuming anything:

- **Selection.** `app.js` keeps a monotonic `selection` counter, captured before
  every asynchronous step. A readiness answer that arrives after the picker
  moved on is discarded unread: it keyed its result under the server it asked
  about, so a late 200 for one server can never open — or close — another's
  console. A recheck timer fires only while the selection it was scheduled for
  is still current.
- **Load generation.** Each load of the console page carries a number in its
  URL fragment. The dashboard consumes a `bmc-video` report only when its load
  is the current one and it came from the frame's own window at the same
  origin, so an unloaded page's late "connected" or "busy" changes nothing.
- **Viewer handle.** Inside the console page every callback — connect, first
  frame, screen-off, invalidation, close — first checks `viewer !== current`:
  a replaced viewer's dying events cannot end or corrupt its successor. Only a
  page's first connection asks the bridge for a takeover; a retry never does,
  so a newcomer refused by the incumbent's bridge does not displace it.
- **Frame sharing.** A frame is uploaded only under the server the console was
  showing when encoding began. If the operator switched servers, reloaded the
  same console, or the canvas was invalidated (display asleep, session dropped,
  another viewer took over) before the JPEG finished, the encoded bytes are
  dropped and reach neither server's endpoint. The close-time copy is the one
  exception: captured atomically as the console leaves, it is still sent under
  the server it showed. The hub's 403 ends sharing for the page entirely.

`tests/frontend/console_frames.test.cjs` exercises the sharing hand end to end
(server switch, same-server reload, invalidation, expiry, refusal, overlapping
ticks); `tests/frontend/app.test.cjs` covers the selection hand (late readiness
after a picker switch, two eligible servers with no default) and
`tests/frontend/bmc_console.test.cjs` the viewer hand (first-attempt takeover,
denied newcomer, handle validation on every callback).

## Testing

The Monitoring tab lists individual DIMM temperatures above the full sensor
list only when a BMC sensor name contains a slot-like DIMM label and the
reading has a Celsius unit. It orders those readings hottest first and keeps
the BMC's reported status. If the BMC provides no such reading, the tab says
so; it does not estimate per-DIMM temperatures from other sensors.

`make test-frontend` runs every view against DOM doubles (`tests/dom_double.cjs`), including the confirmation and CMOS flows in `tests/console_ui.test.cjs`. These do not replace a look in a real browser at 1280 px and at phone width after layout changes.
