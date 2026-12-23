# Hub monitor

The console only shows problems while someone has it open. The hub monitor (`services/kvm-monitor/monitor.py`, `kvm-monitor.service`) runs on the hub, checks the target on its own, and tells someone when a condition needs attention and again when it clears.

## What it checks

It polls the same read-only status the console uses: `/api/capabilities`, `/api/agent/observation`, `/api/netboot`, and `/api/bmc/health` and `/api/bmc/sensors` when the BMC is verified. It applies the same alert rules as the console's "Needs attention" list:

| Alert | Severity |
|---|---|
| Hub status unavailable (kvm-web did not answer) | fault |
| No fresh video while the target is not known to be off | warn |
| Keyboard and mouse output unavailable or readiness unproven | warn |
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

An attention line keeps one alert id as its count or status changes, so "GPU 0 is warning" becoming "GPU 0 is critical" escalates the same alert, and more bus errors do not raise a new one. A missing file means no servers are watched, and their alerts clear. A damaged, unreadable or oversized file (over 2 MB) keeps the last good alerts; if it stays that way, "Server checks have stopped" follows (at once when the monitor has no good copy, as after a restart). Set `FLEET_PATH=` (empty) to ignore the fleet.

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

Events from one check go out as one message on each configured channel. A channel that has not accepted it is retried on later checks, up to five attempts; a channel that already accepted it is not sent a copy again.

## When a source cannot be read

An open alert clears only after its source was read and no longer reports it. While the source cannot be read, the alert stays open, the clear count does not advance, and it is the same incident when the source returns:

| Cannot be read | Alerts kept open |
|---|---|
| `/api/agent/observation` | video or capture node, keyboard and mouse, memory finding |
| `/api/netboot` | netboot change and boot catalog |
| `/api/capabilities` | BMC, BMC sensor and thermal camera alerts |
| BMC unreachable or stale, or `/api/bmc/sensors` failed | BMC sensors (and "readings stale" while unreachable) |
| Thermal camera not sending frames | its region alerts |
| Fleet file stale or damaged | every server's alerts |
| One server's BMC unreachable | that server's attention lines |
| A server not checked yet since kvm-hub started | that server's alerts |
| Routine file damaged | routine alerts |

The alert for the unreadable source itself ("BMC unreachable", "Server checks have stopped" and so on) is raised and cleared as usual. A kept fault still sends its reminders, with "(last known)" after the title. Warnings, which have no reminders, just stay open. An alert not yet raised starts counting again after such a poll. Alerts still clear when what they watch is gone on purpose: a feature reported off, a missing fleet or routine file, or a server no longer in the fleet file. The hub lists every configured server there; one whose first check has not finished has `checked: null` and raises nothing.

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

Check a channel with `sudo python3 /opt/pikvm/services/kvm-monitor/monitor.py --test-notify`, and print the current alerts once with `--once`. The long-running service stays up only with `ENABLED=1`; whenever the unit is invoked with `ENABLED=0`, it writes one explicit disabled state record and exits. Rerun the installer after enabling it.

## How it reaches kvm-web

kvm-web writes a fresh random token to `/run/kvm/monitor.token` (mode 0600) every time it starts (`KVM_MONITOR_TOKEN_PATH`, or `off` to disable). A request carrying it in `X-KVM-Monitor-Token` may `GET` a fixed list of status paths and nothing else; any other path or method is refused even with a valid session. The monitor rereads the file on every request, so a kvm-web restart needs no action.

## What the console shows

The monitor rewrites `/run/kvm/alerts.json` on every check and kvm-web serves it as `GET /api/alerts` (`KVM_ALERTS_PATH`). The state is redacted: it names channel types and exception classes only, never webhook URLs, mail addresses, credentials or free-form delivery errors. Alert events on the attention list show when they opened, and the Activity tab lists recent raised and cleared events. Events are also appended to `/var/lib/kvm/alerts/history.jsonl`, rotated at 1 MB.

The Overview's Monitor row keeps collection and delivery separate:

| Displayed state | Meaning |
|---|---|
| **Disabled** | The last monitor process read `ENABLED=0` and wrote an explicit disabled record before exiting. It is not a live heartbeat; if the configuration changed afterward, the current daemon state is unknown. |
| **Not running** | There is no usable state file or it says the monitor is not running. |
| **Stopped** | The state file is older than the freshness window (or has an impossible timestamp). An old healthy file is evidence only of the last write, not of a running daemon. |
| **Checks failing** | The daemon is writing state but its latest check failed; the last successful poll is shown separately. |
| **Checks and notifications failing** | The latest collection and the most recent delivery attempt are both failing. |
| **Watching, no destination** | Collection is not failing, but no webhook or email destination is configured, so alerts are only recorded locally. |
| **Watching, delivery unproven** | Collection is not failing and a destination exists, but no notification batch has been accepted yet. Healthy polling does not prove that notification delivery works. |
| **Notifications failing** | The most recent delivery attempt failed. The detail gives only the safe failure class and distinguishes batches still waiting for retry from batches dropped after the five-attempt cap. |
| **Watching, retrying notifications** | The newest attempt was accepted, but at least one earlier batch is still waiting for retry. Acceptance of a later batch does not erase the backlog. |
| **Watching, delivery recovered** | A later batch was accepted after one or more batches were dropped at the retry cap. Dropped batches remain loss evidence, not a healthy all-clear. |
| **Watching** | The most recent batch was accepted by every configured channel. If an earlier failure was retried successfully without loss, the detail says that delivery recovered. |

