# BMC virtual media

A BMC can present an ISO image to its server as a USB CD-ROM, so the server can boot an installer or a rescue system without the hub's own USB port or the network boot menu. The hub drives this through three MCP tools in `services/kvm-mcp` (the agent's and `/mcp`'s control path):

| Tool | Access | What it does |
| --- | --- | --- |
| `virtual_media_status` | read | whether the virtual CD holds an image, and which |
| `mount_virtual_media` | control, destructive | insert an image given as a URL; refused unless the URL lies under the server's `vmedia_sources` |
| `unmount_virtual_media` | control, destructive | eject the image |

Both changing tools are audited like `power` (`/var/log/kvm/bmc-mcp.jsonl`), and the hub agent asks a person before it runs them (its `CONFIRM` policy, `control` or `destructive`). Neither reboots the server or changes its boot order: boot the CD with the BIOS boot override menu, or try `set_boot_device` with `cdrom`.

People use it from the **Virtual media** card on the Servers page (`web/vmedia.js`, `/hub/api/vmedia/<server>`) or the BMC tab (`web/bmc_vmedia.js`, `/api/bmc/virtual-media`). The BMC tab's kvm-web route forwards to the same hub API with the user's session cookie. Any signed-in user reads the drive; operators and admins insert, eject or boot. The same `vmedia_sources` check applies and every insert, eject, boot override, power action and rollback is audited. The hub agent (which asks for approval), `/mcp`, and `server.py --call` also expose the tools.

## Booting a server from an image

The web UI's **Boot this image now** action is the deliberate operator workflow for rescue or reimaging. After a confirmation that says the machine will power on or hard-reset now, it POSTs `{"action": "boot", "image": ...}` to the same virtual-media endpoint, with optional boolean `efi` and `persistent` (both false by default). The hub then:

1. validates the image against the server's `vmedia_sources` and that the target allows `access = control`;
2. checks that the BMC driver offers virtual media, boot-device control and power control, and reads power before any write (a transitional or unknown state stops there);
3. mounts the image and requires the BMC to confirm it is inserted;
4. sets the CD boot override (one-time unless `persistent` is true, requesting UEFI only when `efi` is true);
5. reads power again immediately before acting: `on` when the host is off, `reset` when it is on. A transitional or unknown state stops the sequence rather than guessing.

Each control step is the existing audited MCP tool, in that order. The reply reports what the BMC accepted (`mount`, `boot_device`, `power`); it does not mean the ISO booted. Watch the server's screen or console for that. If a later step fails, the error names the step and includes the earlier completed results. When a control write fails or the power step is refused before any power command is sent, the hub rolls back what that sequence may have changed: it ejects the image if the virtual CD was empty before the sequence began, and once the boot-device step has been reached it also clears the CD boot override (a failed write can still have reached the BMC). If the power command itself fails, it clears the override but leaves the image inserted: a lost answer can mean the reset was accepted, and ejecting then could cut the boot disk away. Every rollback outcome is reported; an image that already was inserted is left as it was. Nothing in the flow writes to the server's disk; whether an ISO runs as a ramdisk or installs is a property of that ISO. `efi` is only a request to the BMC: the X10DRU-XLL tested here boots its virtual CD in legacy mode even when it is true.

Both browser surfaces show the selected server, exact image and one-time-or-persistent intent before the confirmation, and the confirmation is bound to those captured values. Editing the server, image or boot intent while the request is outstanding makes the browser discard the late outcome rather than attach it to the new selection; discarding the callback does not cancel a command that already reached the hub. The result is shown as separate evidence lines for phase, command acceptance, boot result, restoration and retry. **Command accepted** is never rendered as boot success. A lost browser reply means command, boot and restoration are all unknown. The UI never retries automatically: after any submitted boot, insert/eject/boot stay disabled until a fresh drive read succeeds, and after uncertain power even a manual eject waits for that fresh state because the image may belong to a boot already in progress.

## Which image a server may get: `vmedia_sources`

