# Agent — Diagnosis (On-Device VLM + Remote Reasoning)

## Problem

Proposal: a vision-language model classifies screen state (POST errors, firmware menus, kernel panics, boot loops) and correlates with telemetry for a root-cause hypothesis. Pi 4 cannot run a large VLM comfortably; split the pipeline.

## Architecture

```
Frame (1 fps)
    │
    ▼
On-device classifier (small VLM / CNN / CLIP-like)
    → label + confidence + optional OCR crop
    │
    ▼
if confidence < τ or label ∈ {unknown, complex}:
    send frame + telemetry summary → remote LLM (reasoner)
    │
    ▼
Hypothesis object:
  {label, cause, evidence[], recommended_playbook, confidence}
```

### On-device options (evaluate early)

| Option | Pros | Cons |
|---|---|---|
| Tiny fine-tuned classifier on labeled screenshots | Fast, private | Needs dataset |
| Moondream / nano-VLM quantized | Flexible | May be heavy on Pi 4 |
| OCR (Tesseract) + rules | Simple for BIOS text | Weak on graphics/panics |
| Remote-only classify | Easy | Latency; fails if uplink down |

**MVP recommendation:** OCR + heuristic rules for BIOS/GRUB/panic strings, plus remote multimodal model when uplink available. Collect frames during lab use to train a local classifier later.

### Labeled state taxonomy (MVP)

- `post_error`, `bios_setup`, `boot_menu`, `grub`, `kernel_panic`, `boot_loop`, `userspace_login`, `desktop`, `bsod`, `no_signal`, `unknown`

### Correlation

Remote prompt includes: last N labels, power state, BMC SEL excerpt, whether boot/media currently attached. Output must cite evidence fields for audit.

### Acceptance

- ≥ target accuracy on a held-out set of injected-fault screenshots (define N in eval plan)
- Offline mode still returns local label even if remote reasoner unreachable
