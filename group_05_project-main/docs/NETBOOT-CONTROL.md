# Isolated netboot service control

`scripts/netboot_control.py enable|disable` updates the root-owned `/etc/pikvm/netboot.conf` `ENABLE` flag and starts or stops `kvm-netboot.service` and `kvm-boot-http.service`. It preserves the other configuration lines, writes the replacement atomically with mode 0600, serializes changes with a lock, and attempts to restore the previous setting and services if a systemd action fails. The underlying `netboot_setup.sh` still rejects a default-route interface and validates the boot subnet before starting DHCP.

Run this helper as root on the Pi only after the isolated boot interface and service configuration have been reviewed. `PATCH /api/netboot` queues the helper on a worker thread and returns 202; poll `GET /api/netboot` for `controlStatus` and `controlError`. Only one change runs at once. The `enabled` field reflects the last successful helper result, or the startup configuration until the first change; it does not independently probe live systemd health.

## A boot catalog that kvm-web did not load

kvm-web keeps the boot catalog in `.boot-catalog.json` in `NETBOOT_IMAGE_ROOT` (`/var/lib/kvm/images` with the shipped `/etc/pikvm/netboot.conf`) and reads it only when it starts. If the file is empty, is not a valid catalog, cannot be read, or has a record that fails the catalog's checks or repeats an id, kvm-web starts without it and leaves the file as it is:

- The kvm-web log says why ("Netboot: boot catalog ... was not loaded: ..."), and `GET /api/netboot` and `GET /api/boot-images` report `catalogStatus: "degraded"` with the reason in `catalogError`.
- The console's Boot section and Overview show "Boot catalog not loaded", and the hub monitor raises a fault of that name.
- PXE clients keep getting the menu from before the restart, with its default. If there was no menu, or it was empty, kvm-web writes one that lists no images.
- Adding, selecting and deleting images return 503 until the catalog loads.

To recover, as root on the hub:

1. Copy the file aside first, for example `cp -p /var/lib/kvm/images/.boot-catalog.json /root/boot-catalog.damaged`.
2. Repair the problem `catalogError` names (it counts image records from 1), or put back an earlier copy. Or move the file away: kvm-web then starts with an empty catalog and a menu with no images. The image files stay in the image directory, so they can be added again from Pi storage; iSCSI and iPXE script entries have to be entered again.
3. Run `systemctl restart kvm-web`, which briefly interrupts the console.
4. Check that the Boot section lists the images again, or that `GET /api/netboot` reports `catalogStatus: "ok"` and the expected `imageCount`.

Copy the file aside before rolling back to a release without this check as well: older kvm-web rewrites the catalog when it starts, so it replaces a damaged one with an empty catalog and drops records it cannot use.
