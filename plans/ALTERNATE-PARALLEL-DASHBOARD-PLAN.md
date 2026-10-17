# Alternate Plan: Maintenance, Control, and Diagnostics Dashboard

## Status and relationship to the existing plan

This is an alternate delivery plan alongside the original build order in
[README.md](README.md) and scope in [SEMESTER-MVP.md](SEMESTER-MVP.md). It records
the agreed dashboard framing, dependency order, and parallel workstreams without
dates or effort estimates. It does not replace the original plan or change code.

The product is a unified dashboard for inspecting, controlling, maintaining, and
diagnosing one machine through a Raspberry Pi, including supported functions
when the target operating system is unavailable. Recovery is one dashboard
workflow. The dashboard must also be useful for routine inspection and maintenance.

[API-CATALOG.md](API-CATALOG.md) and [ARCHITECTURE.md](ARCHITECTURE.md) remain the
implementation contracts. This alternate plan changes delivery priorities, not
existing API paths or security requirements. Clock and JTAG APIs are not yet
specified; define their contracts and update the affected architecture and GUI
documents together before integrating them.

## Delivery boundaries

- Support one actual target motherboard/BMC configuration first.
- Reuse the existing KVM, USB media, NBD, auth/audit, and GPIO implementations.
  Validate feature-branch work before treating it as complete. The GPIO feature
  branch already includes the auth branch's baseline; review their ancestry
  before integrating changes.
- Preserve working video, HID, virtual media, and remote controls throughout.
- Start with one Alpine rescue image and NFS persistence. Defer additional
  distributions and iSCSI until that workflow works.
- Build the dashboard incrementally with the backend, using clearly identified
  mock fixtures while APIs are being implemented.
- Show supported capabilities, missing data, stale readings, and diagnostic
  uncertainty explicitly. Host-dependent measurements may be unavailable when
  the target OS is down.
- Keep clock and JTAG as project tracks, with hardware feasibility checked early.
  Unsupported hardware produces documented findings and does not block other work.
- Add assisted troubleshooting after the underlying observations and controls
  work through direct human operation.

## Dependency order

This order identifies prerequisites and integration checkpoints. Independent
work can proceed in parallel through the workstreams below.

| Order | Build | Completion evidence |
|---|---|---|
| 1 | Establish the baseline | Existing KVM functions verified; hardware inventory and BMC, sensor, clock, and JTAG capability matrix recorded. |
| 2 | Consolidate secure controls | Authenticated video/control, power/reset, state sensing, session handling, TLS, and action audit work together. Unauthenticated control is rejected. |
| 3 | Build the dashboard foundation | Overview, remote console, control panel, and activity history support the existing KVM workflow. |
| 4 | Add inventory and monitoring | Available BMC sensors, event logs, hardware identity, connection health, trends, and stale-data indicators are integrated. |
| 5 | Add rescue boot | Operator can select and boot the Alpine rescue environment through PXE/iPXE from the dashboard; existing USB media still works. |
| 6 | Add maintenance diagnostics | Selected memory/storage checks produce structured findings, evidence, component labels where supported, and an exported session report. NFS retains selected session data across reboot. |
| 7 | Integrate clock diagnostics | Supported timing sources, synchronization state, offset/drift measurements, and one documented synchronization procedure are visible and verifiable. |
| 8 | Integrate JTAG diagnostics | One supported target/probe combination provides connection status, logs, and a small allowlist of verified diagnostic operations. |
| 9 | Add assisted troubleshooting | One supervised playbook recommends a useful next test, explains evidence, uses the same APIs as the operator, supports takeover, and verifies the outcome. |
| 10 | Finish the integrated demonstration | Installation and complete workflows are reproducible, failures are exercised, and another operator can repeat the demonstrations. |

## Parallel workstreams

Workstreams are areas of responsibility, not a required team size. Assign clear
owners for shared backend handlers, configuration, and API contracts.

| Track | Independent work | Integration dependencies |
|---|---|---|
| Dashboard | Layout, navigation, console integration, charts, and capability-driven panels using mock fixtures. | Stable API contracts, then real backend data and end-to-end tests. |
| Controls and security | Existing auth/GPIO integration, power/reset, sessions, audit, TLS, and protected video/control access. | Shared contracts, hardware validation, and dashboard wiring. |
| Monitoring and hardware diagnostics | BMC discovery, inventory, sensors/logs, clock investigation, JTAG feasibility, and supported adapters. | Hardware access, reference/probe availability, backend contracts, and normalized results. |
| Boot and maintenance | Standalone PXE, Alpine rescue image, NFS persistence, and diagnostic scripts. | Boot/media APIs, dashboard selection, inventory reporting, and evidence retention. |

## Parallel delivery waves

### Wave 1: Establish foundations

Proceed together:

- Validate the current KVM and existing control/security implementations.
- Build the dashboard shell against current APIs and explicit mock fixtures.
- Probe BMC, sensors, clocks, and JTAG; record supported and unsupported paths.
- Prove standalone PXE boot on the actual target and isolated boot interface.

