# Memory — Bad Chip Identification & Sparing

## Idea

Once you know which DIMM is bad, can you identify the bad **chip** and continue using the module minus that chip?

## What industry actually does

| Mechanism | Who | Effect |
|---|---|---|
| **ECC SECDED** | Almost all servers | Correct 1-bit; detect 2-bit — does not remove a chip |
| **Chipkill / SDDC** | Server chipsets | Survive device failure by spreading ECC; may continue with degraded DIMM |
| **Post-package repair (PPR)** | DDR4/5 + BIOS | Hard/soft repair of failing rows via spare rows — **row**, not whole chip |
| **Rank spare / DIMM spare** | Some platforms | Fail over to spare rank/DIMM |
| **Page offlining** | Linux `memory_failure`, soft offlining | OS stops using bad pages — not chip-granular |
| **Disable DIMM in BIOS** | Firmware | Whole stick offlined |

True “map out one chip and keep using the rest” is **platform firmware / memory controller** territory, not something we invent in userspace on the Pi. Our job is:

1. **Detect** and **localize** (slot, maybe rank)
2. **Apply** the platform’s supported remediation via BMC/Redfish/BIOS settings (agent HID or Redfish `MemoryDomain` actions if any)
3. **Advise** FRU replacement when sparing is exhausted

## Research tasks

- [ ] On lab server: which ECC mode (Chipkill?) and whether PPR events appear in SEL/Redfish
- [ ] Can Redfish or setup menus trigger PPR / disable slot?
- [ ] What does Linux see (`rasdaemon`) for corrected vs uncorrected errors per DIMM locator?

## Acceptance

- Written capability matrix for our hardware: correct / spare / must-replace
- Agent playbook stops at “recommend replace DIMM A2” unless automated disable is proven safe