`delivery.last_attempt` is the newest try, while `delivery.last_success` is the newest batch every configured channel accepted; they are deliberately different fields. A channel missing from a result is a failure (`failed: NoResult`), never success by omission. Delivery ages are derived from the monitor's monotonic clock, not from comparing mutable wall clocks. **Accepted is not received.** A webhook 2xx or SMTP acceptance means only that the endpoint accepted the message. It cannot prove routing, mute rules, a mail inbox, a phone notification or a person's receipt. That still requires an external witness, such as the manual raise-and-clear receipt check.

## Limits

- It notices only what the status endpoints report. If the hub itself loses power or its uplink, nothing is sent; a watchdog outside the hub would be needed for that.
- Checks run every `POLL_S` seconds (default 15), so with the default debounce an alert takes about 30 seconds to go out.
- Open alerts, their debounce counts, recent events and undelivered notifications are saved to `/var/lib/kvm/alerts/tracking.json` (`TRACKING_PATH`) after each check that changes them, so a restart does not raise open alerts again, and one that cleared while the monitor was down is still reported cleared. A damaged file is ignored and the monitor starts fresh.

## Grafana server metrics

The [dashboard JSON](../monitoring/grafana/server-metrics.json) displays one Linux
server at a time. It reads an existing private Prometheus data source scraping
[Node Exporter](https://prometheus.io/docs/guides/node-exporter/) on each approved
target. The hub monitor, a BMC login and a successful ping supply no OS uptime.
The build workflow needs no credentials or access to the fleet.

### Import and verify

1. In Prometheus check the target's `up`, `node_time_seconds` and
   `node_boot_time_seconds` series. Use a dedicated job and a unique
   `job` / `instance` pair per machine. Use a scrape interval of 15–60 seconds.
   Keep exporter access on the approved private monitoring path. If the OS has
   no exporter, leave its metrics unavailable.
2. Download the JSON above or extract `server-metrics.json` from the
   `grafana-server-metrics` artifact of the [Grafana server metrics workflow](../../.github/workflows/grafana.yml).
   In Grafana, follow [Dashboards → New → Import](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/import-dashboards/).
   Upload the JSON, select the private Prometheus data source and choose a restricted
   folder. Check the dashboard UID before replacing a customized copy.
3. Choose the Node Exporter **Job** and **Server**. Compare **OS uptime** with the
   target's `/proc/uptime` within a scrape interval. Switch to a second known server
   and verify its own values. Use a disposable test source to check a failed scrape
   and a missing sensor. Record the dashboard revision, interval, observed gaps
   and result privately under [R11](../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r11).
   Remove the imported dashboard or restore its previous version to roll back.

| Panel | Reading and limits |
|---|---|
| Exporter scrape | Latest Prometheus `up` within two minutes. Failed means collection failed. Power state remains unknown. |
| OS uptime and trend | Server clock minus Linux boot timestamp. A clock change can also affect the result. |
| CPU busy and memory | Mean non-idle CPU over five minutes and memory outside `MemAvailable`. A new target needs multiple CPU samples. |
| Filesystem usage | Space unavailable to ordinary users per mount, including reserved blocks. Excludes selected temporary filesystems, failed devices and zero sizes. Do not sum overlapping mounts. |
| Hardware temperatures | Optional Linux hwmon readings by chip and sensor. Match labels to the board separately. Missing sensors leave a gap. |

Current values use instant queries at the selected range end. Failed or stale
scrapes suppress OS readings. A blank panel can also mean a missing collector.
Historical charts keep earlier samples without connecting across gaps.

### Rebuild and test

Run these commands from `group_07_project-main/`. The [generator](../monitoring/grafana/build.py)
uses only Python's standard library. Commit the regenerated JSON with any query
change. The build is separate from deployment.

```sh
python3 monitoring/grafana/build.py
python3 tests/test_grafana_dashboard.py -v
checks=$(mktemp)
python3 tests/test_grafana_dashboard.py --promtool > "$checks"
chmod 644 "$checks"
docker run --rm --network none --entrypoint /bin/promtool \
  -v "$checks:/checks.yml:ro" prom/prometheus:v3.5.1 test rules /checks.yml
python3 monitoring/grafana/test_import.py
```

The temporary file contains synthetic series only. The
[query tests](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/)
exercise the exact panel expressions with substituted selectors, including
another job with the same instance, a reboot, failed and stale collection,
a missing sensor and zero-size storage. The Actions job compares a fresh build
to the committed file, imports it into a disposable network-disabled Grafana
container and checks the selected data source on readback. Only the JSON is
uploaded after all checks pass.
