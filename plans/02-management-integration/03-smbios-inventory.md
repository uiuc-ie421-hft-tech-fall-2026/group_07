# BMC — SMBIOS Inventory

## Problem

Proposal: utility images report SMBIOS (serials, firmware version, CPU/DIMM topology) into a per-machine inventory. Needed for audit, agent context, and multi-machine dashboards later.

## Approach

### Collection paths

| Source | Data | When |
|---|---|---|
| BMC / Redfish Systems | Manufacturer, model, serial, BIOS version | Always-on poll |
| RAM utility image (Alpine) | Full `dmidecode` dump, `lshw`, SMART summary | On-demand “inventory boot” |
| Manual | Friendly hostname / rack location | Engineer entry |

### Storage

```
/var/lib/kvm/inventory/<machine-id>.json
```

`machine-id`: prefer BMC serial or board serial; fall back to MAC of target NIC.

### Workflow

1. Engineer clicks **Collect inventory** → selects Alpine diskless from catalog (Feature 1) → boots target
2. Small agent script in the image posts JSON to `http://192.168.66.1/api/inventory/report` on the boot NIC
3. Merge with BMC fields; show on dashboard

### API

- `GET /api/inventory`
- `GET /api/inventory/:id`
- `POST /api/inventory/report` (from utility image; token-auth on boot net)
- `PATCH /api/inventory/:id` (labels)

### Acceptance

- After one inventory boot, dashboard shows CPU model, DIMM slots populated, BIOS version, board serial
- Re-run updates `updated_at` without duplicating machine records