Mounting is off for a server until its section in `/etc/kvm/bmc-targets.ini` lists where images may come from, as space-separated URL prefixes. A prefix ending in `/` allows that folder and everything under it; any other prefix allows that one file.

```ini
[x9-lab]
vmedia_sources = smb://192.168.50.2/vmedia/
```

The image URL takes no user name or password: tool arguments go to the audit log, and a URL that has them is refused (the audit entry shows `(removed)` in their place). The share must let the BMC in as a guest.

## Supermicro X9 (ATEN firmware): SMB1 only

### What the X9 does

| Finding | How sure | Source |
| --- | --- | --- |
| The web page Virtual Media > CD-ROM Image stores a share host and image path (`/cgi/virtual_media_share_img.cgi`, fields `host`, `path`, `user`, `pwd`), and its Mount and Unmount buttons call `/cgi/uisopin.cgi` and `/cgi/uisopout.cgi`. `/cgi/vmstatus.cgi` reports the drives as XML: `<CODE NO="1"/>` for success and `STATUS="255"` for no disk. Firmware 3.17 numbers the floppy/USB image and CD-ROM `1` and `2`; the live X9 firmware 3.19 reports `0` and `1`. `/cgi/ipmi.cgi` with `VIRTUAL_MEDIA_SHARE_IMAGE.XML=(0,0)` returns the stored `HOST`, `PATH`, `USER` and `PWD`. | The `0`/`1` reply is confirmed on the live X9; the `1`/`2` reply is from the X9 firmware 3.17 source. | The live `vmstatus.cgi` response, plus the page (`vm_cdrom.www`) and CGI binaries in Supermicro's GPL source release for X9 firmware 3.17 (`SDK_SMT_X9_317`, kernel `2.6.17.WB_WPCM450`). |
| The BMC mounts the share itself: `mount -t cifs '//HOST PATH' /tmp/vm -o username=USER,password=PWD,nolock`, with `username=administrator` when no user is set, and opens the image under `/tmp/vm`. | Confirmed for 3.17 | Strings in that release's `uiso` daemon (`USB_VD/OS/Linux/uiso.o`) |
| Its CIFS client is the Linux 2.6.17 kernel's: SMB1 (NT1) only, NTLMv1 authentication. There is no HTTP, HTTPS or NFS client for images, so a URL cannot be used. | Confirmed for 3.17 (kernel config `CONFIG_CIFS=y`, the mount command above); SMB1 and NTLMv1 also reported by Supermicro and VMware | Kernel config in the same release; Supermicro FAQ 32576 (Windows hosts need SMB1 turned on for X9 virtual media); VMware Edge Compute Stack docs (CIFS 1.0 and NTLMv1) |
| The stored share password is kept in plain text in the BMC's flash (`/nv/vm_image.conf`). | Confirmed for 3.17 | Strings in `virtual_media_share_img.cgi` and `uiso.o` |
| The image path must be `\SHARE\[FOLDER\]FILE.iso`, names of letters, digits, spaces and `_ $ . -`. | Confirmed for 3.17 | `CheckPath()` in that release's `js/utils.js` |
| The CGIs need a BMC user with enough privilege (they answer "the action is not allowed due to infficient priv"). An administrator works. | Confirmed message; the minimum level is inferred | CGI strings |
| A share host must be an IP address. | Inferred (some firmware fails with names) | ServeTheHome, for later HTML5 firmware |
| Images over 4.7 GB fail. Images over 2 GiB may fail too, if the BMC reads with 32-bit file offsets. | Inferred | Thomas-Krenn wiki ("IPMI Virtual Media einbinden"); the 2 GiB point is a guess from the 2006-era kernel and is untested |
| Virtual Media Attach Mode (Configuration > Remote Session) must not be Detach, or the host sees no drive. | Reported | Thomas-Krenn wiki |
| The Java iKVM's Virtual Storage streams an ISO from the PC running the console over the iKVM connection. The X9 has no HTML5 console. The hub does not implement that protocol. | Reported | Supermicro and hosting-provider guides |
| The host sees a USB CD-ROM named like "ATEN Virtual CDROM". | Inferred from other Supermicro boards | |

