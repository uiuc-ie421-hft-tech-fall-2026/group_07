# Reviewed inventory import

`rescue-inventory` prints a bounded DMI JSON snapshot from the target's rescue console. An operator reviews the output and submits it to authenticated `POST /api/inventory/manual`. The server validates the target ID, source, timestamp, and bounded identity fields, adds `recorded_at` and `recorded_by`, stores a private JSONL record, and audits the import. `GET /api/inventory` returns the latest record per machine; `GET /api/inventory/:id` returns one. The maintenance report includes these reviewed records.

The default store is `/var/lib/kvm/inventory/snapshots.jsonl`; `KVM_INVENTORY_PATH` overrides it for tests. DMI fields are firmware supplied and may be missing or wrong. The records do not prove a machine's identity or health.

## Boot-network report ingress

`POST /api/inventory/report` accepts the same bounded `rescue-inventory` JSON
as the manual import, but uses `Authorization: Bearer <boot_token>` instead of
a browser session. Caddy forwards the real client address in a header it
overwrites; kvm-web accepts only addresses in the subnet configured by
`ADDR` in `/etc/pikvm/netboot.conf`. The token is stored root-only in
`/etc/kvm/boot_token` and is created during installation or release activation.
There is a limit of ten reports per source address per minute. Accepted records
have `recorded_by: rescue_boot` and are audited.

The rescue image includes `rescue-inventory-report`. Before running it, place
the hub's public Caddy CA certificate at `/etc/kvm-hub-ca.crt` and the bearer
token at `/run/kvm/boot_token` on the rescue machine through a reviewed,
protected procedure. The command runs `rescue-inventory`, verifies the hub IP
against that CA, and sends the JSON over HTTPS. It reports only acceptance or
failure; the token stays out of command arguments and logs. The token is a
secret: never put it in a kernel command line or the publicly served rescue
overlay. The hub certificate and token provisioning and actual boot-network
round trip remain to be verified on hardware.

## Rescue NFS import

After mounting verified work storage on the rescue target, run `rescue-work inventory`. It writes `/work/<TARGET_ID>/inventory.json` through a temporary file and publishes the complete snapshot with a rename. The rescue image does not mount NFS at boot.

`rescue-work edac` similarly publishes a bounded, read-only EDAC snapshot to
`/work/<TARGET_ID>/edac.json`. It requires the same verified NFS mount and
never falls back to local storage. On a reviewed export, opt in to
`kvm-rescue-edac.timer` to import newer observations to
`/var/lib/kvm/diagnostics/edac.jsonl`. It uses the same
`/etc/kvm/rescue-inventory.conf` export path as the inventory timer. Start
`kvm-rescue-edac.service` for one manual import. The importer validates IDs,
time, counters, and bounded labels, and refuses symlinks or oversized files.
It records raw observations only. An operator must still review the counters
and draft a memory finding in the Diagnose tab. An EDAC counter alone does not
identify a failing physical DIMM.

`rescue-work clock` publishes the read-only PTP sysfs discovery report to
`/work/<TARGET_ID>/clock.json` with the same verified mount, size limit, and
atomic rename. Discovery records visible clock devices only; it does not
measure synchronization, offset, or drift. On a reviewed export, an operator
may manually start `kvm-rescue-clock.service` to import newer observations
into `/var/lib/kvm/diagnostics/clock.jsonl`, or opt in to
`kvm-rescue-clock.timer` for periodic checks. Both use the same
`RESCUE_INVENTORY_EXPORT` path as the DMI and EDAC importers. The importer
refuses symlinks, oversized snapshots, malformed PTP data, and duplicates.
Authenticated `GET /api/diagnostics/clock/latest` returns the newest imported
observation or `null`; `/api/diagnostics/clock/history` returns up to 20.
Neither route claims synchronization or timing health.

Authenticated `GET /api/diagnostics/edac/latest` returns the newest imported
observation or `null`; `GET /api/diagnostics/edac/history` returns up to 20
recent observations under `observations`. Both endpoints are read only and
return no stored result when the opt-in importer has not run.
In the Diagnose tab, **Load latest imported EDAC** copies that observation
into the review form. The operator still chooses **Draft finding**, checks
the suggested slot and evidence, then explicitly records a finding.
**Browse imported observations** lists up to 20 recent target IDs and
observation times so the operator can select the intended machine before
drafting.

