# Network Boot — Implementation Guide

## Goal

Make the Pi a PXE/iPXE + HTTP boot server on an isolated link (Ethernet and/or USB-NCM), with a curated image catalog and optional iSCSI LUNs. Integrates with GUI Boot tab (Feature 13) and agent `boot_select` tool (Feature 5/11).

## Current baseline

- USB mass-storage ISO/NBD only (`set_usb_image`, UDC rebind in C++)
- No dnsmasq, no TFTP, no iPXE, no dedicated boot iface

## Target architecture

```
[Target firmware] --PXE/HTTP--> [dnsmasq :67/:69] on eth-boot|usb0
                      |
                      +-------> [nginx or mongoose] /boot /images
                      |
                 iPXE menu.ipxe (generated)
                      |
         kernel+initrd OR sanboot iSCSI --> [LIO on Pi NVMe]
```

## Work packages

### WP1 — Host networking

**Files / units**
- `config/netboot.conf`
- `system/kvm-netboot.service`
- `scripts/netboot_setup.sh`

**`netboot.conf` schema**
```
ENABLE=1
IFACE=eth1
ADDR=192.168.66.1/24
DHCP_RANGE=192.168.66.50,192.168.66.100
TFTP_ROOT=/var/lib/kvm/tftp
HTTP_ROOT=/var/lib/kvm/http
IMAGE_ROOT=/var/lib/kvm/images
MENU_PATH=/var/lib/kvm/http/boot/menu.ipxe
```

**Steps**
1. Add udev rule or `networkd` `.network` for `IFACE` static address; `RequiredForOnline=no`; no default route
2. `sysctl` IP forward **off** between boot iface and uplink (avoid becoming a rogue router)
3. Validate with `ping` from a laptop plugged into that NIC

### WP2 — dnsmasq + iPXE artifacts

1. Install `dnsmasq`, disable system DNS conflict (`bind-interfaces`, listen only on `IFACE`)
2. Proxy or authoritative DHCP per topology (see `01-proxy-dhcp-tftp-ipxe.md`)
3. Download/build iPXE `ipxe.efi`, `undionly.kpxe`; place in `TFTP_ROOT`
4. Embedded script or `dhcp-option` filename chain to `menu.ipxe` via HTTP

**dnsmasq snippet (authoritative isolated link)**
```
interface=eth1
bind-interfaces
dhcp-range=192.168.66.50,192.168.66.100,12h
enable-tftp
tftp-root=/var/lib/kvm/tftp
dhcp-boot=ipxe.efi
# BIOS clients may need undionly.kpxe via arch tagging — configure per test matrix
```

### WP3 — Image catalog service

**On-disk layout** — see `02-image-catalog-http.md`

**Code**
- Implement catalog control APIs **in kvm-web** (or localhost sidecar **only if** kvm-web proxies under `/api/boot-images/*` with auth). **No** direct Caddy→:8001 (see [ARCHITECTURE.md](../ARCHITECTURE.md)).
- Static kernels/initrds: Caddy `file_server` under `/boot-images/` (or HTTP_ROOT), not a separate nginx daemon for MVP.

**APIs** (frozen catalog)
- `GET /api/boot-images` (not `/api/images` — that name is retired to avoid colliding with USB `/api/files`)
- `GET|PATCH /api/netboot`
- `POST /api/boot/select` `{ "id": "alpine-diskless" }` → rewrite `menu.ipxe` + `current.json`
- `GET /api/boot/current`

**menu.ipxe generation**
```
#!ipxe
kernel http://192.168.66.1/images/${id}/vmlinuz ${cmdline}
initrd http://192.168.66.1/images/${id}/initrd
boot
```

### WP4 — iSCSI (basic)

1. Install `targetcli` / configure LIO
2. Backing file on NVMe (`07` guide)
3. CHAP secrets in `/etc/kvm/iscsi-chap` (mode 600)
4. Catalog `meta.json` flag `requires_iscsi` + initiator cmdline template
5. API `GET/POST /api/iscsi/luns`

### WP5 — systemd integration

Order: `network-online` for boot iface → `kvm-netboot` → catalog → `kvm-web`

`install.sh` additions: packages, dirs, enable unit, example images download script `scripts/fetch_default_images.sh`.

### WP6 — GUI + agent hooks

- Boot tab lists images; select calls API
- Audit every `boot/select`
- Agent tool wraps same API

## Test plan

| Test | Pass |
|---|---|
| UEFI PXE | iPXE menu appears |
| Select Alpine | Boots to login |
| Disable unit | No DHCP on iface; KVM USB still works |
| Wrong iface | Refuses start if `IFACE` missing |
| Concurrent upload + PXE | Video/HID remain usable |

## Metrics (eval)

Log to `/var/lib/kvm/metrics/netboot.jsonl`: `t_dhcp`, `t_ipxe`, `t_kernel`, `t_shell`.

## Rollout order

WP1 → WP2 → WP3 → GUI stub → WP4 → WP5 polish → agent tool
