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

## Manual archive intake for a block-backed rescue

When `/work` is a dedicated iSCSI ext4 LUN, the hub must not mount that active writable LUN just to read reports. The first block-backed transport is therefore an explicit, manually transferred tar archive. The archive is the complete transfer boundary: no network listener, SSH service, hub-side mount, target power action or write to the active LUN is part of this path.

`scripts/export_rescue_report.sh` is the packaging helper. Run it as

```sh
sh /tmp/export_rescue_report.sh /work <target-alias> /tmp/<target-alias>-report.tar
```

after copying the helper into the rescue through a reviewed manual channel, or run the same script from a checkout against a reviewed offline copy whose layout is `<work>/<target-alias>/`. It reads only the three canonical completed files `inventory.json`, `edac.json` and `clock.json`; those names are the completion boundary because `rescue-work` publishes each one by renaming a temporary file. Run `rescue-work status` first and do not rerun a collector while packaging: the tiny copy is consistent only because the operator keeps that manual quiescent boundary. The helper copies the files into `/tmp`, writes a manifest there, creates one uncompressed tar archive of at most 65536 bytes, and refuses a missing file, symlink, empty or oversized snapshot, unsafe target or output path, and any output inside the work tree. It never creates a mount and never writes the work tree. The helper is not yet integrated into the Alpine runtime or any network transfer mechanism; copying the helper or the loose files into position and copying the resulting archive to the hub are deliberate manual steps outside the product path.

The archive contains exactly `manifest.json` plus the three listed payload members. Manifest version `kvm-rescue-report/v1` has exactly these top-level keys:

```json
{
  "format": "kvm-rescue-report/v1",
  "target_alias": "x9-lab",
  "observed_at": "2026-12-19T12:00:03Z",
  "files": [
    {"kind": "inventory", "path": "inventory.json", "size": 700, "sha256": "64 lowercase hex digits"},
    {"kind": "edac", "path": "edac.json", "size": 700, "sha256": "64 lowercase hex digits"},
    {"kind": "clock", "path": "clock.json", "size": 700, "sha256": "64 lowercase hex digits"}
  ]
}
```

`observed_at` must equal the newest of the three payload observation times. The `observed_at` inside each payload remains the exact component observation time used for history. A payload path is a relative archive member name of at most four ASCII-safe components; it is only a lookup key, never a destination. Each payload is 1–8192 bytes. The intake rejects extra or missing members, duplicate names, directory/link/device members, sparse or traversal paths, malformed JSON with duplicate object keys, wrong sizes or digests, mismatched manifest observation times, oversized entries, unsupported manifest versions, mixed target IDs, and timestamps more than a day ahead of the hub. It validates the complete manifest and all three payloads with the same validators used by the NFS importers before publishing anything.

On the hub, copy only the archive into a reviewed handoff location and run, for example,

```sh
sudo python3 /opt/pikvm/scripts/import_rescue_report_archive.py /root/x9-lab-report.tar \
  --staging-root /var/lib/kvm/rescue-report-staging
```

The importer never opens the source work directory or block device. After validation it creates a locally generated run directory shaped as

```text
<staging-root>/<run-id>/
  intake.json
  manifest.json
  export/<target-alias>/inventory.json
  export/<target-alias>/edac.json
  export/<target-alias>/clock.json
```

The staging tree appears only after all payload files have been written under intake-controlled names. `intake.json` records the run ID, archive and manifest digests, source member names and canonical destinations. The three existing importers then read only this new `export` directory. Reimporting the same archive creates another retained run for audit but appends no duplicate history because the importers accept only newer observation times.

There is no automated retention or systemd timer for this manual path yet. Keep a run directory until its intake receipt, imported histories and operator review have been checked; then prune whole run directories by age or space policy. Do not delete individual payload files from a retained run. Provenance is intentionally still incomplete: the current store writers mark these records `rescue_nfs` until the follow-on provenance work distinguishes the archive transport, so this path is suitable only for offline validation and supervised manual use until that distinction lands.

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
