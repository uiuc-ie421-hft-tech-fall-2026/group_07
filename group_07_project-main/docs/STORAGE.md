# Local storage status

`kvm-storage.timer` runs the read-only `scripts/storage_status.py` collector
every minute. It records local block devices and `smartctl -H` health in
`/run/kvm/storage.json`. Install `smartmontools` to receive SMART results;
unsupported or unreadable drives report `smart_health: "unknown"`.

Authenticated `GET /api/device/storage` serves a scan no older than five
minutes. It returns 503 when no recent scan exists. This reports **hub** storage,
not disks inside the managed server. To enable it on an existing release:

```sh
sudo apt-get install smartmontools
sudo systemctl enable --now kvm-storage.timer
sudo systemctl start kvm-storage.service
```
