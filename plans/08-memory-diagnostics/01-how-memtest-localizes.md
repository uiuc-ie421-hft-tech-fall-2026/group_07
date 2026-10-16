# Memory — How Tests Find the Bad DIMM

## Layers of localization

| Layer | What you learn | Source |
|---|---|---|
| **Address** | Failing physical/physical frame | memtest86+, `memtester`, kernel `mce` |
| **Channel / DIMM slot** | Which stick | Needs **memory map**: SMBIOS Type 17 + board silk / BMC; decode addr→channel via CPU memory controller docs or `edac-util` |
| **Rank / bank / chip** | Which DRAM device on the stick | Vendor ECC syndromes, Chipkill logs, advanced MCA; often **BMC/firmware only** |
| **Visual confirm** | Hot chip | Thermal camera (Feature 9) |

## Practical pipeline for our platform

1. Boot **memtest86+** or a custom memtest from catalog (Feature 1/7)
2. Capture results via HDMI OCR / serial / memtest pass-fail codes (agent VLM helps)
3. If Linux utility image: read `edac`, `dmesg` MCE, `rasdaemon` logs
4. Map address → slot using:
   - Redfish `Memory` resources (slot, part number, serial)
   - `dmidecode -t memory` during inventory boot
   - Board-specific decode tables (document per lab machine)
5. Emit structured finding: `{slot: "A2", channel: 0, addr: "0x...", severity: "fatal"}`

## Hard truth

Consumer boards often only say “memory error” without slot. **Server BMC + ECC** is where slot-level diagnosis becomes reliable — prioritize server-class eval board for this feature.

## Acceptance

- On ECC server: at least one injected/known-bad scenario reports correct slot in our JSON finding
- On non-ECC desktop: document degraded mode (address only / “reseat all”)