On the hub, mount the matching rescue export at its reviewed server path (normally `/srv/kvm-rescue`). Set `/etc/kvm/rescue-inventory.conf` to `RESCUE_INVENTORY_EXPORT=/srv/kvm-rescue`, then run `sudo systemctl enable --now kvm-rescue-inventory.timer`. The timer checks once a minute. `sudo systemctl start kvm-rescue-inventory.service` runs one import immediately; `journalctl -u kvm-rescue-inventory` shows its result. The timer is opt-in because the export and its permissions must be reviewed on each hub. For the T9 test, `sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py apply` creates an SD-card export for one target, writes this file and enables all three timers; `undo` turns them off again ([checklist](../../plans/07-diskless-netboot/04-t9-live-test.md)).

The importer reads only regular `inventory.json` files in slug-named target directories, refuses symlinks and oversized files, validates the target ID and bounded DMI fields, and appends only observations newer than the latest stored observation for that machine. Imported records have `recorded_by: rescue_nfs`. Manual imports remain available; a newer manual review is not replaced by an older rescue snapshot. NFS `sec=sys` and the isolated boot network do not independently authenticate a target, so treat the imported fields as observations.

## Read-only BMC comparison

An authenticated `GET /hub/api/inventory/bmc/<server>` reads the configured
BMC's inventory through the hub without requiring a rescue snapshot. It
returns BMC firmware and FRU identity only; host BIOS and DIMM details still
require a target-side observation.
The Inventory tab offers **Read BMC inventory** for each configured BMC target,
including when no rescue snapshot has been recorded.

For an unlinked BMC, **Review rescue matches** calls authenticated, read-only
`GET /hub/api/inventory/candidates/<server>`. It compares the current BMC FRU
with each reviewed rescue snapshot and shows matching and conflicting identity
values. Exact serial or board serial agreement ranks as strong evidence;
multiple other matching fields rank as possible evidence. Placeholder fields
do not count. This ranking never writes `inventory_id` or asserts that two
records are the same machine. If no rescue snapshots exist, the tab says so.

Set `inventory_id = <machine_id>` in a server's protected
`/etc/kvm/bmc-targets.ini` section after confirming that the BMC and rescue
snapshot refer to the same physical server. Restart `kvm-hub` after changing
the config. An authenticated `GET /hub/api/inventory/merged/<server>` then
reads that DMI record from kvm-web and calls the BMC `get_inventory` read tool.
It returns both original records and a `fields` comparison with the preferred
value, source, and a conflict flag. Missing DMI is reported as null; a BMC
read failure returns 503. Without an explicit link it returns 409. This
endpoint does not write or reconcile the inventory store. The BMC firmware
version is kept separate from the host BIOS version.

In the Inventory tab, a reviewed DMI record with an explicit BMC link offers
**Compare with BMC**. It displays the preferred value, its source, and any
different BMC value. The button performs a fresh read; it does not change the
saved snapshot or resolve a conflict automatically.

## Manual iSCSI report transfer

