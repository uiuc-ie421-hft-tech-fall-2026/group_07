# Network Boot — Proxy-DHCP, TFTP, and iPXE

## Problem

USB virtual media is the only remote boot path today. Network boot needs a small DHCP/TFTP/HTTP stack on a **dedicated** link to the target NIC so site DHCP is never disturbed.

## Approach

```
Target NIC ──Ethernet──► Pi eth1 (isolated)
                              │
                    ┌─────────┴─────────┐
                    │ dnsmasq (proxy)   │  DHCP offers only if PXE client
                    │ TFTP → undionly / │
                    │   ipxe.efi        │
                    │ HTTP → kernels /  │
                    │   initramfs / ISO │
                    └───────────────────┘
```

### Phases

1. **Network isolation**
   - Add second USB/NIC or use Pi’s unused interface as `eth-boot`
   - Static addressing (e.g. `192.168.66.1/24`); no default route on this iface
   - Document cabling: Pi ↔ target NIC only

2. **proxy-DHCP + TFTP**
   - Run `dnsmasq` in proxy mode (`dhcp-range=...,proxy`) so existing site DHCP remains authoritative on the target’s primary path when dual-homed; on a dedicated link, a local authoritative range is fine
   - Serve `undionly.kpxe` (BIOS) and `ipxe.efi` (UEFI) from `/var/lib/tftpboot`
   - Chainload into an embedded iPXE script that points at `http://192.168.66.1/boot/menu.ipxe`

3. **UEFI HTTP Boot**
   - Where firmware supports it, skip TFTP and point HTTP Boot URI at the same menu
   - Keep iPXE as fallback for older boards

4. **Backend integration**
   - New systemd unit: `kvm-netboot.service` (alongside `kvm-usb`, `kvm-stream`, `kvm-web`, `kvm-nbd`)
   - Config file: `config/netboot.conf` (iface, CIDR, enable flag)
   - API stubs (later wired to UI): `GET|PATCH /api/netboot` (see API-CATALOG; old `status`/`enable` paths retired)

### Implementation notes

- Prefer packaging iPXE with an embedded script rather than rewriting DHCP options per client
- Keep boot services off the uplink interface used for engineer browsers / WireGuard
- Measure: time-to-iPXE-prompt, TFTP vs HTTP transfer times (eval metric)

### Risks

| Risk | Mitigation |
|---|---|
| Target dual-NIC picks wrong DHCP | Dedicated cable; proxy mode; document BIOS boot NIC priority |
| Pi SD card I/O starvation during image serve | Prefer USB3 SSD or tmpfs for hot images; rate-limit concurrent boots |
| Conflicting with USB gadget DHCP-less setup | Separate iface; never bind dnsmasq to uplink |

### Acceptance

- Cold PXE into iPXE menu on a test desktop and a server-class board
- UEFI HTTP Boot works on at least one supported firmware
- Disabling `kvm-netboot` leaves KVM USB/video path unaffected

---

## Detailed bring-up runbook

### Day 1 — Layer 2/3 only

1. Plug USB-Ethernet adapter → note iface (`ip link`)
2. `networkd` file `/etc/systemd/network/10-eth-boot.network`:
   ```
   [Match]
   Name=eth1
   [Network]
   Address=192.168.66.1/24
   LinkLocalAddressing=no
   LLMNR=no
   ```
3. `ip addr show eth1` → expect `.1`
4. Laptop static `.2` → ping `.1`

### Day 2 — DHCP/TFTP

1. `apt install dnsmasq`
2. Disable stub resolver conflict if needed
3. Config in `/etc/dnsmasq.d/kvm-netboot.conf` (listen-address / interface binding)
4. Place `ipxe.efi` in tftp root; `chmod` readable
5. Target UEFI: Boot from NIC → should pull file (watch `journalctl -u dnsmasq -f` and tcpdump port 67/69)

### Day 3 — HTTP menu

1. Serve `menu.ipxe` with a one-line kernel/initrd pointing at Alpine
2. Confirm iPXE fetches over HTTP (tcpdump 80)
3. Only then wire catalog generator (`02-image-catalog-http.md`)

### Debug cheatsheet

| Symptom | Check |
|---|---|
| No DHCP | iface down; dnsmasq not listening; wrong cable |
| DHCP ok, no TFTP | filename option; file perms; firewall |
| iPXE but HTTP fail | URL host must be `192.168.66.1` not hostname |
| Works once then stops | DHCP lease / multiple servers on link |

Full package order: see [IMPLEMENTATION.md](IMPLEMENTATION.md).