The community scripts that drive the same CGIs (login, `virtual_media_share_img.cgi`, `uisopin.cgi`) date from 2015 to 2017 and name X8 and X9 boards. On the live X9, the status, share-image, insert, and eject CGIs completed a cycle with a small diagnostic ISO on 2026-12-15. The BMC reported `VMCOMCODE=001` and CD status `255 → 4 → 255`; the target OS has not yet verified the USB CD-ROM contents.

### How the hub does it

`SupermicroX9Driver` (`services/kvm-mcp/supermicro.py`) logs in to the web interface (HTTPS with `web = auto`, as the screenshot does), then:

1. reads `vmstatus.cgi` and the stored share; if the CD already holds the same image it says so, and if it holds another it refuses (`busy`);
2. stores the share host and path with an empty user and password, as the BMC's own page sends the form;
3. calls `uisopin.cgi` and polls `vmstatus.cgi` for up to 30 seconds until the CD reports a disk;
4. logs out.

`unmount_virtual_media` calls `uisopout.cgi` and waits until the CD reports no disk. The stored share stays on the BMC; it holds no password.

### The share on the hub: `scripts/bmc_vmedia_share.sh`

Modern Samba refuses SMB1 and NTLMv1 by default, and turning them on for a whole server is a bad idea. The script runs a separate smbd just for the BMC:

- its own config `/etc/kvm/vmedia-smb.conf`, unit `kvm-vmedia-smb.service`, state in `/var/lib/kvm-vmedia-smb` and `/run/kvm-vmedia-smb`, log `/var/log/kvm/vmedia-smb.log`;
- `server min protocol = NT1` and `ntlm auth = ntlmv1-permitted` for this smbd only;
- it listens only on the hub's address toward the BMC (taken from the route to the BMC, which must not go through a gateway), port 445, and only the BMC's address may connect (`hosts allow`, `hosts deny = ALL`);
- one read-only guest share, `[vmedia]` = `/var/lib/kvm/images` by default (where the netboot images already are), no symlinks out of it, no users, no printers, no NetBIOS. The BMC logs in as `administrator` with an empty password; no such user exists, so it becomes the guest (`map to guest = Bad User`, `guest account = nobody`), which needs read access to the images (the folder is 0755 and files are normally 0644).

```sh
sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh setup --bmc 192.168.50.11 --iface end0.10 [--dir DIR] [--name NAME]
sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh status
sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh undo
```

`setup` can run again (another BMC address, folder or hub address); it restarts the share only when something changed. It checks the generated config with `testparm` before using it. If Samba is not installed it installs it with apt, keeps the distro's own `smbd` and `nmbd` from starting (a `policy-rc.d` during the install, then masked), and `undo` removes the package again (its dependencies stay). If Samba was already installed and its `smbd` runs or is enabled, `setup` refuses, since both would want port 445. `undo` stops and removes the unit, config and state, and leaves the log. `uninstall.sh` does not know this unit: run `undo` first.

