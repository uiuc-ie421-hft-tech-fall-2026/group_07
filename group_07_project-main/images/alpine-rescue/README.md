# Alpine rescue and NFS work storage

Standalone tooling for the selected [alternate dashboard plan](../../../plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md): boot an x86_64 target into Alpine in RAM and retain selected work on a Pi-hosted NFS export. The Pi is the file/storage server, not the machine booting this x86_64 image. Other target architectures need a separately verified recipe.

This branch builds the feature independently. It does not change the application, DHCP setup, installer, GPIO, USB uploads, or teammate boot catalog. It prepares files for an operator to review and deploy; running the builder never mounts filesystems, starts services, or changes host networking.

## What is implemented

- Download and SHA-256 verification of the pinned official Alpine **3.24.3 x86_64** netboot archive; extraction of its `lts` kernel, initramfs and modloop without arbitrary archive extraction.
- A signed Alpine package repository containing the recursive base/NFS dependencies, plus an offline package-install check and a file checksum manifest.
- A local-only iPXE recipe and deterministic `apkovl` overlay with Alpine's default boot services and the `rescue-work` helper.
- NFSv4 configuration restricted to one target IP, identity squashing, a new-storage preparation script, and an HTTP site bound to the boot-network address.
- Manual mount/status commands and a marker that an operator can verify after reboot. Missing or wrong NFS mounts fail; the helper never reports a RAM directory as persistent storage.
- A read-only `rescue-edac` collector that emits a JSON snapshot of kernel EDAC controller and DIMM counters when exposed by the target hardware; missing counters are `null` and absent EDAC support is `unavailable`.
- A read-only `rescue-inventory` collector that emits bounded DMI system, board, and BIOS identity fields when exposed by the target firmware; absent or unsafe values are `null`.
- A read-only `rescue-clock` capability probe that lists PTP clock devices exposed by the rescue kernel; it does not measure synchronization, offset, or drift.
- A `rescue-bench` workload runner that executes a provisioned phase spec (settle/load/recovery) with busybox-only RAM-only load and emits the run's in-band report as JSON, plus `rescue-bench-report` posting it to `/api/experiment/report` over verified HTTPS like the inventory report. Aborts (SIGTERM/SIGINT) still report partial measurements honestly. See [runtime/BENCH.md](runtime/BENCH.md); it is a meter, not a knob — nothing is tuned, rebooted, or written to target disks.

The root filesystem remains in RAM. This is **NFS work-data persistence**, not an NFS root, an overlay root, or a persistent operating-system installation. No target disk is automatically mounted or modified. The stock Alpine console login behavior is retained; no SSH server or remote shell is enabled by this recipe.

## Build without a Pi

The Python builder needs Python 3.10+ and uses only the standard library. Package staging needs the matching Alpine release in a disposable Linux container (root inside that container). Docker on an ARM host uses the x86_64 platform explicitly.

From this directory:

```sh
mkdir -p work
python3 rescue.py fetch --output work/assets

docker run --rm --platform linux/amd64 \
  -v "$PWD:/source:ro" -v "$PWD/work:/output" \
  alpine:3.24 sh /source/stage-packages.sh /output/packages

cp example.json work/target.json
# Edit work/target.json for the dedicated boot subnet and target.
python3 rescue.py build --assets work/assets --packages work/packages \
  --config work/target.json --output work/bundle
```

To change only the configuration (a new hub or target address, another export), rebuild from an existing bundle instead. No Docker, Alpine mirror or internet access is needed, so this runs on the hub itself:

```sh
python3 rescue.py build --from-bundle /var/lib/kvm/rescue/alpine \
  --config work/target.json --output work/bundle-2
```

It checks every kernel, modloop and package file of the old bundle against the checksums its `meta.json` recorded, hard-links them when both bundles are on one filesystem (copies otherwise), and writes a new overlay, `boot.ipxe`, `nfs/` files and `meta.json`. `scripts/rescue_nfs_test.py` does this for the T9 test.

