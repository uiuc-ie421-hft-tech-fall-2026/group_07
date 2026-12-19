# BIOS optimize mode

SEMESTER-MVP S7 ([plans/11-agentic-triage-bios](../../plans/11-agentic-triage-bios/)). The hub compares a
server's BIOS settings with a recommended profile and turns the difference into a change plan. An
admin approves every plan on the Hub page before anything happens. Code: `services/kvm-mcp/bios.py`
(catalog, profiles, Redfish reads and writes, checklists) and `services/kvm-hub/bios_optimize.py` (records,
plans, approval, apply, verify, the `/hub/api/bios` routes). Page: `/bios.html`. Tests:
`make test-bios-optimize` and `tests/bios_ui.test.cjs` in `make test-frontend`.

## What it does

1. **Read the settings.** On a BMC with Redfish `Bios` attributes (Supermicro X10 and later, iDRAC, iLO,
   XClarity, ...) the hub reads them live, with the BMC's attribute registry if it publishes one and the
   values already pending for the next reset. A board without them (the X9, which speaks IPMI only) has
   *records* instead: the values a person read in BIOS setup and entered on the BIOS page, or values the
   agent read from the screen with `console_screenshot` or `serial_console` and saved with
   `record_bios_settings`. An agent's record is marked unreviewed until a person records the values.
2. **Compare with a profile.** The catalog names 14 settings (Hyper-Threading, VT-x, VT-d, Execute Disable,
   SR-IOV, Turbo, EIST, C-states, C1E, power profile, UEFI network stack, IPv4 PXE, PXE option ROM policy,
   serial console redirection). Three profiles use them:

   | Profile | Sets |
   | --- | --- |
   | Virtualization host | VT-x, VT-d, Execute Disable on (required); Hyper-Threading, SR-IOV, Turbo on and power profile performance (recommended) |
   | Low power | power profile power saving, EIST and C-states on (required); C1E on (recommended) |
   | Netboot-ready | UEFI network stack and IPv4 PXE on (required); PXE option ROM UEFI only and serial console redirection on (recommended). Boot order and boot mode are left alone. |

   Each setting gets a status: already set, change, not known, not on this board, several matches (more
   than one Redfish attribute fits, so the hub will not guess) or read-only.
3. **Warn.** Before a plan goes up for approval the hub reads the BMC's health once and warns about a
   flagged CMOS battery (`VBAT`), a server that is off, fans pinned at full under a low-power profile, Turbo
   with a quiet fan mode, BIOS changes already pending on the BMC, a missing attribute registry, an
   unreviewed or old record, and required settings it could not find.
4. **Propose.** Only while an admin has turned **BIOS optimize mode** on (it is off by default; turning it
   on or off is audited). The plan waits on the Hub page as a conversation whose action is
   `apply_bios_plan`, which needs access=full, so only an admin may approve it. A newer plan for the same
   server replaces a waiting one; a plan nobody decides within 4 hours expires, and a hub restart drops
   waiting plans, as it drops the agent's other approvals.
5. **Apply.**
   - *Redfish*: the approved changes are PATCHed to the BIOS settings object (`@Redfish.Settings`, with
     `ApplyTime: OnReset` where the BMC offers it). The plan waits in *pending reset*. **The hub does not
     reset the server**; a reset is a separate power action with its own approval. If any attribute
     changed between the plan and the approval, nothing is written. The bmc-targets.ini entry needs
     `access = full`, or the plan is recorded as blocked.
   - *Checklist* (X9): nothing is sent. The approval lets a person follow the checklist on the BIOS page in
     the BMC console, ticking steps as they go: the menu path in Aptio setup, the keys to press, and what
     the screen must show before moving on. Paths come from the board's manual and say so until a recorded
     walk confirms them. Over serial-over-LAN the agent's `serial_console` can send the same keys, one
     approved call at a time; the hub never runs a checklist on its own.
