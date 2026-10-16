# BIOS Control — Drive Control (Stretch Goal)

## Problem

Proposal stretch: isolate or sanitize drives before replacement without OS cooperation — via switched bay power or firmware-level disablement.

## Why stretch

- Hardware-specific (hot-swap backplanes, SGPIO, vendor RAID)
- High risk of data loss
- Overlaps agent “destructive” approval flows

## Candidate approaches (pick one for a demo)

1. **Switched bay power** — relay/MOSFET on a single SATA/NVMe bay powered through the KVM device; API `POST /api/drives/:bay/power`
2. **Firmware/HDD password / disable** — scripted via BMC or BIOS menus (fragile; agent+HID)
3. **Sanitize in utility image** — boot Clonezilla/nwipe over network boot (Feature 1); safer software path that still meets “remote sanitization” intent

## Recommended MVP for stretch demo

Prefer **(3) network-boot sanitize image** for the course eval, and document **(1)** as hardware stretch if a spare bay can be wired.

### Acceptance (if pursued)

- Engineer can power-gate one bay or run a wipe image with two-person-style confirmation
- Action always audit-logged; agent never auto-executes without approval
- Clearly labeled destructive in UI and catalog `destructive: true`