All output directories must be new. A failed build removes its temporary staging files; an existing bundle is never intentionally replaced. Keep separate versioned bundles rather than rebuilding into a live HTTP directory.

`fetch` pins the release archive's size and SHA-256 from [Alpine's release metadata](https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/x86_64/latest-releases.yaml), recorded in `release.json`. It streams the download and copies only three regular files. If the local Python installation lacks trusted TLS certificates, fix its CA configuration or download the archive using a correctly configured TLS client and use `--archive PATH`; checksum verification still applies. TLS verification is never disabled.

The v3.24 package repository receives updates and keeps only the newest build of each package, so staging pins the 3.24 release line rather than a point release: pinning `alpine-base=3.24.3-r0` stopped resolving the day 3.24.4 shipped. Staging retains the original signed index, verifies package installation against Alpine's keys without network access, and records the point release it actually got (`release`, e.g. 3.24.4) and the exact package snapshot in `packages.json`. The builder accepts packages from the same release line as the pinned netboot archive (`release.json`), which stays pinned exactly. Retain that directory and `assets.json` to rebuild from the same inputs. Moving to a new release line (3.25) requires updating `release.json`, the staging `series`, tests, and CI together. The Python builder checks those recorded file hashes; it does not replace APK's signature/dependency checks.

The target needs only the Pi's boot-network HTTP and NFS services. It does not download packages from the internet during boot. Internet access is needed on the build machine for initial staging.

## Configuration and generated files

`example.json` describes a private IPv4 boot subnet (RFC 1918, or RFC 6598 shared space such as a 100.64.0.0/10 LAN in proxy mode), its Pi address, boot HTTP port 8001, one target address, a stable target ID, and an export directory under `/srv` or `/mnt`. Addresses must be distinct usable hosts in the same subnet. The generator cannot infer whether that subnet is physically isolated; the operator must verify the wiring/VLAN. Reserve the configured target IP in DHCP, because the export permits exactly that address. Port 80 remains the default for standalone use when `boot_port` is omitted.