6. **Verify.** Redfish: read the attributes back after the reset. Checklist: record the values again after
   a full power cycle, then press Verify; it compares that record with the plan. A record made by the agent
   and not reviewed never counts as verified.
7. **Roll back.** A new plan back to the values before the change, approved the same way.

Every record, proposal, decision, write, step and verification is in the hub's audit log
(`bios_record`, `bios_proposal`, `agent_approval`, `apply_bios_plan`, `bios_step`, `bios_verify`,
`bios_withdraw`, `bios_optimize_mode`). State is kept in `bios.json` in the agent's state directory
(`/var/lib/kvm/agent`, 0600).

## The X9 test server

Supermicro X9SPU-F, BIOS 2.3a (AMI Aptio), BMC firmware 3.19: no Redfish, so every plan for it is a
checklist from a record. The BMC flags the CMOS battery, and on 2026-12-15 a saved change ("Launch PXE
OpROM policy" to Legacy only) did not survive a reboot. Until the CR2032 cell is replaced, expect Verify
after a full power cycle to fail, and say so in the record's note.

## Agent tools

| Tool | Access | What it does |
| --- | --- | --- |
| `bios_profiles` | read | the profiles and the settings catalog |
| `get_bios_settings` | read | live Redfish settings, or the hub's latest record |
| `preview_bios_plan` | read | the comparison, warnings and checklist; changes nothing |
| `propose_bios_plan` | read | stores a plan and puts it up for an admin's approval (needs the mode on) |
| `record_bios_settings` | control | saves values the agent read on screen, unreviewed |
| `apply_bios_plan` | full | writes an approved Redfish plan; refuses any plan nobody approved |

Over `kvm-mcp` on stdio (no kvm-hub) only `bios_profiles` and the Redfish read work.

## API

All under `/hub/api/`, with the console's sign-in. Any role may read; changes need operator, the mode needs
admin, and approval is on the Hub page (admin).

| Method | Path | Body |
| --- | --- | --- |
| GET | `bios` | → `{mode, profiles, settings, servers, plans, approval_ttl_s}` |
| PUT | `bios/mode` | `{enabled}` (admin) |
| GET | `bios/servers/<server>/settings` | → `{source: "redfish"\|"record"\|"none", settings, record, pending, ...}` |
| POST | `bios/servers/<server>/record` | `{settings: {id: value}, bios_version?, note?, paths?: {id: {path: [...], item}}}` (operator) |
| POST | `bios/servers/<server>/preview` | `{profile}` → `{plan}`, not stored |
| GET/POST | `bios/plans` | POST `{server, profile}` (operator) → 201 `{plan}`; 409 when the mode is off or nothing would change |
| GET | `bios/plans/<id>` | |
| POST | `bios/plans/<id>/step` | `{step, done?, note?}` (operator; approved checklists) |
| POST | `bios/plans/<id>/verify` | (operator) |
| POST | `bios/plans/<id>/rollback` | (operator) → 201, a new plan waiting for approval |
| POST | `bios/plans/<id>/cancel` | (operator) withdraws a waiting plan |

## Not yet

- Nothing has run against a real BMC. The Redfish path is tested against a fake BIOS with a Dell-style
  registry; Supermicro firmware that needs `If-Match` on BIOS PATCH is not handled.
- Attribute names and Aptio menu paths are best effort from vendor documentation. An unknown or ambiguous
  attribute is left out, never guessed.
- No benchmark loop yet (plans/11 "experiment loop"): measuring idle power or fan duty before and after a
  plan is a person's job for now.
- The Hub page labels these approvals as a plain conversation; the BIOS page links to each one.

### Cooling check

A preview reads the fan controller policy only after matching the requested server to
the sidecar. It checks the identity again after the read. If the controller is unavailable,
moves, or watches another machine, the plan reports that the policy is unverified.
The preview shows mode, profile and the effective CPU target and limit when present.
Controller faults and unconfirmed automatic control appear in the approval warnings.
These are point-in-time checks. The optimizer never changes the fan policy.
