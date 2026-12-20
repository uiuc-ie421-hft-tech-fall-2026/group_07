# Isolated netboot service control

`scripts/netboot_control.py enable|disable` updates the root-owned `/etc/pikvm/netboot.conf` `ENABLE` flag and starts or stops `kvm-netboot.service` and `kvm-boot-http.service`. It preserves the other configuration lines, writes the replacement atomically with mode 0600, serializes changes with a lock, and attempts to restore the previous setting and services if a systemd action fails. The underlying `netboot_setup.sh` still rejects a default-route interface and validates the boot subnet before starting DHCP.

Run this helper as root on the Pi only after the isolated boot interface and service configuration have been reviewed. `PATCH /api/netboot` queues the helper on a worker thread and returns 202; poll `GET /api/netboot` for `controlStatus` and `controlError`. Only one change runs at once. The `enabled` field reflects the last successful helper result, or the startup configuration until the first change; it does not independently probe live systemd health.

## Network modes

`NETBOOT_MODE` in `/etc/pikvm/netboot.conf` says how the hub reaches the targets:

| Mode | Wiring | What the hub's dnsmasq does |
| --- | --- | --- |
| `isolated` (default) | A port wired to the targets alone, such as a USB Ethernet adapter cabled straight to the target's NIC | Is the only DHCP server there: adds `ADDR` to `IFACE`, leases from `DHCP_RANGE` with no router or DNS, and fixed addresses from `NETBOOT_RESERVATIONS`. It refuses a port with a default route, and one where kvm-hub-net already serves DHCP. |
| `proxy` | The hub's LAN port, on the same network (VLAN) as the target, with a router handing out addresses | Proxy DHCP: offers no lease and answers only the boot requests of the MAC addresses in `NETBOOT_PROXY_MACS`. Every other machine on the LAN is ignored (dnsmasq logs `proxy-ignored`). It never changes the port's address; `ADDR` must be the address the port already has, so reserve the hub's address on the router, or use `ADDR=auto` (below). |

