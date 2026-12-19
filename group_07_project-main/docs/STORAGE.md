# Local storage status

`kvm-storage.timer` runs the read-only `scripts/storage_status.py` collector
every minute. It records local block devices, `smartctl -H` health, and
monitored filesystem capacity in `/run/kvm/storage.json`. Install
`smartmontools` to receive SMART results; unsupported, absent, timed-out, or
unreadable probes never report as healthy.

Authenticated `GET /api/device/storage` serves a scan no older than five
minutes (`MAX_REPORT_AGE_S = 300`). It returns 503 when no recent scan exists
or when `/run/kvm/storage.json` exceeds 64 KiB. This reports **hub** storage,
not disks inside the managed server. To enable it on an existing release:

```sh
sudo apt-get install smartmontools
sudo systemctl enable --now kvm-storage.timer
sudo systemctl start kvm-storage.service
```

## Monitored paths and mount deduplication

`scripts/storage_status.py` checks these default hub paths read-only via
`os.stat` and `os.statvfs`:

| Role | Default path | Contents |
|---|---|---|
| `releases` | `/opt/pikvm-releases` | Immutable release directories (`activate_release.sh` keeps `KEEP_RELEASES=5` by default) |
| `uploads` | `/var/lib/kvm/uploads` | Uploaded ISO/image files symlinked into `/opt/pikvm/uploads` |
| `images` | `/var/lib/kvm/images` | Managed disk and boot images |
| `data` | `/var/lib/kvm` | State, sessions, audit logs, diagnostics, inventory, alerts, fans, experiments, thermal captures, netboot, and iSCSI state |

Paths are grouped by filesystem identity (`st_dev`) before summing capacity. If
multiple monitored paths live on the same volume (for example, `releases`,
`uploads`, and `data` on the root filesystem), that volume appears once in
`capacity.filesystems` with all matching `roles` and is counted once in
`capacity.total_bytes`, `capacity.used_bytes`, and `capacity.free_bytes`. A
separately mounted external volume (such as an SSD mount) has a different
`st_dev` and is counted independently.

`/run/kvm` is on `tmpfs` and stores the collector output file itself.

## Health, capacity thresholds, and staleness states

Disk health, free space, and report age are tracked separately (and combined
without masking failures via `evaluate_report()`):

- **SMART states** — `smart_health` preserves `passed`, `failed`, or `unknown`.
  `smart_state` distinguishes `passed`, `failed`, `unavailable` (`smartctl`
  missing or empty result), `timeout` (8 s probe timeout expired), `error`
  (I/O or JSON parse error), and `unknown` (JSON returned without
  `smart_status.passed`). An empty device list (e.g., missing SSD) evaluates as
  `disk_health: "unknown"`, never `passed`.
- **Capacity thresholds** (using usable free space `f_bavail / f_blocks`):
  - `ok`: more than 15% free space
  - `warning`: 15% or less free space (`WARN_FREE_RATIO = 0.15`)
  - `critical`: 5% or less free space (`CRIT_FREE_RATIO = 0.05`)
  - `full`: 0 usable free bytes (or `total_bytes <= 0`)
  - `missing`: at least one monitored path is absent (e.g., unmounted SSD)
  - Overall `capacity.state` precedence is `full` > `critical` > `warning` >
    `missing` > `ok`.
- **Report age** (`evaluate_report_age()`, `MAX_REPORT_AGE_S = 300`):
  - `fresh` (`stale: false`): `0 <= now - collected_at_unix <= 300`
  - `stale` (`stale: true`): `reason` is `"expired"` (delayed timer or stopped
    collector), `"future_timestamp"` (clock skew), or `"missing_timestamp"`
    (missing, boolean, or non-finite timestamp). An old report with
    `smart_health: "passed"` remains explicitly flagged `stale: true`.

## Capacity planning assumptions

- Budget space for up to `KEEP_RELEASES` release trees plus one staging copy
  during activation (default `KEEP_RELEASES=5` in `scripts/activate_release.sh`).
- OS images, ISOs, uploaded media, iSCSI backing files, diagnostics, and
  thermal captures dominate long-term growth; keep at least 15% usable free
  space on every active volume for atomic staging and log writes.
- When the boot/root disk is small, place large images or uploads on a
  separately mounted volume so root exhaustion cannot interrupt services.

## User-owned retention choices

`scripts/storage_status.py` is strictly read-only on monitored data: it never
deletes user files, rotates logs, prunes images, or invokes cleanup callbacks.
All retention decisions belong to the operator:

- Release count is controlled only by `KEEP_RELEASES` during
  `scripts/activate_release.sh` runs (never by `kvm-storage.timer`).
- Uploaded media (`/var/lib/kvm/uploads`), boot images (`/var/lib/kvm/images`,
  `/var/lib/kvm/http/boot`, `/var/lib/kvm/tftp`), iSCSI backing files
  (`/var/lib/kvm/iscsi`), audit logs (`/var/lib/kvm/audit`), diagnostics
  (`/var/lib/kvm/diagnostics`), experiments (`/var/lib/kvm/experiments`), and
  thermal captures (`/var/lib/kvm/thermal-camera`) remain until the operator
  explicitly archives or deletes them.
