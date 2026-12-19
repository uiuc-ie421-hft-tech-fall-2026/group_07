# X10 live verification — 2026-12-18

Issue [#4](https://github.com/ShadoHax/ie421fa26/issues/4). The initial checks below
were made through the hub's deployed product code on release `bbb5278cef67`. They are
read-only evidence. A later approved live pass is recorded below them.

## Initial read-only pass

| Path | Observation | Degree |
|---|---|---|
| `kvm-mcp` `get_fan_status` → X10 | Mode `optimal` read; zone duties 44% and 50%; populated FAN2 and FAN6 readings. | Live readback only. Mode and duty writes untested. |
| `kvm-mcp` `virtual_media_status` → X10 | ATEN web-CGI reported a mounted CD image and an inserted device. | Live status read. No hub-driven mount/eject performed here. |
| `kvm-mcp` `console_screenshot` → X10 | Returned a 17,245-byte PNG from the BMC preview. | Live screenshot capture. Browser video, input, and Wake untested. |
| `kvm-bmc-video` `/bmc-video-servers` and `/bmc-video-ready?server=x10` | X10 listed with control access; readiness returned HTTP 200. | Live bridge readiness only, not an opened browser session. |
| `kvm-mcp` `get_boot_device` → X10 | No active boot override; next-boot-only legacy flags reported. | Live boot-setting read. No image boot or persistence test. |

The hub's BMC sidecar was active and reachable but targets the other server; it is not
evidence of X10 fan control. The standalone `kvm-fancontrol` unit was absent on this
release. X10 fan data above came from `kvm-mcp` and the X10 BMC directly.

## Planned next checks after the read-only pass

1. Set and read back a safe X10 fan mode; test zone duty only after checking the thermal
   policy and current temperatures. Restore the previous mode and duty.
2. Open the X10 browser console and verify moving video, benign input, and Wake behavior.
3. Use the hub UI to mount an approved image and boot the X10 into it; verify the visible
   result and the intended next-boot override.
4. Check reboot persistence against the issue's intended behavior.

Per `AGENTS.md`, fan experiments on the production hub and every X10 power, reboot, or
virtual-media state change need the required live-system approval. This record makes no
claim that those steps passed.

## Approved live acceptance pass, later 2026-12-18

The user approved a temporary fan-mode change, benign console input, and a one-time boot
of the known RAM-only `hello-x10.iso`. The hub was then running release `cd20610101f7`.
Before the changes, the X10 was on, its fan mode was `optimal`, zone duties were 44% and
50%, its hottest reported sensor was 54°C, and there was no cooling fault. The existing
VBAT non-recoverable warning was unchanged.

| Check | Live result | Limit |
|---|---|---|
| Fan mode set and readback | `set_fan_mode full` succeeded; a fresh `get_fan_status` read `full` and both zones at 100%. `set_fan_mode optimal` succeeded; fresh readback returned `optimal` and the original 44%/50% duties. | This checked the mode transition on the real X10. |
| Fan zone duty write | In `full` mode, `set_fan_duty` wrote 100% to zones 0 and 1; a fresh read returned 100% for both. `optimal` was then restored and the original 44%/50% duties read back. | 100% was chosen so this live test could not reduce cooling. Lower manual duty was not tested. |
| Console bridge | An authenticated client completed the X10 ATEN RFB handshake, received an RFB framebuffer update, and sent a pointer move plus Shift press/release. | This verifies the live bridge transport. A person's browser view and the host's reaction to input/Wake were not observed. |
| Media and image boot | Through the same authenticated `/hub/api/vmedia/x10` route used by the Servers page, the original ISO was ejected, `hello-x10.iso` mounted, a one-time legacy CD boot armed, and a reset accepted. The BMC preview then showed **“HELLO WORLD From X10 RAM disk.”** | The actual Servers-page button was not clicked; the live route it invokes passed. |
| Reset persistence and restoration | After reset, the test ISO remained inserted and the one-time boot flag read invalid (consumed). The test ISO was ejected and the original ISO remounted through the hub API. Final state: power on, `optimal` fan mode, 44%/50% zone duties, hottest sensor 54°C, no cooling fault. | A second reboot and a persistent boot override were not tested. |

The API result alone did not establish the boot result; the post-reset BMC screenshot did.
No settings or media were left changed except that the X10 is now running the RAM-only
test image instead of its pre-test running image. The original ISO is mounted again, and
no boot override is armed.

### Remaining issue #4 acceptance

- Human browser observation of moving console video and a visible response to benign
  input/Wake. The automated bridge client established the transport but not that effect.
- A physical click of the Servers-page “Boot this image now” button, if UI activation
  itself is in scope beyond the now-live API path.
- Clarify whether “reboot persistence” means the verified media attachment across this
  reset, the one-time flag clearing, or a second reboot with a persistent override.

## Browser observation and UI correction, later 2026-12-18

The signed-in Hub session showed the X10 RAM-disk screen in the standalone BMC console.
The on-screen `alive` counters advanced during observation, proving moving browser video.
The main Hub console still said it was connected without a picture, and the standalone
page said it was waiting for a frame even while the screen visibly changed. No visible
host reaction to the benign input was established. The Servers page showed X10's
virtual-media controls and the original ISO, but its boot button was not clicked.

Code review found that the ATEN decoder emits `videoframe` for painted subrect updates,
while the console page only marked the session active on a raw full-frame update. Commit
`51da94f` makes painted updates activate a fresh console. It keeps a buffered image and
the dashboard's shareable-frame mark gated on a complete frame after reconnect. The
focused frontend suite passed 106/106 tests. This code change is not yet deployed or
verified on the live Hub. The Hub remained on release `cd20610101f7`; all checked
services were active. No media, power, fan, or production configuration was changed in
this pass.

<a id="offline-reconciliation-2026-12-19"></a>

## Offline reconciliation, 2026-12-19

[PR #20](https://github.com/ShadoHax/ie421fa26/pull/20) was reconciled with the newer viewer under [integration #67](https://github.com/ShadoHax/ie421fa26/issues/67), with the #4 owner notified. A fresh painted subrect reports partial progress and activates the viewer without marking the canvas shareable. After a disconnect, the old buffered picture and the new viewer's input lock persist until a complete replacement frame. Blank initial sessions retain their no-update timeout diagnostic; repeated partial-only buffered reconnects retain their distinct timeout reason and release the slot. The three named CON01 frontend suites passed 111/111 tests. This is offline evidence; the embedded console, visible input/Wake and actual UI boot action remain R04 acceptance checks.