In proxy mode the router still gives the target its address, gateway and DNS, so the target can reach the internet while netbooting and keeps its normal network afterwards. Fixed addresses (for example the Alpine rescue target's NFS address) are reserved on the router; `NETBOOT_RESERVATIONS` is refused. The boot listener (`NETBOOT_HTTP_HOST`, port 8001) is on the LAN address, so anyone on the LAN can download the menu and the registered images without a login.

### Offer and listener matrix

The offline fixtures exercise the matrix below. “Boot answer” means the PXE/iPXE next-server, loader or menu instruction; it is separate from a router lease. The boot HTTP listener is a read-only artifact server, not the authenticated control API.

| Mode and interface state | Lease offer | Boot answer | HTTP listener |
| --- | --- | --- | --- |
| `isolated`, dedicated target-only port | Hub leases `DHCP_RANGE` on `IFACE`, with no router or DNS option | Listed BIOS/UEFI loaders, then the menu | `NETBOOT_HTTP_HOST` on the isolated `ADDR` |
| `isolated`, missing/default-route/kvm-hub-net DHCP port, invalid relationship, or interface lost before setup | None; setup refuses before dnsmasq starts | None | Not published |
| `proxy`, target MAC in `NETBOOT_PROXY_MACS` | None from the hub; the upstream router still owns addressing, gateway and DNS | Proxy DHCP answers that target's boot request | Existing LAN address (`ADDR` or `ADDR=auto`) |
| `proxy`, unrelated peer | None from the hub | None; `dhcp-ignore=tag:!kvmtarget` makes dnsmasq ignore it | Still on the LAN address by design |
| either mode, disabled through `netboot_control` | None | None | Stopped with `kvm-boot-http`; a failed service action restores the prior config/service state |

An interface disappearing between validation and setup is a fail-closed case: validation happens before the first network mutation, the failed `ip link set` stops the script, no address is added, no `/run/kvm-netboot/dnsmasq.conf` or `http-host` is published, and no responder starts. In valid proxy mode the fixture records no route, link or address mutation, so upstream addressing is retained. In valid isolated mode the hub intentionally owns the disconnected boot subnet only.

Both modes hand BIOS clients `undionly.kpxe` and UEFI clients `snponly.efi` over TFTP, then point iPXE at `http://NETBOOT_HTTP_HOST/boot/menu.ipxe`. Both loaders drive the NIC through the firmware's own network driver. The full `ipxe.efi` brings its own drivers, and on the X9's Intel 82574 it hung while configuring the port on about half the boots.

### A LAN address that can change (`ADDR=auto`)

If the router's lease for the hub cannot be reserved, set `ADDR=auto` and `NETBOOT_HTTP_HOST=auto:8001` (plain `auto` also means port 8001) in proxy mode. Isolated mode refuses `auto`.

- Each time `kvm-netboot` starts, `netboot_setup.sh` takes the first global IPv4 address on `IFACE` (`ip -o -4 addr show dev IFACE scope global`) and uses it for the proxy range and the menu URL. With no address on `IFACE` it stops with an error; start it again once the port has its lease.
- It writes the boot listener's `host:port` to `/run/kvm-netboot/http-host` just before dnsmasq starts, and removes the file when it starts or stops.
- `kvm-boot-http` waits up to 30 seconds for that file and binds to its address.
- kvm-web reads the file every second and rewrites the boot menu's `set boot-server` line when it changes. `GET /api/netboot` reports `hostStatus: "ok"` with `host` and `menuUrl`, or `hostStatus: "unresolved"` with the reason in `hostError` when the file is missing or not a `host:port`. Until then it leaves the menu file as it is.

A new lease is not picked up by itself. After the hub's address changes, run `systemctl restart kvm-netboot`; it restarts `kvm-boot-http` with it, and kvm-web follows within a second. A fixed `ADDR` and `NETBOOT_HTTP_HOST` work as before; `auto` can also be used for just one of them.

What follows the new address after that restart: the boot menu (`set boot-server`, and `set boot-host` for the address alone); iSCSI entries made with `ADDR=auto` (`docs/ISCSI.md`); the Alpine rescue, whose `boot.ipxe` takes the menu's `boot-server` and passes `kvm_rescue_server=${boot-host}` to the kernel; and the rescue test's nfsd, whose `host=` kvm-netboot rewrites (only in the file `scripts/rescue_nfs_test.py` wrote) before restarting nfs-server. Inside the rescue, `rescue-work` uses that kernel value for the NFS work disk, and the inventory and bench report helpers use it for their verified HTTPS posts rather than the bundle's older `NFS_SERVER`.

A chained `.ipxe` URL also has to reach the boot listener before those kernel arguments exist. When one is imported with the authority of the currently published boot listener, kvm-web stores it as `http://hub/<path>`; each new menu expands that alias as `http://${boot-server}/<path>`. This applies to the Alpine rescue URL and any other script the hub itself serves, while URLs for other hosts stay literal. At startup kvm-web also migrates a pre-alias catalog entry while its literal authority still is the current listener. If the lease had already moved before the upgrade, or no listener was published, that literal address is ambiguous and is not rewritten: delete and import the entry once, the same migration rule as older literal iSCSI entries. A rescue bundle built before the menu-carried server behavior still needs `rescue_nfs_test.py apply` to rebuild it.

## The boot menu

The menu lists the registered images, an iPXE shell, and "Boot from the local disk". The image selected in the Boot tab is the default; with none selected, local disk is the default, after 5 seconds. With no images registered, the menu goes straight to the local disk. That way a target whose boot order puts the network first still starts its own OS when nobody picked an image. On legacy BIOS, local boot starts the first hard disk; on UEFI, iPXE exits and the firmware moves on to the next boot device.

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

## iSCSI LUNs

The hub can also serve disks over iSCSI from files on its own storage, for targets to `sanboot` from the menu. They are off until `ISCSI_ENABLE=1` in the same file. See `docs/ISCSI.md`.
