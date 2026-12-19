# Hub monitor

The console only shows problems while someone has it open. The hub monitor (`services/kvm-monitor/monitor.py`, `kvm-monitor.service`) runs on the hub, checks the target on its own, and tells someone when a condition needs attention and again when it clears.

## What it checks

It polls the same read-only status the console uses: `/api/capabilities`, `/api/agent/observation`, `/api/netboot`, and `/api/bmc/health` and `/api/bmc/sensors` when the BMC is verified. It applies the same alert rules as the console's "Needs attention" list:

| Alert | Severity |
|---|---|
| Hub status unavailable (kvm-web did not answer) | fault |
| No fresh video while the target is not known to be off | warn |
| Keyboard and mouse output unavailable | warn |
| Netboot change failed | fault |
| Boot catalog not loaded (kvm-web left a damaged catalog unchanged) | fault |
| BMC unreachable / BMC readings stale | fault / warn |
| A BMC sensor flagged warning or critical (up to five, then a count) | warn or fault |
| An unresolved memory finding with confidence 0.7 or more | fault |

It also reads `/var/lib/kvm/agent/fleet-servers.json`, which the hub's fleet poller (`services/kvm-hub/fleet.py`) rewrites after every server check, and raises one alert per BMC server problem:

| Fleet alert | Severity |
|---|---|
| A server's BMC unreachable | fault |
| Each line of a server's attention list (sensor faults, PCIe device health, logged PCIe bus errors, chassis faults) | fault when it says critical, fatal, fault, failed or bus error; warn otherwise |
| The file not updated for five poll intervals (at least 10 minutes) | warn |

An attention line keeps one alert id as its count or status changes, so "GPU 0 is warning" becoming "GPU 0 is critical" escalates the same alert, and more bus errors do not raise a new one. A missing file means no servers are watched, and their alerts clear. A damaged or oversized file (over 2 MB) keeps the last good alerts; if it stays that way, "Server checks have stopped" follows. Set `FLEET_PATH=` (empty) to ignore the fleet.

It also reads `/var/lib/kvm/agent/routine.json`, which the hub agent's daily routine check (`services/kvm-hub/routine.py`, [ROUTINE-CHECKS.md](ROUTINE-CHECKS.md)) writes, and adds what the fleet alerts above do not cover. All are warnings: the sweep runs once a day, so its findings last until the next one and must not repeat every hour.

| Routine alert | Severity |
|---|---|
| New critical BMC events since the sweep before (`routine:<server>:sel_critical`) | warn |
| A server's BMC event log nearly full or overflowed (`routine:<server>:sel_full`) | warn |
| No sweep finished for 2 days and 6 hours while the check is enabled (`routine:stale`) | warn |

Set `ROUTINE_PATH=` (empty) to ignore the routine check.

When `/api/capabilities` says `thermal_camera: true`, it also reads `/api/thermal-camera/reading` ([THERMAL-CAMERA.md](THERMAL-CAMERA.md)): each named region whose hottest point reaches its warning or critical threshold raises `thermal_camera:<region>` (warn or fault), and a camera with no fresh frame raises `thermal_camera:stale` (warn). These rules live only in the monitor; the console's Thermal tab shows the region states itself.

The Python rules and `consoleAlerts()` in `web/console_status.js` are both tested against `services/kvm-monitor/alert-cases.json`; change them together.

## When it notifies

- **Raised:** after an alert has been seen on `RAISE_AFTER` consecutive checks (default 2), so one bad sample does not page anyone.
- **Escalated:** when a warning becomes a fault.
- **Reminder:** every `REMIND_S` seconds (default one hour) while a fault stays open. Warnings are not repeated.
- **Cleared:** after `CLEAR_AFTER` checks without it (default 2), unless `NOTIFY_CLEARED=0`.

Events from one check go out as one message. A failed delivery is retried on the next checks, up to five attempts.

## Channels

Configured in `/etc/kvm/monitor.conf` (from `config/monitor.conf.example`):

| Channel | Settings |
|---|---|
| Generic JSON webhook | `WEBHOOK_URL`, `WEBHOOK_FORMAT=json`: posts `{hub, subject, text, events[]}` |
| Slack incoming webhook | `WEBHOOK_FORMAT=slack` |
| Discord webhook | `WEBHOOK_FORMAT=discord` |
| ntfy topic | `WEBHOOK_FORMAT=ntfy`: plain text with a title, and high priority for open faults |
| Email | `SMTP_HOST`, `SMTP_PORT`, `SMTP_STARTTLS`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_TO` |

With `SMTP_STARTTLS=1` (the default) the mail server's certificate must be valid for `SMTP_HOST` and trusted by the hub's system certificates; otherwise nothing is sent, the login included, and the channel reports `failed: SSLCertVerificationError`. For a mail server with a private CA, add that CA to the system certificates.

Check a channel with `sudo python3 /opt/pikvm/services/kvm-monitor/monitor.py --test-notify`, and print the current alerts once with `--once`. The service starts only with `ENABLED=1`; rerun the installer after enabling it.

## How it reaches kvm-web

kvm-web writes a fresh random token to `/run/kvm/monitor.token` (mode 0600) every time it starts (`KVM_MONITOR_TOKEN_PATH`, or `off` to disable). A request carrying it in `X-KVM-Monitor-Token` may `GET` a fixed list of status paths and nothing else; any other path or method is refused even with a valid session. The monitor rereads the file on every request, so a kvm-web restart needs no action.

## What the console shows

The monitor rewrites `/run/kvm/alerts.json` on every check and kvm-web serves it as `GET /api/alerts` (`KVM_ALERTS_PATH`). The Overview's Monitor row says whether it is running, which channels it uses and whether the last delivery failed; alerts on the attention list show when they opened; and the Activity tab lists recent raised and cleared events. Events are also appended to `/var/lib/kvm/alerts/history.jsonl`, rotated at 1 MB.

## Limits

- It notices only what the status endpoints report. If the hub itself loses power or its uplink, nothing is sent; a watchdog outside the hub would be needed for that.
- Checks run every `POLL_S` seconds (default 15), so with the default debounce an alert takes about 30 seconds to go out.
- Open alerts, their debounce counts, recent events and undelivered notifications are saved to `/var/lib/kvm/alerts/tracking.json` (`TRACKING_PATH`) after each check that changes them, so a restart does not raise open alerts again, and one that cleared while the monitor was down is still reported cleared. A damaged file is ignored and the monitor starts fresh.
