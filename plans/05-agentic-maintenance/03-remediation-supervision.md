# Agent — Remediation Playbooks & Supervision

## Problem

Diagnosis without action is incomplete. The agent must run recovery procedures (reorder boot devices, boot repair image, etc.), verify each step against the next frame, and escalate when judgment or approval is required.

## Entry condition

Remediation playbooks run **after** triage (Feature 11) selects a cause or a human explicitly starts a playbook. Destructive playbooks always enter `WAIT_APPROVAL` first.

## Playbook format

YAML under `/etc/kvm/playbooks/`.

A playbook does not declare whether it is destructive. Its impact is worked
out from every step and that step's arguments, with `plan_impact(steps)` in
`group_07_project-main/services/kvm-mcp/server.py`. That function gives the
highest access level any step needs, and whether any step is destructive by
the same rule a single tool call uses (`is_destructive`). Any `power` step
(on, soft, off, cycle, reset, diag) makes the whole playbook destructive. So
does a step the hub does not know, such as `boot_select` or `cmos_clear`
until they exist as tools. A playbook that is destructive always waits for
approval.

Boot the repair image. It power-cycles the host, so it is destructive and
waits for approval:

```yaml
id: boot_alpine_repair
applies_to: [grub_fail, boot_loop, unknown]
# impact (computed): destructive, because of the power cycle
steps:
  - tool: boot_select
    args: {image: alpine-diskless}
  - tool: power
    args: {action: cycle}
  - wait: {expect_label: userspace_login, timeout_s: 180}
```

Clear the CMOS. It is also destructive:

```yaml
id: cmos_factory_reset
# impact (computed): destructive, because of the power steps and cmos_clear
steps:
  - tool: power
    args: {action: off}
  - wait: {expect_power: off}
  - tool: cmos_clear
  - tool: power
    args: {action: on}
```

### Verify loop

After each step: grab frame → classify → compare to `expect_*`. On mismatch: retry once, then **escalate** with hypothesis + suggested next playbook.

### Supervision UX (dashboard)

- Agent panel: current hypothesis, running playbook, step log
- Approve / Deny / Take over (human HID)
- Push notification optional (later); MVP is poll-in-UI + audit

### Session policy

- Max autonomous steps / max wall time per incident
- Always pause on a destructive playbook (as computed, never as labelled) until an admin approves
- Human takeover cancels agent mid-playbook cleanly

## Evaluation (from proposal)

Inject faults on test machines (incl. server-class board):

| Fault | Expected playbook |
|---|---|
| Bootloader corruption | Boot repair / reinstall media |
| Bad firmware settings | CMOS clear (supervised) or BIOS HID fix |
| OS reinstall needed | Network boot + iSCSI install |
| Drive sanitization | Wipe image (supervised) |

Metrics:

- Diagnosis accuracy
- Unassisted resolution rate
- Time-to-recovery vs human operator
- Steps still needing physical presence (should trend toward “hardware replace only”)

## Acceptance

- Two non-destructive playbooks complete unattended with correct verify (a playbook with a power step is destructive, so boot repair is not one of them)
- One destructive playbook blocks until UI approval, then completes
- Full session reconstructable from audit + agent logs
