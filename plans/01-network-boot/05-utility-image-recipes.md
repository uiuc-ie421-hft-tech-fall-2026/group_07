# Network Boot — Utility-Image Recipes (Debian Live, memtest86+, Clonezilla)

**Status:** Offline recipe specification for [BOOT02 (#87)](https://github.com/ShadoHax/ie421fa26/issues/87). **Not** Live-verified on target hardware through the hub boot catalog. No real SHA-256 digests are embedded here; operators must supply and verify approved upstream digests before staging any image.

**Related:** [Network Boot README](README.md) · [Image Catalog & HTTP](02-image-catalog-http.md) · [Minimal Live Images](04-minimal-live-images.md) · [NETBOOT-CONTROL.md](../../group_07_project-main/docs/NETBOOT-CONTROL.md) · [R07 operator acceptance](../REMOTE-ACCEPTANCE-2026-12-19.md#r07) · [Memory Diagnostics](../08-memory-diagnostics/README.md)

---

## 1. Evidence separation rules

Keep every stage and image role recorded separately. Never treat an earlier stage or different image role as proof of a later stage:

| Evidence layer | What it proves | What it does **not** prove |
|---|---|---|
| Catalog entry & rendered `menu.ipxe` | `kvm-web` accepted the entry and emitted `chain` or `sanboot` syntax | That the wrapper script or referenced assets exist, or that firmware fetched them |
| Anonymous HTTP GET on `boot_asset_server.py` | The boot asset server returned bytes to an unauthenticated network peer | Selector identity, iPXE script execution, or target OS boot |
| **Installer** (e.g., Debian `netinst`, Ubuntu installer) | An OS installer booted over PXE (the prior 2026-12-15 X9 proof booted Debian `netinst`, **not** Debian Live) | Debian Live boot or non-destructive utility boot |
| **Live OS** (Debian Live) | `live-boot` fetched `filesystem.squashfs` into RAM and reached a live shell/desktop prompt | Installer operation, persistence, or disk-imaging utility proof |
| **Utility** (memtest86+) | Hub-served catalog entry booted memtest86+ to its banner / Pass 0 start screen | Prior manual X10 sample equivalence, multi-hour memory qualification, or physical DIMM-slot localization ([08-memory-diagnostics](../08-memory-diagnostics/README.md)) |
| **Utility, destructive-capable** (Clonezilla Live) | Hub-served catalog entry reached the interactive Clonezilla mode-selection menu with zero disk writes | Any clone, wipe, backup, or restore operation |
| No residual network dependency | After load, disconnecting or blocking the boot link leaves the RAM environment responsive | Persistence across reboot |

---

## 2. What `src/netboot.cpp` and `boot_asset_server.py` can express today

Reviewed against [`src/netboot.cpp`](../../group_07_project-main/src/netboot.cpp) (`BootImage`, `image_available`, `build_menu`, `valid_catalog_record`, `route_import`) and [`scripts/boot_asset_server.py`](../../group_07_project-main/scripts/boot_asset_server.py) (`make_handler`), plus [`scripts/netboot_setup.sh`](../../group_07_project-main/scripts/netboot_setup.sh):

- **Hub PXE loaders:** `netboot_setup.sh` serves `undionly.kpxe` for Legacy BIOS (`pcbios`) and `snponly.efi` for x86-64 UEFI (`efi`). Full `ipxe.efi` is intentionally **not** used because it hung on the X9 Intel 82574 NIC (see [NETBOOT-CONTROL.md](../../group_07_project-main/docs/NETBOOT-CONTROL.md)).
- **Network modes:** In `NETBOOT_MODE=isolated`, dnsmasq sends empty `router` and `dns-server` options, so kernel `fetch=` URLs **must** use `${boot-server}` (IPv4 `host:port`), never DNS hostnames. In `NETBOOT_MODE=proxy` with `ADDR=auto`, `kvm-web` stores hub-served `.ipxe` scripts as `http://hub/<path>` and expands them to `http://${boot-server}/<path>` when rendering `menu.ipxe`.
- **Current `BootImage` fields:** `id`, `name`, `filename`, `source`, `sourceUrl`, `iscsiTarget`, `size`, `createdAt`.

| Capability | Current status | Detail |
|---|---|---|
| Single flat image file (`local`, `upload`, `url`) | **Supported (wrong loader for these 3 utilities)** | `build_menu` always emits `sanboot http://${boot-server}/boot-images/<filename> \|\| goto failed`, never `kernel` or `chain`. |
| Chained `.ipxe` script (`source: "ipxe"`) | **Supported (with gaps)** | `valid_ipxe_script_url` accepts plain HTTP(S) URLs ending in `.ipxe` (no query, fragment, credentials, or shell metacharacters). `build_menu` emits `chain <url> \|\| goto failed`. |
| Local escape fallback | **Supported** | `menu.ipxe` defaults to `boot_local` (`iseq ${platform} pcbios && sanboot --no-describe --drive 0x80 \|\|` then `exit`) after 5s timeout when nothing is selected, or jumps straight to `boot_local` when no available image exists. |
| Multi-file bundles (`kernel` + `initrd` + `filesystem.squashfs`) | **Not expressed** | No manifest or multi-asset check exists. `image_available()` for `source: "ipxe"` checks only `!image.source_url.empty()`, so a missing wrapper, `initrd`, or `squashfs` still reports `available: true, availability: "unverified"` and remains in `menu.ipxe`. |
| Bare `.efi` or `.bin` registration | **Not expressed** | `valid_ipxe_script_url` rejects non-`.ipxe` URLs; `local`/`upload`/`url` emit `sanboot`, which does not `chain` a PE/COFF `.efi` or boot a Linux-format `.bin` kernel. |
| Firmware / arch gating in `menu.ipxe` | **Not expressed** | `build_menu` displays every available entry to both BIOS (`undionly.kpxe`) and UEFI (`snponly.efi`). Platform branching must live inside the chained `.ipxe` wrapper today. |
| Direct `kernel`, `initrd`, `cmdline` fields | **Not expressed** | The proposed `meta.json` fields in [02-image-catalog-http.md](02-image-catalog-http.md) are not read by `src/netboot.cpp`. |
| `min_ram_mb`, role (`installer`/`live`/`utility`), `destructive` | **Not expressed** | Cannot warn operators/agents before selecting Clonezilla or distinguish Debian Live from Debian `netinst`. |
| Source SHA-256 digest verification | **Not expressed** | Neither `route_import`, `upload_complete`, nor `read_catalog` stores or checks SHA-256 digests. |
| Subdirectory utility layout on `boot_asset_server.py` | **Not expressed** | `make_handler` serves only `/boot/menu.ipxe`, flat `/boot-images/<basename>` (regex `[A-Za-z0-9][A-Za-z0-9_.-]{0,179}`, no `/`, `..`, or symlinks), and `/rescue/alpine/<path>`. |
| Flat-basename staging caveat | **Workaround only** | Placing wrapper `.ipxe` scripts and component blobs directly in `NETBOOT_IMAGE_ROOT` lets `boot_asset_server.py` serve them today, **but** `GET /api/boot-images` also lists those component files under `localFiles` (do **not** import them as `source: "local"`), and `boot_asset_server.py` serves `.ipxe` under `/boot-images/` as `application/octet-stream` with `Cache-Control: public, max-age=3600` (unlike `/boot/menu.ipxe` and `/rescue/alpine/*.ipxe`, which send `text/plain; charset=utf-8` and `no-store`). |

---

## 3. Proposed narrow catalog change (specification only — not yet implemented)

Do **not** implement this in BOOT02. Before replacing the flat-basename `.ipxe` wrapper workaround with native catalog support, make this minimal, backwards-compatible change in a dedicated task:

1. **Allowlisted utility asset route in `scripts/boot_asset_server.py`:** Add `/boot-utilities/<id>/<relative-path>` mirroring `/rescue/alpine/` (`O_NOFOLLOW`, segment allowlist regex, no `..`, `text/plain; charset=utf-8` + `Cache-Control: no-store` for `.ipxe`, `application/octet-stream` for binaries/squashfs). Keeps utility bundles out of `NETBOOT_IMAGE_ROOT`'s `localFiles` list.
2. **Optional fields on `BootImage` in `src/netboot.cpp`** (defaults keep existing `.boot-catalog.json` records valid):
   - `role`: `"installer" | "live" | "utility"` (default `""` for legacy entries).
   - `destructive`: boolean (default `false`; set `true` for Clonezilla and disk-wipe tools so UI/agent gates warn before selection).
   - `firmware`: subset of `["efi", "pcbios"]` (default both; `build_menu` gates or emits an explicit unsupported notice when `${platform}` does not match).
   - `minRamMb`: unsigned integer (informational + preflight note).
   - `sha256`: lowercase 64-hex string (optional for legacy records; required by policy for new utility imports).
   - `loader`: `"sanboot" | "ipxe-chain" | "efi-chain" | "linux-kernel"` (allows registering bare `.efi` via `chain` or Linux-format `.bin` via `kernel` + `boot` without forcing wrapper scripts or misusing `sanboot`).
   - `assets`: optional array of `{ "filename", "size", "sha256" }` checked by `image_available()` so a missing or truncated `initrd` or `filesystem.squashfs` marks `available: false, availability: "missing"` and omits the item from `menu.ipxe`.
3. **Verification:** Extend `test_netboot_api.py` and `test_boot_asset_server.py` to test missing bundle assets, mismatched SHA-256, firmware mismatch, and non-`localFiles` isolation.

Until that change lands, use the **flat-basename workaround** with `.ipxe` wrapper scripts below and verify every digest and asset manually before selecting an entry.

---

## 4. Shared source-digest verification gate

Before staging any of the three recipes:

1. Download the official release artifact **and** its upstream signed checksum manifest on an offline-reviewed workstation (never skip TLS verification).
2. Verify the manifest signature with the upstream project's signing key / distro keyring.
3. Verify the downloaded artifact matches the signed manifest (`sha256sum -c`).
4. Extract only the required files listed in the recipe below, record the SHA-256 of each extracted file **and** the `.ipxe` wrapper script, and copy them with flat basenames into `NETBOOT_IMAGE_ROOT` (no symlinks, world-readable regular files).
5. Confirm every `http://${boot-server}/boot-images/<asset>` referenced by the wrapper returns HTTP `200` from `boot_asset_server.py` before selecting the catalog entry.

```sh
# Example operator verification command (run outside the target, against signed upstream manifest)
sha256sum -c SHA256SUMS
# Record extracted component digests separately after extraction and renaming:
sha256sum debian-live-vmlinuz debian-live-initrd.img debian-live-filesystem.squashfs debian-live.ipxe
```

---

## 5. Recipe 1 — Debian Live (`debian-live`)

- **Role:** `live` (**not** Debian `netinst` / installer).
- **Recommended variant:** Official Debian Live `amd64` `standard` ISO (minimal, no full desktop needed per [04-minimal-live-images.md](04-minimal-live-images.md)).
- **Loader mode:** Both **UEFI x86-64** (`snponly.efi`, `${platform} == efi`) and **Legacy BIOS** (`undionly.kpxe`, `${platform} == pcbios`) via iPXE `kernel` + `initrd` + `live-boot` HTTP `fetch=`. Do **not** use `sanboot` on the ISO.
- **Secure Boot:** Disable Secure Boot on the target when chaining an unsigned/shim-less kernel directly from `snponly.efi` (record separately if a signed shim chain is ever validated).
- **RAM dependency:** `fetch=` downloads `filesystem.squashfs` completely into RAM during initramfs (`size(vmlinuz) + size(initrd.img) + size(filesystem.squashfs) + writable tmpfs overlay + userspace headroom`). Require target RAM ≥ `2 × size(filesystem.squashfs) + 512 MiB` before attempting boot; record actual idle RAM on the target per `BOOT05`.
- **Network dependency after boot:** None once `fetch=` completes into RAM (verify separately before claiming RAM-only behavior).
- **Multi-NIC note:** `BOOTIF=01-${netX/mac:hexhyp}` selects the active iPXE NIC for `live-boot` DHCP; on servers with multiple NICs, add `live-netdev=<ifname>` only if early userspace picks the wrong port.

### Required assets and operator-supplied digests

| Source path inside Debian Live ISO | Flat staged name in `NETBOOT_IMAGE_ROOT` | Release / Digest (operator-supplied — do **not** invent) |
|---|---|---|
| Release ISO (`debian-live-<release>-amd64-standard.iso`) | *(keep off boot root; staging host only)* | `<operator-supplied-sha256-from-signed-SHA256SUMS>` |
| `live/vmlinuz` | `debian-live-vmlinuz` | `<operator-supplied-sha256-after-extraction>` |
| `live/initrd.img` | `debian-live-initrd.img` | `<operator-supplied-sha256-after-extraction>` |
| `live/filesystem.squashfs` | `debian-live-filesystem.squashfs` | `<operator-supplied-sha256-after-extraction>` |
| Generated wrapper script | `debian-live.ipxe` | `<operator-supplied-sha256-after-review>` |

Verify upstream ISO checksums via Debian's official `SHA256SUMS` + `SHA256SUMS.sign` before extraction. Record the exact `<release>`, download date, and verifying operator in the acceptance log.

### Wrapper script (`debian-live.ipxe`)

```ipxe
#!ipxe
# Debian Live (amd64 standard) — Live OS only, NOT Debian netinst installer.
# Optional: append console=tty0 console=ttyS1,115200 on targets with COM2 SOL.
iseq ${platform} efi goto boot_live
iseq ${platform} pcbios goto boot_live
goto unsupported

:boot_live
initrd --name debian-live-initrd.img http://${boot-server}/boot-images/debian-live-initrd.img || goto failed
kernel http://${boot-server}/boot-images/debian-live-vmlinuz initrd=debian-live-initrd.img boot=live components ip=dhcp BOOTIF=01-${netX/mac:hexhyp} fetch=http://${boot-server}/boot-images/debian-live-filesystem.squashfs || goto failed
boot || goto failed

:unsupported
echo Unsupported firmware platform: ${platform} (debian-live recipe requires x86_64 efi or pcbios).
goto shell

:failed
echo Debian Live boot failed; verify flat-staged assets in boot-images and check boot listener logs.
goto shell

:shell
shell
```

*(UEFI note: `initrd --name debian-live-initrd.img` paired with `initrd=debian-live-initrd.img` on the `kernel` line is required so the UEFI Linux EFI stub finds the initrd loaded by `snponly.efi`.)*

### Current catalog registration (flat-basename workaround)

```json
POST /api/boot-images/import
{
  "source": "ipxe",
  "name": "Debian Live (amd64 standard)",
  "url": "http://192.168.66.1:8001/boot-images/debian-live.ipxe"
}
```

Replace `192.168.66.1:8001` with the active `NETBOOT_HTTP_HOST` (in `ADDR=auto` mode `kvm-web` rewrites the matching authority to `http://hub/boot-images/debian-live.ipxe`). Do **not** register `debian-live-vmlinuz`, `debian-live-initrd.img`, or `debian-live-filesystem.squashfs` as `source: "local"`.

### Stop / success screen & R07 acceptance criteria

- **Stop / success screen:** Debian Live login/shell prompt (default `standard` console login, **not** `debian-installer`). Confirm `/proc/cmdline` contains `boot=live` and `fetch=http://.../debian-live-filesystem.squashfs`.
- **R07 checklist (per run, one approved image):**
  - [ ] Operator recorded exact Debian Live release version, signed `SHA256SUMS` verification, and extracted asset SHA-256 digests.
  - [ ] All 4 staged files return HTTP `200` on `boot_asset_server.py` (no missing `initrd` or `filesystem.squashfs`).
  - [ ] Target booted via the hub catalog / `menu.ipxe` (firmware mode `efi` or `pcbios`, Secure Boot state, catalog entry ID, and timestamps recorded).
  - [ ] Reached the Debian Live prompt — **never** entered or started an OS installer; explicitly recorded as **Live OS**, separate from the 2026-12-15 Debian `netinst` run.
  - [ ] Confirmed zero target-disk modifications and separately verified post-load behavior without boot-link dependency.
  - [ ] Cleared/restored `/api/boot/select` and confirmed normal local-disk boot via `boot_local` escape.

---

## 6. Recipe 2 — memtest86+ (`memtest86plus`)

- **Role:** `utility` (**not** a prior manual X10 sample, **not** the `services/kvm-mcp/memtest.py` parser fixture, and **not** physical DIMM-slot localization).
- **Loader mode (firmware-split — critical):**
  - **UEFI x86-64 (`snponly.efi`, `${platform} == efi`):** `chain http://${boot-server}/boot-images/mt86plus-x64.efi || goto failed` (standalone PE/COFF EFI application).
  - **Legacy BIOS (`undionly.kpxe`, `${platform} == pcbios`):** `kernel http://${boot-server}/boot-images/mt86plus-x64.bin || goto failed` then `boot || goto failed` (Linux zImage/bzImage-format binary, **not** `.efi` and **not** `memdisk`).
  - **Unsupported `${platform}`:** Jump to `:unsupported`, print `${platform}`, and return to `:shell` (never try to run `.efi` on BIOS or `.bin` on UEFI).
- **Secure Boot:** Disable Secure Boot on the target — default motherboard Microsoft third-party UEFI CA databases do not trust upstream Memtest86+ signatures.
- **Catalog limitation note:** Neither `mt86plus-x64.efi` nor `mt86plus-x64.bin` can be registered directly today (`valid_ipxe_script_url` rejects non-`.ipxe` extensions, and `source: "local"` emits `sanboot`). Use the `.ipxe` wrapper below until the narrow catalog change in §3 adds `loader: "efi-chain" | "linux-kernel"`.
- **RAM dependency:** Single-digit MiB class binary (exact size depends on pinned release). Runs entirely from memory with zero residual network dependency after transfer, relocating itself to test remaining RAM. Does not write to any disk.
- **Headless / SOL caveat:** Standard Memtest86+ renders to VGA/UEFI GOP. Verify whether your pinned release supports serial console output (e.g., `console=ttyS1,115200` on newer builds) before relying on SOL rather than BMC video.

### Required assets and operator-supplied digests

Obtain binaries from the official Memtest86+ release (`memtest.org` / `memtest86plus/memtest86plus` GitHub release) or a signed distro package (e.g., `memtest86+` matching `x86_64`).

| Upstream artifact | Flat staged name in `NETBOOT_IMAGE_ROOT` | Release / Digest (operator-supplied — do **not** invent) |
|---|---|---|
| Official release archive or signed distro package | *(staging host only)* | `<operator-supplied-sha256-and-upstream-signature-ref>` |
| x86-64 UEFI binary (`mt86plus_x64.efi` / `memtest86+x64.efi`) | `mt86plus-x64.efi` | `<operator-supplied-sha256-after-extraction>` |
| x86-64 BIOS zImage binary (`mt86plus_x64.bin` / `memtest86+x64.bin`) | `mt86plus-x64.bin` | `<operator-supplied-sha256-after-extraction>` |
| Generated wrapper script | `memtest86plus.ipxe` | `<operator-supplied-sha256-after-review>` |

### Wrapper script (`memtest86plus.ipxe`)

```ipxe
#!ipxe
# memtest86+ (x86_64) — firmware-split loader wrapper.
# Disable UEFI Secure Boot unless a locally trusted signature is enrolled.
iseq ${platform} efi goto boot_efi
iseq ${platform} pcbios goto boot_bios
goto unsupported

:boot_efi
chain http://${boot-server}/boot-images/mt86plus-x64.efi || goto failed
goto shell

:boot_bios
kernel http://${boot-server}/boot-images/mt86plus-x64.bin || goto failed
boot || goto failed

:unsupported
echo Unsupported firmware platform: ${platform} (memtest86+ recipe requires x86_64 efi or pcbios).
goto shell

:failed
echo memtest86+ boot failed; verify flat-staged binary matching ${platform} and Secure Boot setting.
goto shell

:shell
shell
```

### Current catalog registration (flat-basename workaround)

```json
POST /api/boot-images/import
{
  "source": "ipxe",
  "name": "memtest86+ (x86_64)",
  "url": "http://192.168.66.1:8001/boot-images/memtest86plus.ipxe"
}
```

Replace `192.168.66.1:8001` with the active `NETBOOT_HTTP_HOST`. Do **not** register `mt86plus-x64.efi` or `mt86plus-x64.bin` as `source: "local"` or `source: "ipxe"`.

### Stop / success screen & R07 acceptance criteria

- **Stop / success screen:** Memtest86+ banner displaying release version, detected CPU/RAM summary, and start of Pass 0. Stop after confirming the utility launched through the hub menu path — do **not** run multi-hour qualification or claim DIMM-slot localization under R07.
- **R07 checklist (per run):**
  - [ ] Operator recorded exact Memtest86+ version, upstream source signature verification, and SHA-256 digests for `.efi`, `.bin`, and wrapper script.
  - [ ] All 3 staged files return HTTP `200` on `boot_asset_server.py`.
  - [ ] Verified through the hub catalog / `menu.ipxe` path (recorded separately from any prior manual X10 sample and from `test_memtest.py` fixtures).
  - [ ] Recorded firmware mode (`efi` via `chain` or `pcbios` via `kernel`+`boot`), Secure Boot state, catalog entry ID, and timestamps.
  - [ ] Stopped cleanly after confirming the banner / Pass 0 screen (no disk writes, no fault-slot claim without a reviewed board map).
  - [ ] Cleared/restored `/api/boot/select` and confirmed normal local-disk boot via `boot_local` escape.

---

## 7. Recipe 3 — Clonezilla Live (`clonezilla-live`)

- **Role:** `utility` (**`destructive: true` — disk-write-capable tool; menu boot only for R07**).
- **Loader mode:** Both **UEFI x86-64** (`snponly.efi`, `${platform} == efi`) and **Legacy BIOS** (`undionly.kpxe`, `${platform} == pcbios`) via iPXE `kernel` + `initrd` + `live-boot` HTTP `fetch=`. Do **not** use `sanboot` on the ISO.
- **Secure Boot:** Disable Secure Boot on the target when launching directly from `snponly.efi` unless a signed shim chain is separately validated.
- **RAM dependency:** `fetch=` downloads `filesystem.squashfs` completely into RAM (`size(vmlinuz) + size(initrd.img) + size(filesystem.squashfs) + overlay + userspace headroom`). Require target RAM ≥ `2 × size(filesystem.squashfs) + 512 MiB` before attempting boot; record actual idle RAM per `BOOT05`.
- **Network dependency after boot:** None once `fetch=` completes into RAM (R07 stops at the menu and never mounts a remote image repository).
- **Safety boundary:** Pass `ocs_live_run=ocs-live-general` and `ocs_live_batch=no` (no POSIX quotes, because iPXE does not strip quotes when building Linux kernel command lines). **Never** add `ocs-sr`, `ocs_live_batch=yes`, `ocs_repository=`, or target-disk wipe/restore arguments to this recipe.

### Required assets and operator-supplied digests

Extract from an official Clonezilla Live `amd64` `.zip` or `.iso` release after verifying Clonezilla's signed `CHECKSUMS.TXT` + `CHECKSUMS.TXT.gpg` manifest.

| Source path inside Clonezilla Live release | Flat staged name in `NETBOOT_IMAGE_ROOT` | Release / Digest (operator-supplied — do **not** invent) |
|---|---|---|
| Release ISO/ZIP (`clonezilla-live-<release>-amd64.{iso,zip}`) | *(staging host only)* | `<operator-supplied-sha256-from-signed-CHECKSUMS.TXT>` |
| `live/vmlinuz` | `clonezilla-vmlinuz` | `<operator-supplied-sha256-after-extraction>` |
| `live/initrd.img` | `clonezilla-initrd.img` | `<operator-supplied-sha256-after-extraction>` |
| `live/filesystem.squashfs` | `clonezilla-filesystem.squashfs` | `<operator-supplied-sha256-after-extraction>` |
| Generated wrapper script | `clonezilla-live.ipxe` | `<operator-supplied-sha256-after-review>` |

### Wrapper script (`clonezilla-live.ipxe`)

```ipxe
#!ipxe
# Clonezilla Live (amd64) — interactive menu ONLY; NO unattended clone/restore flags.
# Optional: append console=tty0 console=ttyS1,115200 on targets with COM2 SOL.
iseq ${platform} efi goto boot_clonezilla
iseq ${platform} pcbios goto boot_clonezilla
goto unsupported

:boot_clonezilla
initrd --name clonezilla-initrd.img http://${boot-server}/boot-images/clonezilla-initrd.img || goto failed
kernel http://${boot-server}/boot-images/clonezilla-vmlinuz initrd=clonezilla-initrd.img boot=live union=overlay username=user config components quiet noswap edd=on nomodeset nodmraid ocs_live_run=ocs-live-general ocs_live_batch=no net.ifnames=0 nosplash noprompt ip=dhcp BOOTIF=01-${netX/mac:hexhyp} fetch=http://${boot-server}/boot-images/clonezilla-filesystem.squashfs || goto failed
boot || goto failed

:unsupported
echo Unsupported firmware platform: ${platform} (clonezilla-live recipe requires x86_64 efi or pcbios).
goto shell

:failed
echo Clonezilla Live boot failed; verify flat-staged assets in boot-images and check boot listener logs.
goto shell

:shell
shell
```

### Current catalog registration (flat-basename workaround)

```json
POST /api/boot-images/import
{
  "source": "ipxe",
  "name": "Clonezilla Live (menu only)",
  "url": "http://192.168.66.1:8001/boot-images/clonezilla-live.ipxe"
}
```

Replace `192.168.66.1:8001` with the active `NETBOOT_HTTP_HOST`. Do **not** register `clonezilla-vmlinuz`, `clonezilla-initrd.img`, or `clonezilla-filesystem.squashfs` as `source: "local"`.

### Stop / success screen & R07 acceptance criteria

- **Stop / success screen:** Clonezilla Live language/keymap prompt or the interactive mode-selection menu (`Start_Clonezilla` / `device-image` / `device-device`). **STOP before choosing any disk, partition, or imaging operation.**
- **R07 checklist (per run):**
  - [ ] Operator recorded exact Clonezilla Live release version, signed `CHECKSUMS.TXT` verification, and extracted asset SHA-256 digests.
  - [ ] All 4 staged files return HTTP `200` on `boot_asset_server.py`.
  - [ ] Confirmed wrapper contains `ocs_live_run=ocs-live-general` and `ocs_live_batch=no` (no `ocs-sr`, no target-disk arguments).
  - [ ] Target booted via hub catalog / `menu.ipxe` (firmware mode, Secure Boot state, catalog entry ID, and timestamps recorded).
  - [ ] Stopped cleanly at the language/menu prompt — **zero** clone, restore, format, or disk writes performed; recorded separately from any imaging operation.
  - [ ] Cleared/restored `/api/boot/select` and confirmed normal local-disk boot via `boot_local` escape.

---

## 8. Cross-recipe failure, escape, and restoration checks

Offline fixture verification in [`tests/test_netboot_api.py`](../../group_07_project-main/tests/test_netboot_api.py) (`test_utility_recipe_ipxe_chains_and_missing_asset_gap`) checks the current binary's catalog/menu rendering, asset resolution, firmware guards, non-`.ipxe` rejection, local-disk escape, and explicitly proves the current `source: "ipxe"` missing-asset gap.

During each target-side R07 run, verify these three negative/escape paths before calling a recipe accepted:

1. **Absent asset:** Removing any referenced file (wrapper, `initrd`, `squashfs`, `.efi`, or `.bin`) causes `boot_asset_server.py` to return HTTP `404` and the wrapper/menu jumps to `:failed` → `goto shell` (never hangs silently). Remember `GET /api/boot-images` currently still reports `available: true, availability: "unverified"` for `source: "ipxe"` until §3 is implemented.
2. **Unsupported firmware:** An unrecognized `${platform}` hits `:unsupported`, prints the platform name, and returns to `:shell` instead of executing the wrong binary format.
3. **Escape to normal disk:** With no selection (or after clearing selection), `menu.ipxe` defaults to `boot_local` after 5 seconds (BIOS: `sanboot --no-describe --drive 0x80 \|\|`, UEFI: `exit` to next firmware boot device). Confirm the target returns to its normal OS after every utility run.
