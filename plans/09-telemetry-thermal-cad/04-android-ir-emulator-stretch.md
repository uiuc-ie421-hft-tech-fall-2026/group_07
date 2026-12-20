# Stretch — Android IR fallback

## Decision · 2026-12-19

**R3 is stopped as an emulator-based product path and remains shelved with S4.** An
Android emulator is not a plausible out-of-band product dependency: Android's own emulator
documentation lists USB as unsupported virtual hardware. Genymotion's USB passthrough is
VirtualBox-only and is not guaranteed to expose a passed-through device to its Android ROM;
Genymotion Desktop is also unavailable for arm64 single-board computers such as a Raspberry
Pi, requires an account and periodic Internet credential validation, and does not support
virtual-machine hosts.

A physical Android phone or tablet is a **conditional side-channel visualization fallback**,
not part of the core KVM/OOB stack. Reopen it only if the exact camera chosen for S4 cannot
be made to yield radiometric samples through the native Linux path documented in
`../../group_07_project-main/docs/THERMAL-CAMERA.md`. No camera has been bought and no
Android app or emulator has run against the camera here; this is a documented-capability
review, not hardware qualification.

## Exact camera/application boundary reviewed

The relevant camera family is the low-cost 256×192 Tiny1-C-style USB device represented by
the Topdon TC001 and InfiRay P2 Pro in `docs/THERMAL-CAMERA.md`. That document's native
Linux backend is unverified, but the fallback decision below only applies if that family
(or a replacement exact model) lacks usable native radiometric access.

| Path | Radiometric access | USB/host constraint | Permissions, account and export posture | Decision |
|---|---|---|---|---|
| Native Linux UVC/ffmpeg | Community notes report a double-height frame with a radiometric half; the local parser expects little-endian 1/64 K values. | Direct USB on the hub; no Android layer. | No app account or required upload path. | **Preferred, still hardware-unverified.** |
| Android Studio emulator + vendor app | No dependable route to camera data. | The official emulator limitations say USB virtual hardware is unsupported. Experimental passthrough reports do not make this a supported product dependency. | Emulator use still adds a workstation, Android image, vendor app permissions and another failure domain. | **Stop.** |
| Genymotion + vendor app | Genymotion documents VirtualBox USB passthrough, but warns that detection is not guaranteed because the Android ROM must support the USB device. | Genymotion Desktop is not available for arm64 single-board computers such as Raspberry Pi and does not support virtual-machine hosts. | A Genymotion account and Internet credential validation are mandatory. | **Stop for the OOB path; at most a disposable x86 lab demo.** |
| Physical Android + closed-source TC001 app | Vendor documentation describes temperature monitoring and Excel export of monitoring records. It does not establish access to the full per-pixel radiometric frame outside the app. | Requires Android/OTG support; TOPDON's FAQ says Android 8.0 minimum and says phones without OTG are incompatible. | Requires USB/camera/storage or album permissions and a privacy agreement. Google Play's data-safety entry says the app may collect location, personal information and two other categories and may share location and photos/videos. TOPDON says Android source code is not provided. | **Not acceptable as a product dependency; possible operator-side visualization only.** |
| Physical Android + open-source Tiny1-C app | Emberglass and thermaLab both document direct radiometric access for the TC001/P2 Pro family. Emberglass documents 32-bit per-pixel Celsius TIFF export, CSV monitoring samples, raw 256×192 frames over LAN, no vendor SDK and no Google-services requirement. | Requires a physical Android 8+ device with USB host/OTG. TC001 support is expressly marked untested or user-reported rather than proven by the app authors. | Local files are documented, but the LAN interface is plain HTTP with only a short PIN optional. The upstream projects are small and unreviewed here. | **Most plausible fallback evidence source, but only after source review and real-camera validation.** |

## Evidence that would be required to reopen R3

Do not treat a colored image, RGB screenshot, vendor color scale, or screen recording as
temperature evidence. Before any Android path feeds incident evidence, capture all of the
following for one exact camera model, exact app version and exact Android host:

1. **Native-path failure evidence** — redacted Linux USB IDs, advertised UVC formats, the
   command attempted, and why native radiometric capture is unavailable or invalid.
2. **Radiometric sample artifact** — a local export or fixture retaining width, height,
   unit scale, per-pixel or explicitly identified point/area temperatures, capture time and
   the correction/emissivity settings. Emberglass's documented TIFF/CSV/raw formats are the
   kind of artifact required; a JPEG/MP4 preview alone fails.
3. **Reference comparison** — at least two known-temperature surfaces or reference
   measurements, with distance and emissivity uncertainty recorded. Relative hotspot use is
   acceptable before absolute accuracy is calibrated.
4. **Permission/network posture** — the requested Android permissions, whether an account
   is required, whether capture and export work without external upload, and which local
   network listener (if any) is exposed. The plain-HTTP/PIN limitations of the open-source
   LAN interface must be accepted explicitly or the streaming/interface feature left unused.
5. **Reconnect and lifetime behavior** — unplug/reconnect, screen-off behavior, battery
   exemption, storage location, filename/artifact ownership, and whether calibration or
   shutter state survives interruption.
6. **Supply-chain review** — source or reproducible-build evidence for any open-source APK,
   or a written owner decision for a closed-source vendor APK. Small community projects are
   leads, not trusted dependencies.

## Offline verification distinction

The existing isolated parser check `test_uvc_frame_parsing_reads_the_bottom_half_in_sixty_fourths_of_a_kelvin`
converts hand-made bottom-half 1/64 K samples and rejects truncated or implausible frames.
That distinguishes the documented radiometric layout from a malformed stream in the product
parser, but it does not prove that a real TC001/P2 Pro emits that layout by default, that a
vendor command is unnecessary, or that Android export values match the camera's calibration.
Those remain hardware gates.

## Footer decision

Result: **blocked as an emulator path; superseded as the product path by native Linux
capture; physical Android side-channel deferred until the exact native-camera failure and
the evidence checklist above exist.** This closes the OPT03 research bound without opening
S4 or claiming camera support.

## Sources reviewed · 2026-12-19

- [Android Studio advanced emulator usage — USB listed under unsupported virtual hardware](https://developer.android.com/studio/run/advanced-emulator-usage)
- [Genymotion Desktop requirements — no arm64 single-board computers, account and Internet credential validation required, virtual-machine hosts unsupported](https://support.genymotion.com/hc/en-us/articles/360005432518-What-are-Genymotion-Desktop-requirements)
- [Genymotion USB passthrough — VirtualBox-only and detection not guaranteed](https://support.genymotion.com/hc/en-us/articles/115003211745-How-to-connect-a-USB-device-to-a-virtual-device-with-Genymotion-Desktop)
- [TOPDON portable thermal imager FAQ — OTG/Android requirements, permissions, closed Android source and Excel export](https://service.topdon.com/portal/zh/kb/articles/portable-thermal-imager)
- [TC001 Google Play listing — sensor claims and data-safety categories](https://play.google.com/store/apps/details?hl=en_US&id=com.topdon.tc001)
- [TOPDON TC001/TCView user manual](https://web-file.topdon.com/topdon-web/information_download/TC001_User%20Manual.pdf)
- [Emberglass documentation — Tiny1-C radiometric capture, TIFF/CSV/raw export, local-network interface and TC001 support status](https://github.com/MadeinTaly/emberglass)
- [thermaLab documentation — TC001 support status, local temperature logs and browser streaming](https://github.com/thezenox/thermaLab)