Checked in WSL with Samba 4.15 (Ubuntu 22.04's packages, unpacked without installing): the generated config passes `testparm`; an `smbclient` limited to SMB1 with NTLMv1 and no SPNEGO, logging in as `administrator` with an empty password, read a file back byte for byte; writing was refused; and with the client's address outside `hosts allow` the connection was refused. The kernel CIFS client of 2006 has not been tried against it. Samba still ships SMB1 server support in its current releases, but has deprecated it.

Security: SMB1 and NTLMv1 are weak, which is why the share is read-only, has no accounts, answers only on the BMC network and only the BMC. Anything on that VLAN that can take the BMC's address could read the images, which are public installers anyway. Supermicro's advisory on X9-and-later virtual media concerns the BMC's own virtual media service; keep the BMC on its isolated network either way.

## Redfish BMCs (X10 and later, iDRAC, iLO, OpenBMC, …)

When a BMC serves Redfish (alone, or beside IPMI, as detection finds it), the same tools use the standard `VirtualMedia` resources: under the first manager that lists any, else under the first system. The CD device is the one whose `MediaTypes` has `CD` or `DVD`. `mount_virtual_media` posts `#VirtualMedia.InsertMedia` with `Image`, `Inserted`, `WriteProtected` and `TransferProtocolType` (from the URL: `smb://` → CIFS, `http(s)://` → HTTP(S), `nfs://` → NFS), retries with `Image` alone when the BMC rejects the optional fields, and falls back to a PATCH of `Image` on services without the action. Eject is `#VirtualMedia.EjectMedia`, or a PATCH clearing `Image`.

This is checked only against a fake Redfish service. Vendors differ in which URL forms they take (some want `//host/share/file.iso` for CIFS), and some license virtual media (Supermicro X11 and later HTML5 firmware, for one). A BMC with IPMI and no Redfish other than a Supermicro (X9, or an X10 through its web CGI) has no virtual media in the hub.

### Supermicro X10: the ATEN web CGI `/cgi/op.cgi` (firmware 3.27)

On the live X10DRU-XLL with BMC firmware 3.27 (ASPEED AST2400, 2026-12-16), Redfish 1.0.0 works after following the BMC's trailing-slash redirects, but `/redfish/v1/Managers/1/VM1/CfgCD`, `VM1/` and the standard `VirtualMedia/` all return 404: this firmware has no Redfish virtual media. Its web interface does, through `/cgi/op.cgi`, and that is what the hub uses on it (`services/kvm-mcp/aten_web.py`, method `aten-web-cgi`). See `plans/X10-RESCUE-LIVE-CHECK-2026-12-16.md`.

`SupermicroDriver` tries Redfish first (the standard `VirtualMedia`, then the OEM `VM1/CfgCD` below). Only when the BMC has neither (HTTP 404, 405 or 501), or detection found no Redfish service, does it use the web CGI, logged in with the target's BMC user as for the screenshot. It remembers that, so later calls do not ask Redfish again. Any other Redfish error (a refused login, a timeout) is reported as it is, without trying the web CGI. With `web = off` on the target there is no fallback and the tools report `unsupported`. Each result names the `method` and, on the web CGI, a `fallback_reason`.

This sequence mounted and booted an ISO on the live X10. Each step is a form POST to `/cgi/op.cgi`:

| Step | Form | Reply |
| --- | --- | --- |
| 1 | `op=umount_iso` | then a 3 s pause |
| 2 | `op=config_iso`, `host` (the share's IPv4 address), `path` (`\SHARE\[FOLDER\]FILE.iso`), `user`, `pwd` | then a 2 s pause |
| 3 | `op=mount_iso` | `VMCOMCODE=001` when the BMC takes it |
| 4 | `op=vm_status` | device `0` (the CD-ROM image): status `255` empty, `4` mounted |

`mount_virtual_media` reads `vm_status` first: if the CD holds this image it says so, and if it holds another (or one the BMC does not name) it refuses (`busy`). Otherwise it runs the four steps, then polls `vm_status` for up to 30 seconds. A `mount_iso` reply other than `VMCOMCODE=001` fails at once (`failed`, with the code in the message and the reply in `detail`). `user` and `pwd` are the target's `vmedia_user` and `vmedia_password`, empty for a guest share; the password is never returned and is replaced by `(removed)` if the BMC echoes it. `unmount_virtual_media` posts `op=umount_iso` and waits for status `255`. `virtual_media_status` reads `vm_status`, and the stored share from `ipmi.cgi` `VIRTUAL_MEDIA_SHARE_IMAGE.XML` as on the X9. The pauses are `aten_web.OP_WAITS`.

Not yet seen on the hardware: the exact markup of the `vm_status` reply (the code reads the X9's `<DEVICE ID="0" STATUS="255"/>` form, and reports the reply in the error detail if device 0 is missing), and whether this firmware returns the stored share from `ipmi.cgi`. Without the stored share, a second mount of the same image is refused as `busy` instead of reported as already inserted.

The X10 boots the virtual CD in legacy (BIOS) mode, even after `set_boot_device` `cdrom` with `efi: true`, so its images need a BIOS El Torito entry. The console screenshot on this X10 also goes through the web CGI (the same preview code as the X9's, 512×384 PNG), and fails while an iKVM viewer holds the console.

#### Live check on the X10

1. Deploy the release with this change and restart the hub (`sudo systemctl restart kvm-hub`), so it detects the BMCs again.
2. In `/etc/kvm/bmc-targets.ini`, set `driver = auto` in `[x10]` (or `driver = supermicro`). Keep `vmedia_sources = smb://192.168.50.2/vmedia/` and `access = control`.
3. On the Servers page the x10 card should say `BMC supermicro`, and the x9-lab card still `BMC supermicro-x9`. `sudo python3 server.py --detect x10` (in `/opt/pikvm/services/kvm-mcp`) shows the evidence.
4. Mount an image through the hub's tool, then read the status:

   ```sh
   cd /opt/pikvm/services/kvm-mcp
   sudo python3 server.py --call mount_virtual_media '{"server": "x10", "image": "smb://192.168.50.2/vmedia/hello-x10.iso"}'
   sudo python3 server.py --call virtual_media_status '{"server": "x10"}'
   ```

   Expect `"method": "aten-web-cgi"`, `"inserted": true` and `"bmc_reply": "VMCOMCODE=001"`. If status fails with "does not list the CD-ROM image", save its `detail`: that is the real `vm_status` reply.
5. Optional, with the owner's agreement because it reboots the X10: unmount the validation image (unless status names the same stored share, in which case the boot action can reuse it), use **Boot this image now** on the Servers page, then watch `console_screenshot` or the browser console. The manual sequence (`set_boot_device` `cdrom`, then power `reset`, or F11 at POST) remains useful for isolating a failure.
6. `sudo python3 server.py --call unmount_virtual_media '{"server": "x10"}'` gives `"inserted": false` after the booted live system no longer needs the image.

### Supermicro X10: the OEM `VM1/CfgCD` interface (Redfish 1.0)

Built and tested on a fake X10 Redfish service only. The live X10DRU-XLL (firmware 3.27) does not have it (see above); other X10 firmware may.

What Supermicro confirms (read 2026-12-15):

- [FAQ 33539](https://www.supermicro.com/en/support/faqs/faq.php?faq=33539): the `/redfish/v1/Managers/1/VM1` URIs are for BMC firmware with Redfish 1.0, and the `/redfish/v1/Managers/1/VirtualMedia` URIs are for Redfish 1.8. X10 boards do not support the `VirtualMedia` URIs and must use `VM1`. The FAQ lists `VM1`, `VM1/CfgCD`, `VM1/CfgCD/Actions/IsoConfig.Mount`, `VM1/CfgCD/Actions/IsoConfig.UnMount`, and `VM1/CD[mounted_dev_num]`, `VM1/Floppy[…]`, `VM1/USB[…]`.
- [FAQ 32432](https://www.supermicro.com/en/support/faqs/faq.php?faq=32432): `VM1/CfgCD` configures the ISO image settings: host, path, username and password. `IsoConfig.Mount` mounts the image and `IsoConfig.UnMount` unmounts it.

Neither FAQ gives HTTP methods, JSON bodies, field names or a way to read status. The code **assumes** the following; each point must be checked on the X10DRU:

| Assumption | In the code |
| --- | --- |
| The settings are a `PATCH` of `VM1/CfgCD` with `Host`, `Path`, `Username` and `Password`. If the resource shows other spellings (`User`, `UserName`, …), the code uses those. A `428` is retried once with `If-Match`, as on the standard path. | `redfish._smc_names`, `smc_insert_media` |
| `Host` is the share's IPv4 address. `Path` is `\SHARE\[FOLDER\]FILE.iso`, as in the X9's (and X10 web page's) CD-ROM image form, not `//host/share/…` or a URL. Images come only from SMB on port 445 and follow the X9's path character rules. | `vmedia.x10_share` |
| The actions are `POST`ed with `{}`. They go to the targets named in the `Actions` object of `CfgCD`, or else to the FAQ paths. | `redfish._smc_action` |
| A mounted CD shows up as a `VM1/CD<n>` member. No CD member is a positive empty state; a sparse member's presence is positive inserted evidence; a boolean `Inserted` is authoritative when present. An empty `Image`/`ImageName` without that boolean, or `Inserted: false` together with an image, is contradictory evidence and is reported as unknown rather than empty. The status reply lists each member's field names (`bmc_fields`) so the real schema can be read off. | `redfish._smc_device` |

How the driver picks the interface (`SupermicroDriver`, `redfish.smc_interface`):

- It tries the OEM interface first when detection found an X10 board, when the Redfish system or chassis `Model` names one, or when the service root reports `RedfishVersion` 1.0.x. Otherwise it tries the standard `VirtualMedia` first.
- It moves to the other interface only when the first is missing (HTTP 404) or the standard collection is empty.
- It picks before writing anything, so a mount never goes to both.
- With neither interface, it uses the web CGI (above).

The steps:

1. Read `CfgCD` and the `VM1` members. If the CD holds another image, refuse (`busy`). If it holds this one, say so.
2. `PATCH` the settings.
3. `POST IsoConfig.Mount`.
4. Poll for up to 30 seconds until a `CD<n>` member appears. If none does, fail with a hint to check the share.

Unmount posts `IsoConfig.UnMount` and waits until the member is gone. The result's `method` is `redfish-smc-oem`. The error kinds are the same as on the standard path:

- `invalid`: a URL the X10 cannot use, or HTTP 400;
- `busy`;
- `precondition`;
- `conflict`: HTTP 412;
- `unsupported`: HTTP 404, 405 or 501;
- `auth`;
- `failed`.

Share login: the image URL still takes no user name or password. If the share needs a login, set `vmedia_user` and `vmedia_password` in the target's section of `bmc-targets.ini`. Without them the BMC logs in as a guest, with an empty user name and password; that is what `scripts/bmc_vmedia_share.sh` serves. The password goes to the BMC only. Results report only `user_set`, and if an error message echoes the password, it is replaced by `(removed)`. It is not known whether the X10's CIFS client still needs SMB1 like the X9's. The hub's share script allows SMB1 and newer.

## Generation detection and fallback matrix

The offline fixtures cover these reporting paths. In every status result, `method` names the path that produced it and each device's `id` is the BMC's own slot identifier (not a normalized role name); Redfish entries also carry `resource`, the exact collection member path used for later reads. Insert, eject and boot writes are refused while insertion evidence is uncertain. A CGI or Redfish action acknowledgement is only a command acknowledgement: even a later positive media insertion does not prove that the host booted the image.

| Generation / interface | Method and choice rule | Native slot identity and state evidence | Degraded evidence and fallback |
| --- | --- | --- | --- |
| X9 ATEN web CGI | `aten-smb`; the X9 driver uses the web CGI directly. | `vmstatus.cgi` must contain either firmware 3.17's floppy/CD pair `1`/`2` or the live 3.19 pair `0`/`1`. The CD entry keeps that native number as `id` and `device`. Status `255` is empty; any other numeric status is not empty. | Missing devices, a failure code or non-XML is a read error, not an empty drive. A status call performs no share, insert or eject CGI. |
| Standard Redfish VirtualMedia | `redfish`; wins on non-X10 services when its collection has members. | The exact collection member link is preserved in `resource` even when a same-BMC trailing-slash redirect makes the final body spell `@odata.id` differently. A boolean `Inserted` is authoritative. | A missing or non-boolean `Inserted` is `inserted: null` with `state: "uncertain"`; `Inserted: false` plus a current `Image` is `"contradictory"`; a linked member that cannot be read is `"unavailable"`. None is treated as an empty drive, and writes stop before mutation. Redirects are followed only for same-origin GETs on the same BMC, never another host. A PATCH first uses the collection spelling; only when the BMC redirects that write may it fall back to the same-origin canonical spelling learned by a prior GET. |
| Dell-like non-Supermicro Redfish | `redfish` through the Dell/IPMI driver when Redfish is present; the manager's standard collection is read before falling back to a system-owned collection. | The offline fixture keeps the collection-supplied `CD` identity and boolean `Inserted`; fallback inventory and SEL results carry `source: "redfish"`. | Removing the media collection or returning a malformed member degrades only virtual media: power, inventory and SEL remain readable. No ATEN web session or browser-console dialect is attempted for the incompatible driver. No physical Dell/iDRAC acceptance has run, so vendor support remains fixture-backed until a real iDRAC confirms the schema and media licensing behavior. |
| X10 OEM `VM1/CfgCD` | `redfish-smc-oem`; tried first for an X10 board or Redfish 1.0.x firmware. | The exact `VM1/CD<n>` collection link is preserved. Because `CD<n>` members are expected to exist only while mounted, no CD member is positive empty and a sparse member is positive inserted evidence. A boolean `Inserted`, when supplied, is authoritative. | A sparse member that omits identifier fields still keeps the collection-derived `CD<n>` identity. An explicitly empty image field without `Inserted`, `Inserted: false` with an image, a missing `VM1` inventory, or a redirected member read with no final resource is unknown (`uncertain`, `contradictory` or `unavailable`), never guessed empty. Inconsistency in a present OEM interface does not silently fall back to another write path. |
| X10 ATEN web CGI | `aten-web-cgi` with `fallback_reason`; used only when neither Redfish virtual-media interface is present (or no Redfish service was found), and blocked entirely by `web = off`. A present interface with an unreadable member reports uncertainty instead of falling through to this second write path. | `op.cgi` `vm_status` device `0` is the CD and keeps `id: "0"`; other numeric devices keep their numbers. Status `255` is empty and the observed mounted state was `4`. | `mount_iso`/`umount_iso` `VMCOMCODE` is only an acknowledgement. The result is inserted or empty only after a later `vm_status` read confirms it. Status uses `vm_status` plus the stored-share read only, with no mount, unmount or configure operation. |

The machine-readable status contract is `inserted: null` plus `state`/`state_reason` for these cases. The Servers page and BMC tab show that state rather than calling the drive empty, and strict orchestrated boot treats it as unavailable evidence rather than a safe rollback target.

## Live test on the X9 (not run yet)

Needs: the release with this change on the hub, a person with sudo on the hub, SSH or console access to the X9's Debian, and the X9 owner's agreement before step 9 (it reboots the X9). The BMC is 192.168.50.11 on `end0.10`; `[x9-lab]` in `/etc/kvm/bmc-targets.ini` uses an administrator BMC user. Start with an ISO under 2 GiB (see the table above); the Ubuntu ISO in `/var/lib/kvm/images` is 2.9 GB.

1. On the hub, put a small ISO into the share folder, named with letters, digits and `_ . -` only, and note its checksum. For example an Alpine "virt" ISO from the Alpine downloads page, checked against its published SHA-256:

   ```sh
   ls -l /var/lib/kvm/images/
   sha256sum /var/lib/kvm/images/<small>.iso
   ```

2. Start the share and read what it prints (the hub's address on `end0.10`, and the `vmedia_sources` line):

   ```sh
   sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh setup --bmc 192.168.50.11 --iface end0.10
   sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh status     # active, listening on <hub addr>:445
   ```

3. Allow that share for the X9: `sudoedit /etc/kvm/bmc-targets.ini`, add `vmedia_sources = smb://<hub addr>/vmedia/` to `[x9-lab]`, then `sudo systemctl restart kvm-hub` (it reads the file at start; `server.py --call` reads it each time).

4. Read the state, and note the X9's drives before:

   ```sh
   cd /opt/pikvm/services/kvm-mcp
   sudo python3 server.py --call virtual_media_status '{"server": "x9-lab"}'     # cd: inserted false
   ```

   On the X9: `lsblk -o NAME,MODEL,SIZE,TRAN,RM` and `lsusb`.

5. Mount (in a second hub terminal first: `sudo tcpdump -ni end0.10 host 192.168.50.11 and port 445`):

   ```sh
   sudo python3 server.py --call mount_virtual_media '{"server": "x9-lab", "image": "smb://<hub addr>/vmedia/<small>.iso"}'
   ```

   Expected: `"inserted": true` and a `VMCOMCODE=…` reply within 30 s; tcpdump shows the BMC connecting to port 445; `sudo smbstatus --configfile=/etc/kvm/vmedia-smb.conf` lists 192.168.50.11 on `vmedia`. Record the `VMCOMCODE` value and `status_code` from `virtual_media_status`.

6. On the X9: `sudo dmesg | tail -20` shows a new USB CD-ROM (likely "ATEN Virtual CDROM"); `lsblk -o NAME,MODEL,SIZE,TRAN,RM` shows an `srN` with the ISO's size; then

   ```sh
   sudo blkid /dev/srN
   time sudo dd if=/dev/srN bs=1M status=progress | sha256sum   # same as step 1; note the MB/s
   sudo mount -o ro /dev/srN /mnt && ls /mnt && sudo umount /mnt
   ```

7. In the BMC's web interface, Virtual Media > CD-ROM Image shows the hub's address and `\vmedia\<small>.iso`, and its CD device with a disk. The live X9 calls the CD Device 1, while firmware 3.17 calls it Device 2. (Close that page afterwards: the X9 allows few web sessions.)

8. `sudo python3 server.py --call recent_actions '{"last": 5}'` shows the `mount_virtual_media` entry with the image and `"inserted": true`.

9. Optional, reboots the X9 (owner's agreement first): use **Boot this image now** on the Servers page with the same image URL, confirm the immediate power action, and watch SOL or the BMC console; the ISO's boot menu should appear without pressing F11. `recent_actions` should show `mount_virtual_media`, `set_boot_device` and `power` in that order. The manual sequence (`set_boot_device` `cdrom`, then power `reset`, or F11 at POST) remains useful for isolating a failure; also record whether the X9 honours `efi=true` (it ignores `pxe`). Boot the X9 back into Debian afterwards.

10. Unmount, and check the X9 lost the disk:

    ```sh
    sudo python3 server.py --call unmount_virtual_media '{"server": "x9-lab"}'   # "inserted": false
    ```

    On the X9, `lsblk` shows `srN` gone or with size 0.

11. Optional, the larger image: repeat 5, 6 and 10 with `ubuntu-live.iso` (2.9 GB). If it fails past the 2 GiB mark, record that as the X9's limit.

12. Optional, the agent path: in the Hub page's agent chat, ask it to mount the ISO on x9-lab. It should explain, wait for approval, then mount; decline once to see that nothing happens.

**Undo:**

```sh
sudo python3 server.py --call unmount_virtual_media '{"server": "x9-lab"}'   # if still inserted
sudoedit /etc/kvm/bmc-targets.ini                                            # remove the vmedia_sources line
sudo systemctl restart kvm-hub
sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh undo
ss -tln | grep ':445 ' || echo "port 445 closed"
```

The BMC keeps the stored share host and path (no password); clear the fields on its CD-ROM Image page if wanted.

**If the mount fails:**

- No connection in tcpdump: the BMC never tried. Check the CD-ROM Image page shows the stored host and path, the Attach Mode, and that the BMC user is an administrator. Try the BMC page's own Mount button with the same values to tell a hub bug from a BMC one.
- Connection to 139 only: the BMC's client fell back to NetBIOS; add 139 to `smb ports` (an open decision).
- Connection refused or reset: `sudo bash …/bmc_vmedia_share.sh status`, `sudo tail -50 /var/log/kvm/vmedia-smb.log`, and `sudo iptables -S INPUT` for a filter on `end0.10`. More detail: `sudo smbcontrol --configfile=/etc/kvm/vmedia-smb.conf smbd debug 3`, retry, then `debug 1`.
- Logon failures in the log: the guest mapping or NTLMv1 is not accepted by this Samba version.
- Connects and reads, but the CD stays empty: the file name, the size limit, or the image itself.
