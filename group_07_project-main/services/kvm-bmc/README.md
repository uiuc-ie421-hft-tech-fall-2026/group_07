# BMC telemetry sidecar

This probe is the first hardware-dependent step of the BMC plan. It reads the Redfish service root, the first System, Chassis, and Manager, then prints a small JSON capability summary. It never invokes reset actions or changes BMC settings. It does not expose an HTTP endpoint to the browser.

For an IPMI-only BMC such as the Supermicro X9, set `PREFER=ipmi` in
`/etc/kvm/bmc.conf`. The sidecar then uses the shared MCP IPMI driver for power
state, sensors, SEL events and firmware information. `IPMI_DRIVER=supermicro-x9`
selects the X9 driver explicitly; the default is generic IPMI. `POWER_ACTIONS`
remains off unless separately enabled. IPMI `off` requests a graceful ACPI
shutdown; `force_off` is the hard power-off action. The adapter deliberately
leaves SEL event times unknown because IPMI SEL timestamps do not carry a
timezone.
The IPMI poll interval defaults to 30 seconds when omitted from the config;
sensor values are cached by the driver for 30 seconds and SEL entries for a
minute. Set `POLL_INTERVAL_S` explicitly only after measuring the BMC's reply
time. The example file's three-second value is intended for Redfish.

Copy `config/bmc.conf.example` to `/etc/kvm/bmc.conf`, edit the target IPv4 address and credentials, and set mode 0600. Keep `VERIFY_TLS=1` with a trusted BMC certificate. For a lab BMC with a self-signed certificate, `VERIFY_TLS=0` is an explicit local configuration choice.

```sh
sudo install -m 0600 config/bmc.conf.example /etc/kvm/bmc.conf
sudoedit /etc/kvm/bmc.conf
python3 services/kvm-bmc/probe.py --config /etc/kvm/bmc.conf
python3 services/kvm-bmc/probe.py --config /etc/kvm/bmc.conf --snapshot
```

An absent or disabled config reports `configured:false`; an enabled but unreachable BMC reports `reachable:false` with a short error. The output excludes credentials and raw Redfish documents. The default probe reports advertised capabilities; it does not read values or establish power safety or target hardware support. Save a sanitized fixture from the actual target before implementing the sidecar and authenticated proxy described in the plan.

`--snapshot` additionally reads the first system's power state, up to 64 chassis sensor resources, and up to 100 event entries across available log services. It returns bounded normalized fields with `unknown` or `null` when the BMC omits data. The dashboard capability stays off until the authenticated proxy is integrated and the target is verified.

The optional `kvm-bmc.service` runs `main.py` only when `ENABLED=1` is configured at installation. It polls into a cache and binds `127.0.0.1:8002`, serving read-only `/health`, `/sensors`, and `/events`. Responses include `observed_at` and `stale`; failed polls mark the cache stale and omit raw connection errors. kvm-web asynchronously proxies these read-only responses under authenticated `/api/bmc/*` paths. The sidecar is never exposed by Caddy. Run the probe against the actual target and inspect sanitized output before enabling this service. `capabilities.bmc` remains false until target hardware and the power path are verified.

`/history` (proxied as `GET /api/bmc/history`) returns numeric sensor readings sampled every 30 seconds for the last hour, as one shared `times` list and a `values` list per sensor; the console draws them as trend lines. History is kept in memory and starts empty after a restart.

`POWER_ACTIONS=1` in `bmc.conf` lets the sidecar accept `POST /power` with `{"action": "on"|"off"|"force_off"|"cycle"|"reset"}`. Redfish uses an advertised `ComputerSystem.Reset` type; IPMI uses the corresponding chassis command. Power actions are off by default; `/health` reports them as `powerControl`. Fan control can also write BMC fan settings when separately enabled with `FAN_CONTROL=1`; thermal-policy updates change the local fan policy. The diagnostic dump is read-only. kvm-web forwards `POST /api/power` with `"via":"bmc"` to the sidecar once `KVM_BMC_VERIFIED=1`, audits the result, and leaves the hub's own pins untouched. Enable power actions only after the probe reports power capability on the real target and one action has been tried by hand.

`GET`/`POST /thermal-policy` (proxied as `/api/bmc/thermal-policy`) reads and sets the fan controller's policy: mode, profile and per-class target overrides within the controller's limits. kvm-web adds `"admin": true|false` from the session's role; a target raised above its built-in value needs it. See `docs/FANS.md`.

`GET /thermal-tuning[?since=<unix seconds>]` (loopback only; kvm-hub reads it) returns the fan controller's
six-hour tuning history summary and a rule-based policy suggestion (`tuning.py`); with `since`, also whether every
sensor stayed under its limit since then. It changes nothing. With `PREFER=ipmi` the sidecar adds the upper
critical thresholds from the slow `ipmitool sensor` listing (at the second poll, then hourly) to the SDR readings,
so the fan controller can advise on IPMI-only boards such as the X9.

`POST /dump` (proxied as `POST /api/bmc/dump`, operators and admins) returns a bounded diagnostic dump as JSON (`format: "kvm-bmc-dump/1"`): the cached health, then fresh reads in sections. In IPMI mode these are `power`, `chassis` (chassis status and fault flags), `inventory` (BMC `mc info` and FRU board/product fields), `sensors` (up to 128, with thresholds) and `sel` (SEL summary and the last 256 entries); in Redfish mode, `inventory` (selected service root, System, Chassis and Manager fields), `power`, `sensors` and `sel` (up to 100 log entries). User lists, LAN settings and credentials are never read. A failed section is named in `errors` with a short kind (`timeout`, `session`, ...) and the rest still run; sections still waiting after 45 seconds are listed in `skipped`. The reply is kept under 180 000 bytes by cutting the SEL, then the sensor list (`truncated: true`). One dump runs at a time (`409 dump_in_progress`) and not within 30 seconds of the last (`429 dump_too_soon`, with `retry_after_s`). A dump holds the BMC session the poller uses, so telemetry pauses while it runs. kvm-web audits each dump as `bmc_dump`.

The sidecar has no virtual media route. BMC virtual media (an ISO as the host's CD-ROM) is in the MCP server's tools, which the hub agent and `/mcp` use; see `docs/BMC-VIRTUAL-MEDIA.md`.

After verifying the target and enabling the sidecar, set `KVM_BMC_VERIFIED=1` in a `kvm-web.service` systemd drop-in and restart kvm-web. The default is 0. This opt-in exposes the BMC tab in the console, which labels cached readings as current or stale. It does not by itself enable BMC power actions; those also need `POWER_ACTIONS=1` as described above. If the sidecar fails, the tab reports it as unavailable.
