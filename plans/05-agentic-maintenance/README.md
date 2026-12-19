# Feature 5 — Agentic Maintenance

**Science hook:** Detection, diagnosis, action, and verification each contribute to recovery time; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

**Proposal goal:** An agent that uses the same interfaces as a remote engineer — video frames, BMC telemetry/logs, SMART, console — to diagnose faults and run routine remediation under supervision. Destructive actions require engineer approval. Screen classification on-device; full reasoning on a remote model over either uplink.

**Baseline:** An agent now exists in the hub (`group_07_project-main/services/kvm-hub/`): the hosted agent (`agent.py`) calls the BMC tools of `services/kvm-mcp` and asks a person before control or destructive calls, as its `CONFIRM` setting says; supervised playbooks run beside it, among them hung host recovery (`recovery.py`, [HUNG-HOST-RECOVERY.md](../../group_07_project-main/docs/HUNG-HOST-RECOVERY.md)), the read-only first test (`playbook.py`), routine checks, BIOS optimize and fan tuning. Each acts only on a person's request or approval, one action at a time. The multi-step playbooks below (YAML, verify loop) are not built yet. All tool surfaces (HID, power, media, and planned boot/BMC/GPIO) become the agent’s action space.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-observation-tooling.md](01-observation-tooling.md) | Frame grab, telemetry fusion, tool API the agent can call |
| [02-diagnosis-vlm.md](02-diagnosis-vlm.md) | On-device screen classification + remote reasoning |
| [03-remediation-supervision.md](03-remediation-supervision.md) | Playbooks, verify loops, approval gates, eval |
| [AGENT-DELEGATION.md](AGENT-DELEGATION.md) | Delegation policy design, offline permission preview, and execution contract |
| [KVM-MAIN-REVIEW-2026-12-16.md](KVM-MAIN-REVIEW-2026-12-16.md) | Dated review of approval, scheduling, recovery, inventory, and console integration |

## Success criteria

- [ ] Agent classifies common screen states (POST error, BIOS menu, kernel panic, boot loop, login, desktop)
- [ ] Forms a root-cause hypothesis correlated with BMC/sensors when available
- [ ] Executes at least two supervised playbooks end-to-end (e.g. boot repair image; reorder boot device via HID)
- [ ] Destructive actions block on engineer approve/deny in UI
- [ ] All agent actions audit-logged with rationale
- [ ] Measurable: diagnosis accuracy, unassisted resolution rate, TTR vs human

## Dependencies

- Features 1–4 substantially in place (especially boot select, power/reset, audit, video)
- On-device VLM capable on Pi 4 constraints **or** Pi 5 / Coral / remote-only classify with clear fallback
- Remote model API over Ethernet/WG (OpenAI-compatible or self-hosted)

## Safety principle

The agent is a **supervised operator**, not an autonomous admin. Default-deny destructive tools; escalate on low confidence.

**Related (extended):** [11-agentic-triage-bios](../11-agentic-triage-bios/) — **triage-first** (what failed, quickest test) as the default entry, plus supervised BIOS optimization / secret service-key flows. Wire memory findings from [08](../08-memory-diagnostics/) and fan policy from [10](../10-bmc-deep-dive/).