For [DISK05](../../plans/AGENT-TASKS-2026-12-19.md#disk05), the booted rescue
remains the only writer. Never mount its backing image on the hub, point an
NFS timer at a transfer or expose a new upload endpoint. Use a rebuilt
[rescue bundle](../images/alpine-rescue/README.md#optional-iscsi-work-disk)
and an already verified work mount. After each command succeeds, continue
to the next. These reports can contain serial numbers and fault details.

```sh
rescue-work status
rescue-work inventory
rescue-work edac
rescue-work clock
umask 077
out=$(mktemp /tmp/rescue-reports.XXXXXXXX)
rescue-work export > "$out" && sha256sum "$out"
```

Only transfer a successful export. If the three collector times are more
than 15 minutes apart, the export refuses to emit a bundle; collect all
three again in one rescue session and retry. Record the checksum and alias
separately. Copy that one file byte-for-byte using an approved private
channel before leaving the RAM session. On the hub compare the checksum
with the independent record, check the target against the operator's
assignment and use an existing private staging directory outside any export,
watched directory or web root.
From the application directory run

```sh
python3 scripts/rescue_handoff.py --target "$EXPECTED_ALIAS" --staging "$PRIVATE_STAGING" "$ARCHIVE"
```

The [receiver](../scripts/rescue_handoff.py) prints a newly published
`run-<random ID>` path. The mode-0700 run contains `manifest.json` and a
directory named for the operator-supplied alias. Staging alone updates no
history. Keep this evidence private until the three independent history
results have been reviewed. Remove failed transfers and abandoned
`.incoming-*` directories individually after confirming no job is active.
Retain or remove the reviewed archive and run under the site's evidence
policy. This procedure never deletes a collector output or a store.

### Transfer format

A v1 archive has exactly four UTF-8 JSON lines terminated by LF, at most
25,600 bytes total. The first line (up to 1,024 bytes) has `format` equal to
`rescue-iscsi-v1`, `machine_id` and an ordered `files` array. Each entry has
`name`, UTC `observed_at`, integer `size` and lowercase `sha256`. Both size
and digest include the line's LF. The next three lines are the complete
`inventory.json`, `edac.json` and `clock.json` collector results, in that
order, each at most 8,192 bytes. A completed unavailable reading is valid.
The three observation times must be no more than 15 minutes apart. This
bounded coherence check rejects obviously mixed partial sets; it is not proof
that a rapid reboot did not occur inside that window.

The receiver reconstructs the manifest, rejects duplicate keys and checks
every target, timestamp, digest and collector schema before renaming a private
temporary tree. A malformed or incoherent set publishes nothing. Checksums
detect changes but cannot authenticate the sender. These reports do not
demonstrate persistence across a reboot. That requires the [R06 trial](../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r06).

### Import a reviewed run

After the [manual transfer](#manual-iscsi-report-transfer), verify the manifest
against the expected alias and independent checksum record. Keep the run in a
private operator-owned directory. Use the same release and the same three store
paths as the hub. Their parent directories must already exist.

```sh
python3 scripts/rescue_handoff.py --target "$EXPECTED_ALIAS" --import-run "$REVIEWED_RUN"
```

The receiver checks every file again before the first append. It uses the
validated bytes in memory. A file changed after staging, extra entry, link,
unknown transport or mismatched machine rejects the transfer. The source
cannot choose the output stores. The importer uses the normal
`KVM_INVENTORY_PATH`, `KVM_EDAC_PATH` and `KVM_CLOCK_PATH` settings or their
existing defaults.

Each count in `{"inventory":1,"edac":1,"clock":1}` is independent. Zero means
no insertion. Appends are locked per store. An I/O failure can leave some
stores updated. Correct the storage fault, then retry the **same run** to
complete missing histories. A retry cannot duplicate a receipt. Older data,
different payloads at the same timestamp and equal-time manual records block
replacement. A matching observation at the same timestamp arriving over a
second transport retains both receipts in arrival order. The last accepted
row remains the displayed one. The one-day future limit still applies.

### Trace the transport

The Linux collector remains in `source`. The receiver sets `transport` and
`recorded_by` itself. The original NFS timers never interpret a staged run
as an export. Legacy NFS rows with only `recorded_by: rescue_nfs` still
work and are never rewritten. An explicit transport must be `rescue_nfs`
or `rescue_iscsi` and agree with the writer. The label describes the route
used to import the report. It does not authenticate the hardware.

| Offline example | Store and authenticated reader | UI evidence |
|---|---|---|
| NFS inventory for `fixture`, then the same DMI snapshot via the handoff | Inventory JSONL keeps both receipts. `GET /api/inventory/fixture` returns the latest `linux_dmi` observation. | Inventory shows NFS first, then iSCSI transfer for the same alias and observation time. |
| Equal EDAC snapshots on both paths | EDAC JSONL → `/api/diagnostics/edac/history` and `/latest` keep `linux_edac`. | Diagnose lists both transports. Loading a row preserves its origin for review without creating a finding. |
| Equal PTP discovery snapshots on both paths | Clock JSONL → `/api/diagnostics/clock/history` and `/latest` keep `linux_ptp_sysfs`. | The clock panel shows the latest transport and available devices. Synchronization remains unmeasured. |

The [pipeline](../tests/test_rescue_t9_pipeline.py),
[API](../tests/test_inventory_api.py) and
[browser](../tests/rescue_transport.test.cjs) fixtures exercise these paths.
For [DISK06](../../plans/AGENT-TASKS-2026-12-19.md#disk06), retain a redacted
receipt count and operator observations separately from the reboot marker.
