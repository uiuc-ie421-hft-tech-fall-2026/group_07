# Reviewed inventory import

`rescue-inventory` prints a bounded DMI JSON snapshot from the target's rescue console. An operator reviews the output and submits it to authenticated `POST /api/inventory/manual`. The server validates the target ID, source, timestamp, and bounded identity fields, adds `recorded_at` and `recorded_by`, stores a private JSONL record, and audits the import. `GET /api/inventory` returns the latest record per machine; `GET /api/inventory/:id` returns one. The maintenance report includes these reviewed records.

The default store is `/var/lib/kvm/inventory/snapshots.jsonl`; `KVM_INVENTORY_PATH` overrides it for tests. DMI fields are firmware supplied and may be missing or wrong. This is a manual operator import, not the planned boot-network bearer ingestion or a BMC/SMBIOS merge. It does not prove a machine's identity or health.
