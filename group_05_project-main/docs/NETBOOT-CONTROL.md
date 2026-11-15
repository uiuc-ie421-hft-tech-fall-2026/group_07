# Isolated netboot service control

`scripts/netboot_control.py enable|disable` updates the root-owned `/etc/pikvm/netboot.conf` `ENABLE` flag and starts or stops `kvm-netboot.service` and `kvm-boot-http.service`. It preserves the other configuration lines, writes the replacement atomically with mode 0600, serializes changes with a lock, and attempts to restore the previous setting and services if a systemd action fails. The underlying `netboot_setup.sh` still rejects a default-route interface and validates the boot subnet before starting DHCP.

Run this helper as root on the Pi only after the isolated boot interface and service configuration have been reviewed. This is a lower-level service controller; `PATCH /api/netboot` is still pending because the synchronous systemd operations must not block the kvm-web event loop. The current `GET /api/netboot` reports the web process's startup configuration, not live systemd health.