Optional `serial_console` (for example `ttyS1,115200`, the X9's COM2 behind its serial over LAN) adds `console=tty0 console=ttyS1,115200` to the kernel line and a login on that port: the overlay then carries Alpine's own `/etc/inittab` with one more `getty` line, and an `/etc/securetty` that also lists the port, so root can log in there as on `tty1`. Without it the overlay leaves both files as Alpine ships them. `scripts/rescue_nfs_test.py apply --serial-console ttyS1,115200` sets it (`off` removes it).

`boot.ipxe` takes the hub's address from kvm-web's menu (`boot-server`, `boot-host`) when chained from it, and passes `kvm_rescue_server=${boot-host}` to the kernel; `rescue-work` mounts from that address instead of `NFS_SERVER`, so a new hub lease (netboot `ADDR=auto`) needs no rebuild. The inventory and bench report helpers use the same kernel value for their verified HTTPS posts. For the chain itself, register the rescue while the boot listener is current: kvm-web stores hub-served `.ipxe` scripts as `http://hub/...` and expands that alias to the menu's current `boot-server`. A pre-alias literal is migrated at startup while it still matches the listener; if the lease already moved, re-import it once.

### Rendered kernel arguments and `kvm_rescue_server` precedence

`rescue.py build` renders the following `kernel` line (with `${base}` set to `http://${boot-server}/rescue/alpine`):

```text
# Without serial_console
kernel ${base}/vmlinuz-lts initrd=initramfs-lts ip=dhcp kvm_rescue_server=${boot-host} modules=loop,squashfs,sd-mod,usb-storage alpine_repo=${base}/repository modloop=${base}/modloop-lts apkovl=${base}/rescue.apkovl.tar.gz

# With serial_console set to e.g. ttyS1,115200
kernel ${base}/vmlinuz-lts initrd=initramfs-lts ip=dhcp kvm_rescue_server=${boot-host} console=tty0 console=ttyS1,115200 modules=loop,squashfs,sd-mod,usb-storage alpine_repo=${base}/repository modloop=${base}/modloop-lts apkovl=${base}/rescue.apkovl.tar.gz
```

| Argument | Source | Purpose |
| --- | --- | --- |
| `initrd=initramfs-lts` | Fixed | Matches `initrd --name initramfs-lts ${base}/initramfs-lts`. |
| `ip=dhcp` | Fixed | Brings up networking inside Alpine initramfs to fetch `modloop`, `apkovl`, and APKs. |
| `kvm_rescue_server=${boot-host}` | Menu `boot-host` or built-in `boot_server` | Runtime hub IPv4 (no port) read from `/proc/cmdline` by `rescue-work`, `rescue-inventory-report`, and `rescue-bench-report`. |
| `console=tty0 console=<dev>,<baud>` | Optional `serial_console` | Included only when `serial_console` matches `ttyS[0-3],(9600\|19200\|38400\|57600\|115200)`; invalid values fail the build without publishing output. Adds matching `/etc/inittab` and `/etc/securetty` entries. |
| `modules=loop,squashfs,sd-mod,usb-storage` | Fixed | Loads loop/squashfs and storage modules required for `modloop-lts`. |
| `alpine_repo=${base}/repository` | Menu `boot-server` or built-in `boot_server`[:`boot_port`] | Points APK at the hub's cached, signed local repository. |
| `modloop=${base}/modloop-lts` | Menu `boot-server` or built-in `boot_server`[:`boot_port`] | Loads verified kernel modules from the hub. |
| `apkovl=${base}/rescue.apkovl.tar.gz` | Menu `boot-server` or built-in `boot_server`[:`boot_port`] | Fetches the deterministic overlay over HTTP. |

`boot-server` (includes `:port` when `boot_port != "80"`) and `boot-host` (IPv4 only) fall back **independently** via `isset ${...} || set ...`:

| Case | `boot-server` (asset URLs) | `kvm_rescue_server` / runtime server |
| --- | --- | --- |
| Menu supplies `boot-server` and `boot-host` | Menu `boot-server` wins | Menu `boot-host` wins over built-in `NFS_SERVER` |
| Menu omits both (standalone boot) | Built-in `boot_server`[:`boot_port`] survives | Built-in `boot_server` survives |
| Menu supplies only one variable | Supplied variable uses menu value; other falls back | Supplied variable uses menu value; other falls back |
| `/proc/cmdline` omits `kvm_rescue_server` or has a malformed/non-canonical value (e.g. `01.2.3.4`, `192.168.66.9;bad`) | N/A | Ignored; helpers keep `/etc/kvm-rescue.conf`'s `NFS_SERVER` |

The overlay's `/etc/kvm-rescue.conf` always keeps the built-in `NFS_SERVER` from build time; menu overrides happen solely through `kvm_rescue_server` on the kernel command line.

| Output | Purpose |
| --- | --- |
| `boot.ipxe` | Kernel/initramfs recipe; all assets use `http://BOOT_SERVER/rescue/alpine/`. |
| `vmlinuz-lts`, `initramfs-lts`, `modloop-lts` | Verified upstream boot files. |
| `repository/x86_64/` | Original signed index and cached dependency packages. |
| `rescue.apkovl.tar.gz` | Configuration (`/etc/kvm-rescue.conf`: hub address, export, target ID and address) and helpers; no host credentials. |
| `nfs/kvm-rescue.exports` | One target's NFS export with `all_squash`, UID/GID 65534. |
| `nfs/kvm-rescue.conf` | NFSv4/TCP bound to the Pi boot address. |
| `nfs/prepare-storage.sh` | Creates a new export directory; refuses existing directories and symlink paths. |
| `Caddyfile.boot.example` | Generated only for standalone port 80 use; the integrated port 8001 listener serves the bundle without this file. |
| `meta.json` | Artifact checksums, configuration, source manifests and explicit pending validation/integration status. |

The overlay includes `/etc/.default_boot_services`. Alpine otherwise suppresses its default OpenRC service setup when an overlay is supplied. Boot modules therefore continue to be initialized normally. The upstream initramfs carries its modloop signature; the staged package set includes the verifier dependencies.

### Two harmless console messages

Every boot prints these two lines just before OpenRC starts:

```text
df: /tmp/rescue.apkovl.tar.gz: can't find mount point
stat: can't stat 'Filesystem'
```

They come from Alpine's own initramfs `init` (mkinitfs 3.14.1, in the pinned `initramfs-lts`), not from this overlay. After installing packages, `init` calls `remount_fstab_entry` for the new root's `/etc/fstab`. That function runs `df -P` on each boot repository and on the overlay file, to move their mounts to the places `fstab` names. An overlay fetched over HTTP lies in the initramfs's own `/tmp`, on the `rootfs` that busybox `df` does not list, so `df` fails and prints only its header; `init` then passes the header's first word to `stat`. No mount is moved, which is the correct result for files that came over the network. The messages appear with any `apkovl=http://…`. Shipping an `etc/fstab` in the overlay would skip that step, but would replace Alpine's default `fstab`, so the overlay leaves it alone.

Treat these two lines as a **reproduction target, not a boot failure**: expect them on HTTP-overlay boots before OpenRC starts (as recorded for both T8d boots in `plans/HARDWARE-TEST-PLAN.md`, which still reached the `kvm-rescue` login prompt). Only flag a boot failure if OpenRC stops or the login prompt never appears.

## Manual deployment on the Pi

These steps need a Pi/Linux server and isolated target network. They are not executed by the builder or tests. Review existing Caddy/NFS configuration before applying them; NFS daemon settings affect the server as a whole.

For the T9 test on the LAN, `sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py apply` on the hub does steps 3 and 4 for an SD-card export, rebuilds the served bundle to match, and enables the import timers; `undo` reverses it. [The T9 checklist](../../../plans/07-diskless-netboot/04-t9-live-test.md) gives the whole test in order.

1. Configure the Pi boot NIC with the chosen static address, keep forwarding to the management uplink off, and restrict TCP 80/2049 to the target network. Use the teammate's DHCP/TFTP setup or an existing isolated PXE service. Add a DHCP reservation matching `target_ip`: with the built-in netboot DHCP, set `NETBOOT_RESERVATIONS="<target MAC>=<target_ip>"` in `/etc/pikvm/netboot.conf` (space-separated pairs, each address inside the boot subnet) and restart `kvm-netboot`. Do not attach the DHCP service to a general LAN.
2. Copy the generated bundle to the Pi at `/var/lib/kvm/rescue/alpine` (the destination must not already contain an older deployment). For the integrated port 8001 setup, set `NETBOOT_RESCUE_ROOT=/var/lib/kvm/rescue/alpine` in `/etc/pikvm/netboot.conf` and restart `kvm-boot-http`; its file allowlist serves this bundle and no management API. For standalone port 80 use, install the generated `Caddyfile.boot.example` site after review, validate it with `caddy validate`, and reload Caddy. Preserve the authenticated management site and loopback backend.
3. Install the Pi's `nfs-kernel-server` package. From the deployed bundle run `sudo sh nfs/prepare-storage.sh`. For existing/NVMe-backed storage, provision the export manually instead: the helper deliberately refuses to change ownership or permissions of existing data. Use a dedicated empty directory, owned by UID/GID 65534, mode 0750.
4. Install the reviewed exports entry as `/etc/exports.d/kvm-rescue.exports` and the daemon configuration as `/etc/nfs.conf.d/kvm-rescue.conf`. Keep the full server path; this recipe does not assign `fsid=0`. Reload exports with `sudo exportfs -ra` and restart `nfs-kernel-server` so the bind/protocol changes take effect. Check `exportfs -v` and listening addresses. An existing custom NFSv4 pseudo-root may require a different client path and a separately reviewed recipe.
5. In the target's iPXE console, with its network configured, run:

   ```text
   dhcp
   chain http://192.168.66.1:8001/rescue/alpine/boot.ipxe
   ```

   Replace the address and port with the bundle's `meta.json` boot URL. In the integrated dashboard, register that URL as an **iPXE rescue script**, then select it for the next PXE boot. Use an appropriate iPXE BIOS/UEFI chainloader. Secure Boot support and target NIC/kernel compatibility still need validation on the chosen machine.

NFS uses `sec=sys` on the isolated boot network. Source-IP restriction and squashing are not cryptographic authentication. The generated service is intentionally separate from session-authenticated management APIs. No secret belongs in the publicly served overlay.

## Verify work storage and persistence

At the target's rescue console:

```sh
rescue-work mount
rescue-work status
rescue-work probe-write demo-001
reboot
# Boot the same recipe again, then:
rescue-work mount
rescue-work probe-check demo-001
```

The first command mounts the exact configured server/export at `/work` with nfs-utils' `mount.nfs4`, using NFSv4, `hard`, `sec=sys`, `nodev`, `nosuid`, and `noexec`. (Busybox `mount`, when its own mount call fails, retries through that helper with only the NFS options, which would drop the last three.) Mounting is manual so a missing NFS server does not prevent reaching the rescue console. Hard NFS I/O, including a probe flush, can wait for an unavailable server; restore connectivity rather than claiming a successful save. The helper checks the actual mount table, expected source, protocol and options before writing.

The marker is under `/work/TARGET_ID/.rescue-probe-TOKEN/marker`; it records the target, source and token. Existing probes are never overwritten. Choose a fresh token for each acceptance run. `probe-check` is also usable without reboot for troubleshooting, but only the full reboot sequence demonstrates persistence across reboot. Save selected diagnostics and reports under `/work/TARGET_ID/` after checking storage. `/etc`, `/root`, `/tmp` and other RAM-root changes do not persist.

## Tests and limits

```sh
python3 -m unittest discover -s tests -v
```

Tests use synthetic boot files, temporary directories, fake mount tables, and fake mount/sync commands. They cover checksums, malformed configuration, safe tar handling, interrupted publication, wrong/unmounted/read-only filesystems, unsafe paths, marker integrity and fresh-process readback. They never mount NFS or modify host network/services.

[The rescue workflow](../../../.github/workflows/rescue.yml) additionally builds the default NFS variant and the opt-in iSCSI variant as separate jobs. Each job stages real signed packages into its own package directory with its own manifest, installs the dependency set offline into a temporary root, verifies the real netboot archive, checks the variant metadata and runtime package selection, and uploads a distinctly named artifact. The iSCSI job uses the reserved `.invalid` fixture IQN `iqn.2026-12.invalid.kvm-rescue:ci-fixture`; the default package cache and runtime must not contain `open-iscsi`, while the opt-in offline root must contain `iscsistart`. That is build verification, not a demonstrated kernel boot or hardware persistence test.

Hardware acceptance remains: BIOS/UEFI PXE, Alpine login, NIC/module discovery, NFS mount/permissions, marker verification after reboot, boot time/RAM usage, server/link loss, and retained diagnostic output. Record evidence and target details before declaring this workflow complete.

## Boot timing worksheet

Copy this worksheet into a dated run record for each boot trace. It is a template only; offline builder tests do not populate live timestamps.

**Timing boundary rules:**

- **Incomplete transfer boundary:** A boot whose HTTP/TFTP transfer finishes without an observed `kvm-rescue` login prompt (on video or the configured `serial_console`) MUST be recorded as **incomplete**. A generated bundle (`meta.json` has `"hardware_validated": false`), a firmware loader fetch, or HTTP `200` responses alone never count as a completed boot.
- **Separate operator/menu wait:** Record menu decision wait separately from total boot time and transfer time.
- **Loader vs full copy:** Distinguish the tiny initial loader / `boot.ipxe` fetch from the full image transfers (`vmlinuz-lts`, `initramfs-lts`, `modloop-lts`, `rescue.apkovl.tar.gz`, and repository APKs). Record retries separately; mark missing byte counts `unknown`.
- **Clock discipline:** Record the **time source** and **units** on every row. When mixing sources (for example hub HTTP log timestamps and BMC SOL timestamps), record observed clock offset/sync status and avoid subtracting unsynchronized clocks without noting the skew.

| Run metadata | Value |
| --- | --- |
| Run ID / date (UTC) | `<run-id / YYYY-MM-DD>` |
| Target ID / boot mode | `<target-id / BIOS or UEFI, isolated or proxy>` |
| Bundle / `meta.json` ref | `<bundle-id / git-ref>` |
| `serial_console` | `<none or ttyS1,115200>` |
| Clock sync / offset note | `<single monotonic clock, or offset between sources>` |

| Boundary | Event definition | Time source | Units | Timestamp | Elapsed from `T0` | Bytes (if applicable) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `T0` Power | Power-on or reset command issued / rail energized | `<e.g. operator host CLOCK_MONOTONIC / BMC event>` | `s` (or `ms`) | `<raw>` | `0` | N/A | Anchor for total duration |
| `T1` Firmware | POST complete, NIC link up, PXE/HTTP boot started | `<e.g. video frame / SOL log>` | `s` (or `ms`) | `<raw>` | `<T1 - T0>` | N/A | Distinguish firmware init from transfer |
| `T2` Menu decision | iPXE DHCP and menu loaded; selection committed | `<e.g. hub HTTP log + SOL / video>` | `s` (or `ms`) | `<raw>` | `<T2 - T0>` | `<loader/menu bytes or unknown>` | Record manual/auto menu wait separately: `<wait s>` |
| `T3` First transfer | First byte requested/sent for rescue boot artifacts (`boot.ipxe` / `vmlinuz-lts`) | `<e.g. kvm-boot-http access log>` | `s` (or `ms`) | `<raw>` | `<T3 - T0>` | `<initial loader bytes or unknown>` | Separate tiny initial loader from kernel/modloop |
| `T4` Last transfer | Final byte sent for the last boot artifact (`modloop-lts`, `rescue.apkovl.tar.gz`, or last APK) | `<e.g. kvm-boot-http access log>` | `s` (or `ms`) | `<raw>` | `<T4 - T0>` | `<total payload bytes + retries or unknown>` | Transfer complete is NOT boot complete |
| `T5` Prompt | Observed `kvm-rescue login:` prompt on video or `serial_console` | `<e.g. SOL log / video frame>` | `s` (or `ms`) | `<raw>` | `<T5 - T0>` | N/A | Required to mark run `complete`; absent = `incomplete` |

**Derived summary:**

- Total (`T0` to `T5`): `<seconds or incomplete>`
- Excluding menu wait (`T0` to `T5` minus `<wait s>`): `<seconds or incomplete>`
- Transfer span (`T3` to `T4`): `<seconds or unknown>`
- Post-transfer startup (`T4` to `T5`): `<seconds or incomplete>`
- Overlay warning reproduced (`df: /tmp/rescue.apkovl.tar.gz: can't find mount point` / `stat: can't stat 'Filesystem'`): `<yes / no / unobserved>` — reproduction target, not a boot failure
- Outcome: `<complete (T5 observed) | incomplete (no prompt)>`

## Integration status

The authenticated boot catalog can register the bundle's `meta.json` boot URL and emits `chain` for it. The isolated `kvm-boot-http` listener serves the script, kernel, modloop, overlay, and package repository at port 8001 when the bundle is deployed to `NETBOOT_RESCUE_ROOT`. Registration is manual and reachability is marked unverified until an operator tests the target boot.

### Reading the rescue storage checks

Open **Boot → Rescue work storage**. The overview and `GET /api/netdisk/status`
identify the first missing prerequisite. Checks after a failure remain unknown.
The hub reads local files and, for a complete iSCSI bundle, runs the helper's
read-only `list --rescue` query. It never logs in, mounts, formats or writes a marker.

| Observation | What to verify next |
|---|---|
| Legacy NFS | A bundle without `meta.json` falls back to NFS. No initiator package evidence is inferred. Check the NFS export and kernel separately. |
| Invalid manifest | Inspect the backend selector and target configuration. A malformed manifest does not fall back to NFS. |
| Missing bundle or overlay | Install all boot assets, the repository index and the overlay from the same build. |
| Missing or unknown initiator package | Verify the build manifest lists an open-iscsi APK and that the file exists. This check does not verify package integrity or kernel support. |
| Storage configuration or backing unavailable | Check the configured tools, single client and dedicated volume. A configured mount guard must pass. Confirm the actual physical disk independently. |
| Service or portal unavailable | The daemon must respond and listen only on the boot portal. Check the current address after a lease change. |
| LUN or initiator mismatch | Confirm the bundle IQN exports the intended backing file as LUN 1 and allows only the designated client. |
| Exported without a matching session | Check the booted client's source address and rescue initiator identity. A generic boot session cannot satisfy this check. |
| Ready to validate | Confirm the target mount and the two-boot marker procedure below. Session evidence alone establishes neither. |

Only the approved operator can complete [R06](../../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r06).
Keep the writable volume single-writer throughout the trial.

## Upstream references

- [Pinned Alpine release and checksum files](https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/x86_64/)
- [Alpine initramfs implementation](https://git.alpinelinux.org/mkinitfs/plain/initramfs-init.in?h=3.14.1): `alpine_repo`, `apkovl`, default service setup and package installation.
- [Alpine modloop service](https://git.alpinelinux.org/aports/plain/main/openrc/modloop.initd?h=3.24-stable): module image and signature handling.
- [Debian NFS server configuration](https://manpages.debian.org/trixie/nfs-common/nfs.conf.5.en.html) and [export options](https://manpages.debian.org/unstable/nfs-kernel-server/exports.5.en.html).

## Optional iSCSI work disk

When the hub lacks NFSD, the Alpine RAM image can mount an existing whole-device ext4
filesystem exported by tgt as LUN 1. Keep the root in RAM and use a dedicated LUN for
one target only. An ordinary ext4 filesystem cannot be shared between live initiators.
Use an isolated boot network and restrict the portal to that target. There is no CHAP.
A newly created empty LUN needs separate provisioning. The helper never formats a disk.

1. Use the Docker staging command above with `-e RESCUE_ISCSI=1` before the image name.
   This includes open-iscsi and verifies iscsistart in the offline installation.
2. Set `"iscsi_iqn": "iqn.2026-12.lan.kvm-hub:rescue"` in the target JSON, substituting the
   exact exported IQN. Build the image normally. Omit the field to keep NFS.
3. Boot Alpine over HTTP. Run `rescue-work mount` then `rescue-work status`. The helper
   uses the boot server address, TCP 3260, portal group 1 and the exact IQN. It requires
   iscsi_tcp, ext4 and one matching LUN 1 in sysfs. It does not guess a local device name.
4. Write a unique marker with `rescue-work probe-write trial1`, run `sync`, and unmount
   /work before a scheduled reboot. Mount again and run `rescue-work probe-check trial1`.
   Retain both outputs and the target identity. A verified marker on the actual target
   is still required for hardware acceptance.

### Return completed iSCSI reports

With this bundle on the sole mounted rescue client, follow the
[private transfer procedure](../../docs/INVENTORY.md#manual-iscsi-report-transfer).
`rescue-work export` sends the three completed collector outputs and a manifest
to standard output. Redirect it to private RAM storage and transfer it before
reboot. The hub never needs a second mount.
