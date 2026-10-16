# Agent — Triage First (Before Remediation)

## Principle

Default agent behavior on session start:

1. **Observe** — snapshot video label, power, BMC SEL, sensors, boot/media, last audit
2. **Hypothesize** — ranked failure modes with priors and evidence citations
3. **Propose the quickest discriminating test**
4. Only then enter a remediation playbook

Do **not** jump to CMOS clear / reinstall / wipe.

This is the difference between a supervised diagnostician and a destructive script.

---

## Why “quickest test” matters

On-site (and remote) time is dominated by **wrong rabbit holes**. A good first test:

- Is **cheap** (seconds–minutes, not full memtest unless indicated)
- **Splits** the top hypotheses (one outcome favors A, another favors B)
- Uses tools already exposed (BMC, power LED, SEL, short PXE, OCR label)

Example: hung boot with no SEL memory events → don’t start with 30‑minute memtest; check power path + screen class + try Alpine netboot.

---

## Observe bundle (required fields)

```json
{
  "ts": "...",
  "screen": {"label": "grub", "confidence": 0.78, "ocr_excerpt": "..."},
  "power": {"state": "on", "source": "bmc"},
  "sensors_outliers": [{"id": "DIMM_A2_Temp", "z": 3.1}],
  "sel_recent": [{"msg": "...", "severity": "crit"}],
  "memory_finding": null,
  "boot": {"next_image": null, "media_mounted": false},
  "uplink": {"active": "eth", "rtt_ms": 2}
}
```

Produced by Feature 5 observers; triage never calls hardware except through tools.

---

## Hypothesis schema

```json
{
  "cause": "dimm_ecc",
  "p": 0.45,
  "evidence": ["sel:ECC CPU0_DIMM_A2", "sensor:DIMM_A2_Temp z=3.1"],
  "remediation_candidates": ["memory_resit_advise", "dimm_disable_if_supported"],
  "destructive": false
}
```

Common `cause` enum (extendable):

`psu_dead`, `power_path`, `overtemp`, `fan_policy`, `dimm_ecc`, `dimm_fail`, `bootloader`, `boot_order`, `disk_fail`, `cmos_corrupt`, `firmware_bug`, `no_signal_capture`, `unknown`

---

## Example priors (server hung at boot)

| Hypothesis | Quick test | eta | If positive | If negative |
|---|---|---|---|---|
| No power / PSU | Power LED + BMC chassis | ~2s | Physical PSU path | Not power |
| Overtemp / fans | Fan tach + temps (+ thermal cam) | ~5s | Thermal policy / wait | Unlikely thermal |
| DIMM failure | SEL memory; optional finding | ~5s–10m | Memory playbooks | Deprioritize DIMM |
| Boot order / media | Label BIOS vs PXE; Alpine netboot | ~1–3m | Software/boot path | Likely deeper HW |
| CMOS / bad settings | Only after config suspected | minutes | Supervised CMOS | — |
| Disk failure | SMART via utility image | minutes | Storage playbooks | — |

---

## Decision policy (pseudocode)

```
observe → H = rank_hypotheses(observe, priors.yaml)
tests = registry.tests_that_split(H[:2])
next = argmin(tests, key=eta_s)  # subject to uplink/time budget
publish TriageCard(H, next)
await human_run_or_auto_if_low_risk(next)
update beliefs from result
if max(H.p) >= τ and remediation_non_destructive:
    suggest playbook
elif human requests OR confidence high on destructive cause:
    enter WAIT_APPROVAL for destructive playbook
else:
    pick next test
```

Defaults:

- `τ = 0.75` to **suggest** non-destructive remediate (human still clicks unless `AUTO_REMEDIATE_AFTER_TRIAGE=1`)
- `AUTO_REMEDIATE_AFTER_TRIAGE = 0` (MVP default — triage never skipped)
- `AUTO_DESTRUCTIVE = 0`
- CMOS clear **never** assigned as `next_test` (only as remediation after approval)

---

## GUI (Feature 13)

**TriageCard** in bottom dock / Agent tab:

- Ranked hypotheses with evidence links (click → SEL row / CAD locator)
- Primary CTA: **Run next test** (`eta` shown)
- Secondary: **Skip triage** (admin; audited)
- When remediate ready: playbook name + Approve if needed

---

## Acceptance

- Injected faults: first recommended test matches fault class at agreed rate
- Destructive tools blocked until triage gate or human force (audited)
- Session log reconstructs why CMOS was or wasn’t proposed
