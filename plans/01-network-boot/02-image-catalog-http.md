# Network Boot — Image Catalog & HTTP Delivery

## Problem

iPXE needs a known set of kernels/initramfs/ISOs and a way for engineers (and later the agent) to choose one. Today’s `uploads/` ISO list is USB-gadget-centric and not structured for network boot.

## Approach

### Image layout

```
/var/lib/kvm/images/
  alpine-diskless/
    vmlinuz
    initramfs-lts
    meta.json          # name, version, arch, ram_mb, tags
  debian-live/
    ...
  memtest86+/
  clonezilla/
```

`meta.json` example fields: `id`, `display_name`, `boot_mode` (`ipxe` | `uefi-http`), `kernel`, `initrd`, `cmdline`, `min_ram_mb`, `destructive` (bool for agent gating).

### Serving

- Static HTTP for blobs via **Caddy file_server** (see ARCHITECTURE): `menu.ipxe` + `/boot-images/<id>/...`
- Control APIs on **kvm-web** only (auth). USB uploads remain `/api/files` — separate namespace.

### API (frozen)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/boot-images` | List PXE/netboot catalog |
| `POST` | `/api/boot-images/import` | Register/copy into catalog |
| `DELETE` | `/api/boot-images/:id` | Remove |
| `POST` | `/api/boot/select` | Set next boot target; regenerate `menu.ipxe` |
| `GET` | `/api/boot/current` | What will be offered on next PXE |
| `GET\|PATCH` | `/api/netboot` | Enable/status for boot service |

### Web UI

- New **Boot Catalog** section in redesigned dashboard (Feature 4)
- Show RAM requirement, tags, last-used
- “Boot this next” + optional “force PXE on next power cycle” (needs BIOS control / BMC)

### Default RAM-only images (MVP set)

1. Alpine diskless (repair shell)
2. Debian Live
3. memtest86+
4. Clonezilla

### Acceptance

- Selecting an image updates what iPXE offers within &lt;2s
- Catalog survives reboot
- USB ISO upload path still works (no regression)
