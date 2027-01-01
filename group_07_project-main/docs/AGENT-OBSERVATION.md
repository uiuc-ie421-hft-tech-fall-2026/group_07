# Agent observation

Authenticated `GET /api/agent/observation` returns an observation timestamp, the current GPIO power LED state and source, and video heartbeat health. It reads existing signals and performs no control action. Missing video produces `ok: false` with a null age. `video_health` also separates the configured capture mode (`local`, `remote`, `webcam`, or documented `unknown`) from heartbeat freshness (`fresh`, `stale`, `missing`, or `unknown`); see `docs/VIDEO-HEALTH.md`. `hardware.capture_device` remains only the local `/dev/video*` probe: it is not evidence that remote capture is absent or healthy. `input` reports which keyboard and mouse transport is selected (`gadget` or `uart`) and whether that transport is affirmatively ready. Its `evidence` table separates configured binding, host attachment, local transport state, transport readiness, the last valid emulator report and target-side input effect; unknowns stay null and a target effect is currently always unobserved. For the gadget, readiness needs the binding, controller, local endpoints and an actively configured host state — open endpoints alone are not enough. For the input emulator, readiness still needs a fresh status frame saying the target enumerated it and the emulator hears the hub, with `state` naming what is missing and `emulator` carrying that status (firmware version, lock-key LEDs, absolute pointer); see `docs/HID-LINK.md`. The power reading comes from a background sampler that refreshes it every second while anyone is polling, so this request never waits on the LED; interlocks always read it fresh. `action_in_progress` names the slow hardware action running now (`"power cycle"`, `"image mount"`, …) or is `null`; see `docs/GPIO.md`. `memory_finding` is the latest stored finding with its `recorded_at` and `recorded_by`, or `null`; it is recorded evidence, not a live measurement. BMC health is not included here: the console adds `bmc_health` from the authenticated `/api/bmc/health` proxy when the BMC is verified.

The JSON shape can be passed directly to `agent/triage.py` for an offline first-test recommendation (`triage.py -` reads it from standard input). The console applies the same rules in `web/triage_rules.js` and shows the result on the Overview tab. A recommendation is not a diagnosis and does not run the test. The endpoint does not create an agent session or call a model.

The hub's supervised playbook previews the first test against the same live
BMC context it will use when the operator starts it. For a single configured
BMC, it can run a read-only sensor check followed by an operator-triggered
event-log check (or the reverse). It repeats each read, comparing sensor
warning states rather than raw numeric drift. After the checks, the operator
can recheck the first observation; unchanged, changed, and inconclusive
describe observations, not whether a repair occurred. Session steps and the
latest outcome persist across hub restarts. A restart during a test, recheck or image inspection retries nothing: the session loads as needing an operator, or stays taken over, with the restart as its reason. A manual rescue EDAC test remains
an operator task and is never run by the hub agent.

The console UI keeps the same workflow on the displayed machine. When the
address hash selects `#console=<server>`, the status poll asks the preview
route for that server and serializes overlapping preview replies. Before the
first click the panel names the target, proposed test, evidence scope and
observation time; start echoes the selected server and endpoint revision.
Changing the displayed server clears the actionable preview and any in-flight
UI action generation, so a late result from the previous machine is discarded.
A session bound to another machine (or an older session with no target
binding) remains visible only as inert history until its machine is selected
again. Taking over increments that generation, cancelling a pending follow-up
response in the browser. Manual rescue EDAC steps are labelled manual-only.
The bare console route keeps the legacy single-target behavior. These browser
guards do not replace the hub's target and endpoint checks, which remain
authoritative.

The supervised session also offers **Inspect fresh frame with agent**. An
operator click sends one recent capture JPEG or PNG (at most 2 MiB) to the
configured model for a read-only interpretation. The snapshot endpoint rejects
stale or absent frames. The session stores only the model's text or an
unavailable/inconclusive status, never the image bytes. This does not diagnose
or repair the BMC viewer; when capture hardware has no frame, the result is
unavailable and no model request is made.