**Checkpoint:** working baseline, agreed contracts, hardware capability matrix,
and a demonstrated rescue-boot path. Capability investigations can close as
unsupported without blocking the other tracks.

### Wave 2: Connect the first features

Proceed together:

- Wire authenticated dashboard controls and action history.
- Integrate BMC monitoring and hardware inventory where supported.
- Add image selection and NFS-backed persistent session storage.
- Develop supported clock/JTAG adapters independently of their final UI panels.

**Checkpoint:** the dashboard can control, inspect, and boot the machine.

### Wave 3: Assemble diagnostic workflows

Proceed together:

- Integrate selected tests, structured findings, and component mapping.
- Connect clock/JTAG results and controls that passed feasibility checks.
- Add reports and a maintenance-session history tied to the action audit.
- Prototype agent recommendations and interface with recorded observations or
  mock tools; execution waits for reliable integrated tools.

**Checkpoint:** a complete maintenance session produces understandable findings,
supporting evidence, and a retained report.

### Wave 4: Add assistance and harden

Proceed together:

- Integrate one supervised troubleshooting/recovery playbook.
- Exercise reconnects, stream loss, service restarts, stale sensors, expired
  sessions, boot-link interruption, missing hardware, and failed procedures.
- Finish reproducible installation, operator instructions, and evaluation.

**Checkpoint:** another operator can repeat the supported inspection,
maintenance, diagnosis, and assisted-recovery demonstrations.

## Dependencies and integration rules

- Persistence follows a working boot path. Standalone boot work can start before
  its dashboard integration is ready.
- BMC monitoring and PXE can develop independently; neither should be a blanket
  prerequisite for all work in the other track.
- UI development can use fixtures early. Real integration follows stable contracts.
- Clock/JTAG integration follows verified hardware support. Clock diagnostics
  cover supported OS/NIC timing and synchronization; physical PCIe reference-clock
  modification is outside this plan.
- JTAG covers one supported target and adapter with documented operations, not
  custom server-debug protocol development or a new USB-JTAG gadget implementation.
- Agent execution depends on reliable observations and controls. Recommendation
  prototypes can start earlier, but must distinguish fixtures from live evidence.
- Each workstream delivers small integrations with regression checks. Avoid
  concurrent ownership of the same backend handlers without coordination.
- Keep documentation and relevant tests alongside implementation; final
  integration is not the first time a feature is exercised.
- Preserve session auth, audit, confirmation, and role checks for sensitive
  actions. No autonomous destructive administration is introduced by this plan.

## Acceptance workflows and evaluation

1. **Routine inspection:** identify the machine, inspect available health and
   recent events, and export a report with source and freshness information.
2. **Remote maintenance:** use the console, select and boot rescue media, run a
   diagnostic, and retain its results through the selected persistence path.
3. **Troubleshooting:** investigate a known fault, gather evidence, perform an
   appropriate supported action, and verify the result or recommend physical service.
4. **Supported clock/JTAG demonstrations:** show measured timing health and one
   verified low-level debug workflow on hardware that passed investigation.

Retain the original evaluation requirement: exercise two controlled injected
fault scenarios and record recovery time, diagnostic evidence, and agent
first-test correctness when assistance is enabled. Clearly label replayed or
simulated sensor/error findings. Record failures and unsupported capabilities.

## Differences from the original committed plan

| Area | Original plan | Alternate plan |
|---|---|---|
| Product emphasis | Out-of-band remote recovery platform with a dashboard. | Maintenance, control, and diagnostics dashboard with recovery as a workflow. |
| Starting order | GUI parity, then security, then GPIO. | Hardware checks and existing secure controls first; dashboard shell develops alongside them. |
| Monitoring | BMC integration after boot and persistence. | Monitoring/inventory developed early, ahead of or alongside boot. |
| Persistence | NFS or iSCSI. | NFS first; iSCSI deferred. |
| Diagnostics | Much of memory/component work is extended or stretch. | Selected diagnostics, evidence, and reporting enter the main sequence. |
| Clock | No dedicated implementation track. | Early investigation followed by supported timing-health integration. |
| JTAG | Research-only, potentially deferred. | Early investigation plus a supported diagnostic integration when feasible. |
| Agent | MVP after infrastructure. | Follows dependable dashboard observations and tools; prototypes may proceed earlier. |
| CMOS clear | Mandatory in the original semester MVP. | Optional gated extension after validated power sensing and controls. |

The original MVP remains unchanged in its own document. Selecting this alternate
plan adopts the scope differences above; the plan is not automatically smaller
because clock/JTAG and practical diagnostics add work. Delivery is compressed
through reuse, bounded hardware support, parallel work, and complete workflows.

## Parked extensions

Defer cellular failover, USB networking, thermal cameras, elaborate CAD/rack
views, additional operating systems, iSCSI, and automated BIOS/fan tuning until
the supported core workflows work. CMOS clear remains an optional extension
requiring validated hardware interlocks, role checks, confirmation, and audit.
Chip sparing and custom debug/clock hardware remain separate research questions.
