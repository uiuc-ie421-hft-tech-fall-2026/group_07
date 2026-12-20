# Rescue export handoff (DISK05)

The block-backed rescue target holds its completed inventory, EDAC and clock snapshots
on its own LUN. There is no NFS export in that mode and the hub never mounts the rescue
LUN a second time — the transfer boundary is a single manually copied archive.

## Transfer boundary

```
rescue LUN (target writes)  →  handoff.tar (manual copy)  →  export_rescue_reports.py  →  staging/<run>/<target>/*.json  →  the three existing importers  →  JSONL stores
```

- The archive is the entire interface. Nothing in this path mounts, names or probes
  the rescue block device.
- Copying is manual and one-way: any transport that preserves bytes (USB stick,
  `scp` from a rescue shell) is acceptable because the boundary validates content,
  not provenance of the copy.
- The archive must be an **uncompressed** tar (`tar cf`, never `-z`): compression hides
  parse work behind a small bounded file, so compressed input is refused outright.
- `scripts/export_rescue_reports.py ARCHIVE STAGING_ROOT RUN_ID` performs validation,
  staging and import in that order. Staging and import never happen unless the whole
  archive validates. Imports write to the stores the hub actually reads
  (`KVM_INVENTORY_PATH`/`KVM_EDAC_PATH`/`KVM_CLOCK_PATH` or their service defaults),
  not anywhere inside the staging root.

## Manifest schema

`manifest.json` inside the archive:

```json
{
  "version": 1,
  "target": "x9-lab",
  "created_at": "2026-12-19T12:05:00Z",
  "files": [
    {"path": "payloads/inventory.json", "sha256": "<64 lowercase hex>", "size": 1219},
    {"path": "payloads/edac.json", "sha256": "...", "size": 980},
    {"path": "payloads/clock.json", "sha256": "...", "size": 640}
  ]
}
```

- `target` is the machine slug (`[a-z0-9][a-z0-9_-]{0,63}`); `created_at` is UTC `YYYY-MM-DDTHH:MM:SSZ`.
- Exactly the three payload kinds must be declared and present — a partial report fails
  before publication. A boot whose collectors did not all complete is not exportable;
  re-run the missing collector on the target first.
- Payloads live under `payloads/<kind>.json`. Member names are lookup keys only:
  destination paths on the hub are derived from the validated target slug and kind,
  never from archive contents.

## Validation (before any write)

All of these fail the archive with no staging write at all:

- archive is not a regular file, exceeds 1 MiB, or has more than 16 members
- missing/invalid manifest, wrong version, invalid target or timestamp
- any declared digest or size mismatching the payload bytes
- any payload whose `machine_id` does not match the manifest target (mixed-target bundle)
- undeclared members, duplicate member names, non-regular members (symlinks, devices)
- compressed input of any kind (see above)
- payloads whose observation times span more than fifteen minutes or postdate the
  manifest — filenames repeat across boots, so a wider spread means the bundle mixes
  a retained older report with this boot's instead of carrying one collection session
- member over 64 KiB or total payload over 256 KiB
- reusing a run id that already has a staging tree

## Staging and import

- Payloads are written under `<staging>/<run>/<target>/{inventory,edac,clock}.json`
  through a temporary directory renamed once complete — no half-staged tree is ever
  visible under the run id.
- The three existing importers (`import_rescue_inventory.py`, `import_rescue_edac.py`,
  `import_rescue_clock.py`) then apply their full content validation against the staged
  tree. Double-import is idempotent: the importers skip snapshots not newer than stored.
- Records imported through this path carry `recorded_by: rescue_block`; the NFS timer path
  keeps `recorded_by: rescue_nfs`. The importers validate the provenance against those two
  transports and refuse any other value before writing a line, so a store record's transport
  is never silently relabeled. The latest/history readers return store lines verbatim, so the
  distinction reaches every consumer unchanged.

## Provenance from each backend to the UI (DISK06)

One accepted report, traced end to end per transport:

- **NFS**: the rescue target writes `<machine>/<kind>.json` into the mounted export; the
  hub's importer timer validates the snapshot and appends it to the JSONL store with
  `recorded_by: rescue_nfs`. kvm-web's diagnostics endpoints (`/api/diagnostics/edac/latest`,
  `/history`, the clock pair) and the inventory endpoints read store lines verbatim, so the
  Inventory and diagnostics views show the record with its transport intact.
- **Handoff archive**: the same payload bytes arrive inside the uncompressed tar, validate
  against the manifest, stage under `<staging>/<run>/<target>/` and import through the same
  importer validation — the only difference is the provenance argument, so the store line
  reads `recorded_by: rescue_block` and reaches the same endpoints and views unchanged.

An importer invoked with any other provenance (a typo, a third transport, a copied tree of
unclear origin) refuses before writing anything: a store line's `recorded_by` always names
the transport that actually carried it. Tests: `tests/test_rescue_t9_pipeline.py` imports
identical observations over both transports, checks stable ordering with no relabeling on
re-import, rejects an unknown source with no write, and exercises the exporter path end to end.

## Retention

- Staging trees are immutable evidence: keep `<staging>/<run>` until the JSONL stores
  have been verified, then prune oldest-first. They are small (≤ 256 KiB) and append-only.
- Archives may be deleted once staged; the staging tree plus the stores are the record.
- Provenance beyond `rescue_nfs` (distinguishing archive-transported reports) is DISK06
  scope and deliberately not implemented here.
