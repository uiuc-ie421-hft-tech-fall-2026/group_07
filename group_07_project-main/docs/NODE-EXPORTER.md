# OS telemetry via Prometheus `node_exporter`

The hub can optionally poll Prometheus `node_exporter` on each managed server
to populate OS-level vitals (CPU usage, memory usage, root storage usage, OS
name/version, and uptime) in `/hub/api/fleet`, the **Servers** page vitals
strip (`#selected-vitals`), and the console **Overview** tab
(`#overview-vitals`).

BMCs (Redfish/IPMI) do not report OS utilization. When `metrics_url` is unset
for a server, the hub makes no OS scrape requests for it and the UI shows
`Not reported` (`No OS agent`).

## 1. Install `node_exporter` on each managed server

On Debian or Ubuntu:

```bash
sudo apt update
sudo apt install -y prometheus-node-exporter
```

Bind it only to the server's private management or overlay address — never
`0.0.0.0`:

```bash
# /etc/default/prometheus-node-exporter
ARGS="--web.listen-address=192.168.1.20:9100"
```

Restart and confirm only the intended interface is listening and that
`/metrics` responds:

```bash
sudo systemctl restart prometheus-node-exporter
sudo systemctl status prometheus-node-exporter --no-pager
curl -fsS http://192.168.1.20:9100/metrics | head -n 5
```

If a host firewall is active (`ufw`, `nftables`, etc.), allow TCP port `9100`
from the hub's address only.

## 2. Configure the hub

Edit `/etc/kvm/bmc-targets.ini` on the hub:

```ini
[hub]
# Optional polling interval (5-3600 s; default 30) and per-scrape timeout (1-30 s; default 5).
metrics_seconds = 30
metrics_timeout_s = 5

[example-server]
# ... existing BMC settings ...
metrics_url = http://192.168.1.20:9100/metrics
```

Restart `kvm-hub`:

```bash
sudo systemctl restart kvm-hub
```

### Validation rules

- `metrics_url` must use `http://` or `https://` with a valid IP or hostname.
- Credentials, query strings, fragments, and whitespace/control characters are
  refused.
- Redirects (`3xx`) are refused; responses are capped at 2 MiB and bounded by
  `metrics_timeout_s`.
- Entries are marked `stale: true` when the latest scrape failed or exceeds
  `max(60, metrics_seconds * 3)` seconds.

## 3. What is collected

| Vitals field | Prometheus metric(s) | Notes |
| --- | --- | --- |
| CPU usage | `node_cpu_seconds_total` | `1 - Δidle / Δtotal` across two consecutive polls. Shows `Pending` on the first scrape and after counter resets/reboots. |
| Memory usage | `node_memory_MemTotal_bytes`, `node_memory_MemAvailable_bytes` | Reported as `used / total`. |
| Storage usage | `node_filesystem_size_bytes`, `node_filesystem_avail_bytes` | `mountpoint="/"` excluding pseudo-filesystems (and `rootfs` when a real root device is present). |
| OS name/version | `node_os_info` | `pretty_name`, or `name` + `version_id`/`version`; falls back to `node_uname_info` (`sysname` + `release`). |
| Uptime | `node_time_seconds`, `node_boot_time_seconds` | Falls back to hub clock minus `node_boot_time_seconds` when `node_time_seconds` is absent. |

`metrics_url` is separate from `os_check` (`docs/HUNG-HOST-RECOVERY.md`):
`os_check` drives reachability/latency and hung-host recovery proposals.

## 4. Telemetry history

The hub keeps what it already polls as time series (`services/kvm-hub/telemetry_history.py`):

- `cpu.percent`, `mem.percent`, `disk.percent` from each node_exporter scrape
- `temp.<sensor>` (°C) and `fan.<sensor>` (RPM) from the fleet BMC sensor poll

Retention is a bounded 24-hour in-memory ring per series (points at the native
poll cadence, never interpolated), snapshotted to `state_dir/telemetry/<server>.json`
at most every 10 minutes so a hub restart loses at most that much history. The
console Overview tab graphs the series (OS vitals, temperatures, fans) from
`GET /hub/api/telemetry/<server>`. There is no alerting and no long-term archive:
this is an operational window, not a TSDB.
