# Agent — Remediation Playbooks & Supervision

## Problem

Diagnosis without action is incomplete. The agent must run recovery procedures (reorder boot devices, boot repair image, etc.), verify each step against the next frame, and escalate when judgment or approval is required.

## Entry condition

Remediation playbooks run **after** triage (Feature 11) selects a cause or a human explicitly starts a playbook. Destructive playbooks always enter `WAIT_APPROVAL` first.

## Playbook format

YAML under `/etc/kvm/playbooks/`:

```yaml
id: boot_alpine_repair
applies_to: [grub_fail, boot_loop, unknown]
destructive: false
steps:
  - tool: boot_select
    args: {image: alpine-diskless}
  - tool: power
    args: {action: cycle}
  - wait: {expect_label: userspace_login, timeout_s: 180}
```

Destructive example:

```yaml
id: cmos_factory_reset
destructive: true
requires_approval: true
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
- Always pause on `destructive: true` until admin approves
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

- Two non-destructive playbooks complete unattended with correct verify
- One destructive playbook blocks until UI approval, then completes
- Full session reconstructable from audit + agent logs
