# Feature 11 — Agentic Triage-First & BIOS Optimization

**Science hook:** A correct first test can shorten diagnosis time without assuming recovery; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

**Ideas:**
1. **First step for agentic should be troubleshooting triage** — what most likely failed, what can I test, what’s the quickest discriminating test — *before* remediation playbooks.
2. Later: **agentic hardware optimization** — tune BIOS settings for performance/thermals/power even when documentation is bad (use dumps, HID exploration, secret key combos, before/after benchmarks).

Extends [05-agentic-maintenance](../05-agentic-maintenance/). Triage is the default mode; optimization is a separate supervised mode.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-triage-first.md](01-triage-first.md) | Failure priors, quickest tests, decision tree |
| [02-bios-optimization-agent.md](02-bios-optimization-agent.md) | BIOS tune loop, bad docs, secret keys, benchmarks |

## Success criteria

- [ ] On incident start, agent outputs ranked hypotheses + next test (not immediately CMOS clear)
- [ ] Quick-test catalog wired to tools (power LED, sensors, memtest, PXE alpine, SEL)
- [x] Optimization mode is opt-in, snapshots BIOS settings, requires approval for each change batch (software, 2026-12-15: `docs/BIOS-OPTIMIZE.md`; fakes only, not yet run on a BMC)
- [ ] Fan/thermal policy awareness from Feature 10 integrated into both modes (optimize mode warns about the BMC fan mode; the fan controller's policy is not read yet)
