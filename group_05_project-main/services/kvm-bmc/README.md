# Read-only BMC discovery

This probe is the first hardware-dependent step of the BMC plan. It reads the Redfish service root, the first System, Chassis, and Manager, then prints a small JSON capability summary. It never invokes reset actions or changes BMC settings. It does not expose an HTTP endpoint to the browser.

Copy `config/bmc.conf.example` to `/etc/kvm/bmc.conf`, edit the target IPv4 address and credentials, and set mode 0600. Keep `VERIFY_TLS=1` with a trusted BMC certificate. For a lab BMC with a self-signed certificate, `VERIFY_TLS=0` is an explicit local configuration choice.

```sh
sudo install -m 0600 config/bmc.conf.example /etc/kvm/bmc.conf
sudoedit /etc/kvm/bmc.conf
python3 services/kvm-bmc/probe.py --config /etc/kvm/bmc.conf
python3 services/kvm-bmc/probe.py --config /etc/kvm/bmc.conf --snapshot
```

An absent or disabled config reports `configured:false`; an enabled but unreachable BMC reports `reachable:false` with a short error. The output excludes credentials and raw Redfish documents. The default probe reports advertised capabilities; it does not read values or establish power safety or target hardware support. Save a sanitized fixture from the actual target before implementing the sidecar and authenticated proxy described in the plan.

`--snapshot` additionally reads the first system's power state, up to 64 chassis sensor resources, and up to 100 event entries across available log services. It returns bounded normalized fields with `unknown` or `null` when the BMC omits data. This remains a command-line, read-only probe; the dashboard capability stays off until a sidecar and authenticated proxy are integrated and verified on the target.
