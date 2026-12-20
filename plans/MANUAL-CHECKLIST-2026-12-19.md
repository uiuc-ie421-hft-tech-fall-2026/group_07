# Before leaving the apartment · What to physically install

**19 December 2026 UTC** · [GPIO wiring and parts](#gpio) · [Pico and USB](#w07) · [Video cable chain](#video) · [Final walk-away test](#w10) · [Remote and owner tasks R01–R14](REMOTE-ACCEPTANCE-2026-12-19.md) · [CAD and PCB backlog](HARDWARE-CHECKLIST-2026-12-19.md)

**If you have no optocouplers and a few unidentified transistors, leave the GPIO pins disconnected.** Use the working management controllers (BMCs) for the trip. Photograph the headers and arrange the cable route now. You can still finish the network, local boot, cooling, USB and recovery checks below. To gain a physical power-button fallback, you need a separate isolated switch and an attended test. No software installed after departure can fit the missing wires.

**Leave one known-good system that you can reach, see, control and recover from the travel laptop.** Start with the X9's existing wired host path. Its BMC is read-only in the last reviewed policy. The X10 had product-driven image boot evidence but no established normal OS network or disk boot. Check what is actually installed. You have not chosen a GPIO target. I would start with the X9SPU-F **only** if you may service and control it, the front-panel harness matches and it can be taken out of use. Otherwise leave both on their existing BMC arrangements.

### What I could check from here

On December 19 at 07:22–07:25 UTC the Orange Pi 4 Pro pointed to `807646bb02c2`. The earlier [review](PROJECT-PROGRESS-2026-12-19.md) covered a different release. The current GPIO file still disables power and assigns no reset, LED or CMOS line. The USB controller was `not attached` with two HID functions and mass storage configured. No external data disk, local video device or capture configuration file was visible. UART7 had no device node. The BMC sidecar was running but disabled at startup. A temporary temperature guard was active. These observations cannot tell us which part is in a drawer, which physical socket a cable reaches, or what will survive loss of power.

### Fit the work to 12 hours

**Likely** means the inspection or preparation should fit with what is already there. **Conditional** requires the parts and permission in hand. **Later** means keep the task queued and write down the missing item. Each row is a stop time. Keep the last two hours for proving and leaving a safe resting state.

| Elapsed | Priority and job | Likely to finish | Conditional or later |
|---|---|---|---|
| 00:00–00:45 | [W01](#w01) P0 | Photograph, inventory, label power and signal paths | Replacements if unsafe |
| 00:45–02:00 | [W02](#w02) P0 | Try the travel laptop on cellular, identify an independent way back | New UPS, remote outlet or helper |
| 02:00–03:00 | [W03](#w03) P0 | Check fans, mounts, startup hazards and recovery media | Cooling rebuild, attended restart |
| 03:00–04:30 | [W04](#w04) P0 | Match BMC ports to boxes, check local console and battery warnings | Battery service, firmware retention and external console trial |
| 04:30–06:00 | [W05](#w05) P0 | Trace the host Ethernet and normal boot disk on each server | Fit missing NIC or disk, prove one OS login |
| 06:00–07:00 | [W06](#w06) P1 | Lay out isolated boot cabling and identify a spare disk | Attach a dedicated SSD or adapter |
| 07:00–08:00 | [W07](#w07) P1 | Identify the device port and record the destination | Prove one safe USB path or prepare an existing Pico |
| 08:00–09:00 | [W08](#w08) P1 | Photograph headers and reserve cable routes | Choose **one** ready kit. A new GPIO build needs a separate bench block |
| 09:00–10:00 | [W09](#w09) P0 | Capture board, DIMM and PSU evidence, verify phone reception | External alert setup, inaccessible labels |
| 10:00–11:00 | [W10](#w10) P0 | Rehearse from the travel laptop with no apartment LAN | Already approved assisted recovery |
| 11:00–12:00 | [W11](#w11) P0 | Restore, observe and leave a private handoff | No new installation |

If a P0 step fails, use the three P1 hours to fix it. **With only two hours** spend 20 minutes on W01, 40 on W02, 20 on W03 and 40 on W10–W11. If you have all the GPIO parts and want to prioritize T5, reserve W06–W08 together for the isolated bench work after P0 passes. Three hours is a time limit, not a guarantee of safe installation. Thermal imaging stays parked. Ordinary console capture and reliable cooling are still in scope.

### Put these on the table first

| For | Physical items to find or bring |
|---|---|
| P0 fallback | Travel laptop and charger, phone with cellular data, local display with the right VGA input or active converter, known wired keyboard, Ethernet leads, removable labels, camera, recovery media and a protected backup destination |
| P0 service | Matching equipment manuals, ESD protection, suitable tools, secure mounts and cooling, correct replacement battery only after checking the board marking and procedure |
| P1 networking and storage | Compatible host NIC and riser if missing, spare USB Ethernet adapter or a verified isolated switch segment, extra patch lead, separate expendable SSD and matching enclosure with adequate power |
| P1 direct control | Documented device-mode cable and power arrangement or a Pico, data cable, 3.3 V UART interface and safe power sequencing. See [W07](#w07) before buying a cable. |
| P1 pins | [Two isolated contact channels, harness, meter and pulse indicator](#gpio). One channel suffices for a power-only bench trial. |
| P1 capture | [Active VGA source to HDMI output converter, CSI bridge, ribbon, 3B+, media, supply and network link](#video) |

**Service precautions.** Coordinate any outage. Before handling internal connectors, shut the affected equipment down cleanly, disconnect every AC supply and other source of standby or backfeed power, follow its service procedure and use ESD precautions. De-energize the Pi before changing header wiring, including any PoE supply. A stopped OS is not proof of isolation. Keep power supplies closed. Do not unplug cooling or the only working management path for a test. Reconnect only after checking orientation and securing loose leads. These are operator instructions. Any agent still needs specific authorization for each server action, deployment, service change or experiment under [AGENTS.md](../AGENTS.md). [X9 installation instructions](https://www.supermicro.com/manuals/motherboard/C216/MNL-1330.pdf#page=27) · [X10 installation instructions](https://www.supermicro.com/manuals/motherboard/C600/MNL-1689.pdf#page=23)

## Get one server ready first

<a id="w01"></a>
### W01 · Identify and label the actual machines

- [ ] **Likely** — Take a wide photo showing the router, switch, hub, X9 and X10. Follow each plug and label both ends with box and function. Distinguish hub power, switch power, each server supply, BMC, host LAN, boot link, USB target and video source. Record which devices would disappear together.
- [ ] **Likely** — Record current power state, boot choices, loaded media, normal OS, controller access, fan owner and visible warnings for each host. Check whether one server is the only reliable fallback. Do one machine at a time.
- [ ] **Likely** — Photograph the model suffix, PCB revision, front-panel connector with its pin-1 mark, harness labels and the Orange Pi header with the board text legible. Do not remove a live harness to get a better picture. Keep identifiers, photos and credentials private.

<a id="w02"></a>
### W02 · Make sure you can get back in

- [ ] **Likely** — Keep the original session open. Disconnect the travel laptop from apartment Wi-Fi and Ethernet and use a phone hotspot. Open a fresh VPN connection, SSH login and trusted HTTPS login. Check both server cards and the correct console. Repeat after closing the new sessions. Confirm access to second factors away from home.
- [ ] **Conditional** — Label the recovery path if the Orange Pi disappears. If you already have an independently reachable outlet or console, confirm the right device is visible over cellular without changing power. Otherwise walk a local helper through identifying the correct box and lead by photo. Their first action is to call you. A switch controlled solely by the failed Pi cannot rescue it.
- [ ] **Conditional** — If neither exists, write **no recovery after hub or ISP failure**. Keep the current uplink, startup settings and remote power state stable over break. Check backup readability and account recovery while the local keyboard is available. Use [the access worksheet](REMOTE-ACCEPTANCE-2026-12-19.md#access) for the account and backup details.

<a id="w03"></a>
### W03 · Make cooling and startup independent of your presence

- [ ] **Likely** — Check both CPU heatsinks and fans where fitted, air ducts, DIMM and riser airflow, PSU alarms, secured drives, stand-offs and cables clear of blades. Check for loose metal, unsupported cards and strain on connectors. Pay special attention to the open-bench X10.
- [ ] **Likely** — Match actual spinning fans with RPM and temperature readings. Identify who maintains safe cooling if the hub process exits. The temporary guard is insufficient proof. Confirm a safe autonomous board/fan policy before any hub restart. If you cannot establish safe unattended operation, leave the affected machine off by owner decision.
- [ ] **Conditional** — Locate the Pi's recoverable boot medium, local display and keyboard. Check the [startup inventory](REMOTE-ACCEPTANCE-2026-12-19.md#startup) with a person present. Only in an approved window with independent cooling, rehearse a graceful restart and repeat W02. Leave cold recovery unverified if skipped. Do not simulate a site blackout.

<a id="w04"></a>
### W04 · Establish the console and firmware fallback

- [ ] **Likely** — Trace each dedicated management jack to its existing management switch or segment. Keep that working path. Use the local screen and keyboard to identify which machine matches each remote image. Look for an advancing clock, then an approved harmless key and release at a safe prompt. Compare embedded and standalone consoles. Check the permissions on the actual account. Coordinate #4 with its owner.
- [ ] **Likely** — During a planned local boot, photograph the normal disk entry, boot mode, one-time boot menu key, serial redirection settings, PXE choice and clock. Verify how to leave setup without saving. If you need SOL, record the selected COM channel, baud and whether firmware and OS each produce output. No picture or usable input means the corresponding remote firmware work stays blocked.
- [ ] **Conditional** — For battery warnings check the precise cell, orientation, manual and downtime approval. Preserve firmware settings first. If the board needs service, use its specified procedure, recheck clock and boot order and verify retention locally. Defer unattended firmware changes if retention is uncertain. Keep the local console available until W10.

<a id="w05"></a>
### W05 · Give one host a normal boot path and usable Ethernet

- [ ] **Likely** — Trace a second cable from a **host** NIC, separate from the BMC. For X9 check the currently wired host port first. For X10DRU-XLL inspect the actual riser and NIC. Verify compatibility and cooling before fitting a card in a service window. A responding BMC alone supplies neither host Ethernet nor proof of a working OS.
- [ ] **Conditional** — Connect the host port to the intended host network. Compare the link light, switch port and the OS interface that actually acquires a lease. In a Linux shell use `ip -br link`, `ip -br address`, `ip route` and `lsblk -o NAME,SIZE,TYPE,MODEL,MOUNTPOINTS`. Keep output private. Match the OS and disk to the physical box. Reserve a stable lease if authorized. Do not repurpose an unknown disk.
- [ ] **Conditional** — If an approved ordinary boot is possible, use the intended local disk with no installer first or stale override. Verify a fresh OS login from the management path and identify a host-only health check. Preserve the ability to choose a one-time alternative. X9 previously needed a manual UEFI choice. Prove remote firmware input before relying on it. X10's successful RAM banner did not establish a disk OS.
- [ ] **If blocked** — Record the exact missing NIC, riser, cable, installed OS or login. Continue with BMC reads and software fixtures. Leave remote fault injection, boot-order changes and unattended resets blocked on that server.

## Install only the optional paths you can prove

<a id="w06"></a>
### W06 · Connect the rescue network and data disk

- [ ] **Conditional** — Plug a spare USB Ethernet adapter into an available host-mode hub port. Tag its cable **BOOT** and connect to a spare host NIC or a dedicated isolated boot switch. Keep the hub's uplink, BMC and everyday host network intact. Record the adapter identity and link on both ends. Do not start DHCP on the apartment LAN. If only a shared port is available, keep the known arrangement until isolation is reviewed.
- [ ] **Conditional** — Put the spare SSD in its enclosure, give it sufficient independent power and attach it to a free **host** port. Compare `lsblk -o NAME,TYPE,SIZE,MODEL,TRAN,MOUNTPOINTS` before and after. Record the unique stable device reference privately. Check it remains present while other USB devices are in use. If the fast port is also your device-mode candidate, allocate it to one function only.
- [ ] **Likely** — Leave a known RAM rescue image, its digest, an exit to normal boot and the independent BMC cable available. Record whether boot networking can be tested without recabling. If there is no confirmed disposable SSD or isolated data path, defer persistence. No formatting or kernel change is needed to inventory a disk.
- [ ] **Afterward** — A single approved writer, a pre-provisioned test filesystem and the two-boot marker check are [R06](REMOTE-ACCEPTANCE-2026-12-19.md#r06). Never mount the live backing file simultaneously on the hub. NFS needs a different kernel capability. A data volume beside RAM root and a SAN root are separate results.

<a id="w07"></a>
### W07 · Choose one keyboard and mouse path

**First label the physical destination.** A UI selection cannot transfer a USB cable to another host. If the BMC already gives reliable input and you lack the pieces below, keep BMC input and leave T1–T3 and #12 on the list.

- [ ] **Direct gadget, conditional** — Identify the dual-role port against the [Orange Pi 4 Pro manual, §5.3](https://orangepi.net/wp-content/uploads/2026/01/OrangePi_4_Pro_A733_User-Manual_v1.4.pdf#page=230). The manual identifies the blue OTG port and describes the Type-C supply separately. Verify the revision, actual Linux role and power arrangement. Do not assume the Type-C power socket provides gadget data or join two powered host ports with a generic A-to-A lead. If VBUS isolation, device mode or the cable is uncertain, skip this connection.
- [ ] **With a verified connection** — Read `cat /sys/class/udc/*/state` before and after. A configured controller plus matching target-side `lsusb -t` is enumeration evidence. Confirm keyboard, pointer, key release on tab close and the intended storage state. Check firmware input only during an approved boot. Record which server stays connected. Switching profiles or testing the second board will need alternate recovery and may need someone local.
- [ ] **Pico alternative, conditional** — While the Pico is on your laptop, install the correct CircuitPython image and copy both [firmware files](../group_07_project-main/firmware/pico-hid/README.md). Check the documented GP15 maintenance recovery before stowing it. The target USB port powers the Pico. Use a known data cable. Do not join the two boards' power rails.
- [ ] **Pico serial link** — Prefer a known powered-off-safe 3.3 V UART interface if the boards can power down separately. Route hub TX to Pico GP1/RX (physical 2), Pico GP0/TX (physical 1) to hub RX, and signal reference per the interface design. For a compatible common-reference UART that means Pico GND (3) to the UART ground. Never use RS-232 levels. If one end could feed an unpowered board through a signal line, leave it disconnected until the interface is protected. [Pico pinout](https://pip-assets.raspberrypi.com/categories/610-raspberry-pi-pico/documents/RP-008307-DS-2-pico-datasheet.pdf?disposition=inline#page=5)
- [ ] **UART choices** — Orange Pi header 8 (PL6, TX), 10 (PL7, RX), 6 (ground) are [UART7 candidates](https://orangepi.net/wp-content/uploads/2026/01/OrangePi_4_Pro_A733_User-Manual_v1.4.pdf#page=148). No `/dev/ttyS7` was present at inspection. Confirm mapping and console conflicts before any approved overlay or reboot. A suitable USB-to-3.3 V UART on a free hub host port can avoid that change. Reserve its stable serial device for `KVM_HID_UART`. Do not substitute a random existing tty.
- [ ] **Pass** — At 115200 8N1, look for firmware 1.1, changing sequence and `ready` in the authenticated `/api/agent/observation`. Test one key, key release and pointer on the correct screen. Keep a working alternate keyboard path. [HID diagnostics](../group_07_project-main/docs/HID-LINK.md)
- [ ] **If needed later** — Leave a spare client PC reachable with a clearly designated disposable test drive for T3. Collect NCM port evidence for each board separately while a person can move the cable. Keep the last good HID profile and wired recovery. Never switch a gadget carrying active media or the only network path. See [R07](REMOTE-ACCEPTANCE-2026-12-19.md#r07) and [R08](REMOTE-ACCEPTANCE-2026-12-19.md#r08).

<a id="w08"></a>
<a id="gpio"></a>
### W08 · Wire the motherboard buttons through isolated contacts

**What the missing board does.** The Orange Pi controls the input side of an isolated switch. The output side is a separate two-terminal contact that closes briefly, just as the case button does. There is one switch per button. A third, independent circuit can report whether the power light is on. An unidentified PNP, NPN or MOSFET cannot supply that isolation on its own. Do not connect an Orange Pi GPIO, 3.3 V rail or ground directly to JF1.

**If you only have loose transistors today, stop after step 1.** You can lay out, photograph and label a disconnected harness, keep both case buttons usable and test BMC fallback. You cannot finish this part remotely without a helper fitting and qualifying the missing hardware.

#### 1. Identify the button end before buying a harness

- [ ] **Likely** — With the equipment safe to service, photograph the board name, revision, pin-1 mark, JF1 and the case lead before touching anything. Find the power and reset paths on the existing case cable. If it is one ribbon, get a matching keyed pass-through breakout. Do not cut the ribbon or offset the original plug by a row.
- [ ] **Likely** — If a switch cable can be removed safely, check continuity **only on the passive button lead disconnected from all electronics**. Verify open when released and closed only while its matching button is pressed. Label the two pairs `PWR A/B` and `RST A/B`. If the front panel is active electronics or the pair cannot be identified, stop at the photographs. Do not try candidate pins with a screwdriver.
- [ ] **Likely** — Choose **one** authorized target. Write the host alias on both ends and identify the corresponding physical console. The installed software drives one hub-local harness. A browser target selection does not switch the wiring. Do not parallel two servers, or use GPIO to bypass a read-only management policy.

| Board | Power and reset pairs | What must be checked locally |
|---|---|---|
| X9SPU-F | JF1 **1–2** power, **3–4** reset. The next pair is unrelated. | Orient by pin 1. The overview drawing and the detailed table disagree on pin 2's electrical label. Treat 1–2 solely as a pair for a floating, normally open contact. Never use pin 2 as a ground reference. The PWR LED pair 15–16 is documented with +5 V on 15. Keep it off the Pi. [Supermicro drawing](https://www.supermicro.com/manuals/motherboard/C216/MNL-1330.pdf#page=42) · [LED table](https://www.supermicro.com/manuals/motherboard/C216/MNL-1330.pdf#page=43) · [Button table](https://www.supermicro.com/manuals/motherboard/C216/MNL-1330.pdf#page=45) |
| X10DRU-XLL | The JF1 drawing shows the power pair at the 1–2 end and reset in the adjacent row. | Supermicro also describes a proprietary front-panel card. **Hold wiring** until the actual assembly, breakout and passive button pairs are confirmed. Use only its verified switch-side pairs. Never transpose the X9 LED pinout or push loose leads into an add-on connector. No matching adapter means BMC only. [Supermicro X10 manual, §2-6, p. 2-21](https://www.supermicro.com/manuals/motherboard/C600/MNL-1689.pdf#page=43) |

#### 2. Choose the isolation hardware

**Preferred for a short visit** — Obtain a two-channel, 3.3 V logic-compatible, **active-low** interface with two independent, normally open, floating switch outputs rated for low-level DC signals. Choose optical isolation with nonpolar PhotoMOS outputs for the opto target. A suitable dry-contact relay can simulate a button but does not by itself prove the optical requirement. Look for documentation of unpowered behavior, released inputs, GPIO current, output leakage and isolation between each contact pair and the controller. A module marked “opto” can still have shared output grounds or a 5 V input pull-up. Reject an unknown circuit, shared output common, active-high-only board or mains AC-only solid-state relay.

- [ ] **Buy or find** — Two channels, one keyed front-panel pass-through for the exact chassis, two separate two-wire leads, locking or shrouded controller connectors, insulated enclosure, stand-offs, strain relief, labels, a meter and a way to capture a short pulse on a dummy load. For unattended use choose a hardware limit that releases each contact even if its command stays low. A bare optocoupler cannot time out.
- [ ] **Read the terminal drawing** — With a compatible module, the Pi side has logic power/reference and two inputs. Wire only the supply specified by the module. A 3.3 V logic rating alone does not mean the Pi can power its coils. With a relay, each button gets the separate `COM` and `NO` of **its own** channel. Leave `NC` empty. With a nonpolar PhotoMOS switch use its two load terminals. Avoid an ordinary polarized optotransistor across a pair of uncertain polarity.
- [ ] **If building one** — The example below is for a disconnected low-voltage bench fixture. Identify the complete part markings and check the package pinouts. If that cannot be done, buy an assembled interface or postpone. A new circuit is outside the one-hour W08 allowance.

<details>
<summary>Optional bench build with an identified PNP and a separate optical switch</summary>

A known **2N3906 PNP** can drive the input LED of a **Panasonic AQY212EH**. The PhotoMOS provides the isolated, normally open output. A lone transistor is insufficient. This is a proposed circuit for testing, unverified on your equipment. Repeat once per button. Do not substitute an unknown “P” device, a P-channel MOSFET or an NPN into these connections. [onsemi 2N3906](https://www.onsemi.com/download/data-sheet/pdf/2n3906-d.pdf) · [Panasonic ratings](https://industry.panasonic.com/global/en/products/control/relay/photomos/number/aqy212eh) · [Panasonic package and wiring drawing](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/8522/semi_eng_ge1a_aqy21_e.pdf#page=7)

For one channel, use a verified PNP, one AQY212EH DIP-4, 2.2 kΩ, 10 kΩ and 270 Ω resistors, a current-limited 3.3 V bench supply and a separate dummy contact circuit. Locate E, B and C from the **exact** transistor datasheet. Read the relay package from its index mark.

```text
Controller side, one channel                    Isolated load side

3.3 V ─────────────────────── PNP emitter
3.3 V ── 10 kΩ ──┐
                  ├────────── PNP base
active-low ─ 2.2 kΩ ┘
PNP collector ── 270 Ω ──── AQY pin 1 (+)    AQY pin 4 ── switch wire A
controller GND ──────────── AQY pin 2 (−)    AQY pin 3 ── switch wire B
```

1. Start disconnected from the Pi and server. At the bench simulate the control level **through the 2.2 kΩ resistor**. High or open should release the switch. Low should close it. Measure voltage across the 270 Ω resistor to derive LED current. Never put an ammeter across the supply.
2. The design estimate is about 6.9 mA from `(3.3 − 0.2 − 1.25) / 270`. Panasonic specifies 5–30 mA recommended LED current. Measure under load. Verify actual GPIO sink requirement, rail budget, off-state leakage and release for the selected parts. An unsuitable reading means redesign before any connection.
3. The pull-up biases a floating base off. It cannot defeat a pin actively held low. **This simple stage has no timeout.** Keep it on the bench unless a separate hardware pulse limit and fail-open behavior are demonstrated. Do not leave a breadboard in service over break.

</details>

#### 3. Match the Orange Pi end, with the motherboard disconnected

The following is a **proposed allocation**, not an installed pin map. Header positions are physical numbers. Confirm the pin-1 mark on the actual Orange Pi 4 Pro A733, match the printed board revision and count the two rows. The [Xunlong 40-pin table, §3.15](https://orangepi.net/wp-content/uploads/2026/01/OrangePi_4_Pro_A733_User-Manual_v1.4.pdf#page=122) and [3.3 V specification](https://www.manualslib.com/manual/4700508/Orange-Pi-4-Pro.html?page=122) apply to this board. Never copy Raspberry Pi BCM numbers.

| Orange Pi physical pin | Kernel pad and proposed app setting | Connect on the controller side only |
|---|---|---|
| 15 | PK24 · `POWER_PIN=gpiochip0:344` | Active-low input 1, labeled PWR |
| 18 | PK25 · `RESET_PIN=gpiochip0:345` | Active-low input 2, labeled RST |
| 22 | PD23 · `POWER_LED_PIN=gpiochip0:119` | Optional verified 3.3 V sense output into Pi. Leave disconnected and disabled initially |
| 1 or 17 | 3.3 V rail | Only the reviewed low-current logic supply or pull-up if compatible |
| 6 | Controller ground | Controller-side reference only. Do not run it to JF1 |
| None | `CMOS_CLEAR_PIN=-1` | No wire to the clear pads |

At inspection, libgpiod 2.2.1 reported these lines as **unnamed inputs**. The pin controller reported the named pads unclaimed and the same numbered GPIO ranges on `2000000.pinctrl`. This is why the examples use chip and offset. Unclaimed does not prove voltage, correct physical wiring, boot behavior or spare current. Recheck after any image, kernel, overlay or hardware change. If even one mapping differs, stop and remap before enabling an output.

```bash
# Read-only checks for the inspected image. Do not use a GPIO sweep.
tr -d '\0' </proc/device-tree/model
echo
gpiodetect
sudo gpioinfo -c gpiochip0 119 344 345
sudo grep -E '^(119|344|345):' /sys/kernel/debug/pinctrl/2000000.pinctrl/gpio-ranges
sudo grep -E 'PD23|PK24|PK25' /sys/kernel/debug/pinctrl/2000000.pinctrl/pinmux-pins
readlink -f /opt/pikvm/config/gpio_pinout.conf
```

#### 4. Qualify each output on a dummy load first

- [ ] Power down the controller before attaching signal leads. Keep both motherboard plugs **physically disconnected**. Wire the module input side as above. Use a separate low-voltage test indicator with appropriate current limiting on each floating contact pair. Use a logic recorder on the dummy circuit for brief pulses. A continuity beeper can miss them. Keep any instrument ground away from the actual motherboard circuit.
- [ ] Confirm that both channels are open with no controller power, at idle and while the Pi and service start. Verify a lost input, stopped service and interrupted pulse on a spare or isolated bench setup. Prove the independent limiter releases a stuck-low input. Do not pull power on the production Pi. A channel that closes on boot, stays on, chatters or bumps its neighbor fails.
- [ ] **Only in an approved local service window** — Back up the original configuration privately. Current software first reads `/etc/kvm/gpio_pinout.conf`; when present that local file is the complete pinout and survives release changes. If it is absent the process reads the packaged [config/gpio_pinout.conf](../group_07_project-main/config/gpio_pinout.conf) relative to `/opt/pikvm` at startup. Migrate, roll back and revalidate exactly as [GPIO behavior](../group_07_project-main/docs/GPIO.md) describes. Keep the verified mapping off-repo and never paste site pin values into Git or issues. Keep BMC access and autonomous cooling available.
- [ ] Start with this **disconnected test** example after verifying pin 15. Use a single setting per key. Keep unused lines explicitly disabled.

```ini
GPIO_BACKEND=chardev
POWER_PIN=gpiochip0:344
POWER_PRESS_MS=200
RESET_PIN=-1
RESET_PULSE_MS=200
POWER_LED_PIN=-1
CMOS_CLEAR_PIN=-1
```

- [ ] Warn viewers. An authorized operator can restart only `kvm-web` to reload a reviewed file with `sudo systemctl restart kvm-web`. Check `sudo journalctl -u kvm-web -b --no-pager | grep 'GPIO' | tail -20` and the above `gpioinfo` command. Expect the assigned line held by `kvm-web` and at its released level. A failed request or conflicting owner means restore the disabled setting.
- [ ] Use the console's **Press button** on the dummy channel. [The UI](../group_07_project-main/web/power_controls.js) routes this action to the pins even when other controls use BMC. Confirm one closure of about 200 ms on PWR and none on RST. Recheck idle. Enable `RESET_PIN=gpiochip0:345` only after mapping channel two, reload as above and separately observe a GPIO reset pulse on its dummy circuit. The UI's ordinary Reset can route to BMC. Verify the route first. If uncertain, skip reset. Do not use Power cycle for a pulse test.
- [ ] Record the actual levels and pulse duration, measured startup behavior and release on failure. If anything disagrees, disconnect the harness with equipment isolated, restore the original file and restart in the approved window. Recheck the disabled configuration. [GPIO behavior](../group_07_project-main/docs/GPIO.md) · [Application routing](../group_07_project-main/src/main.cpp)

#### 5. Attach only a qualified channel

1. Obtain specific approval and stop the target cleanly. Isolate every supply on the server and controller. Do not remove a working case lead until you have marked its orientation. Keep the isolated device secured off metal and the wiring clear of fans.
2. Install the keyed pass-through. Preserve each case button as a normally open switch across its own original pair. Connect the two **isolated** output wires in parallel, initially PWR only. Leave RST capped and separate. No shared jumper between pairs. [Parallel front-panel wiring principle](https://docs.pikvm.org/_diy_wiring_atx/)

```text
Verified power pair A ──┬── original case power button ──┬── B
                        └── isolated channel 1 NO ──────┘

Verified reset pair A ──┬── original case reset button ──┬── B
                        └── isolated channel 2 NO ──────┘
```

3. Inspect before restoring power. With an observer and separate authorization, verify normal case-button operation and one intended short power press from a known state. Check the local screen, BMC transition and audit against the target label. Do not retry an uncertain response. An unexpected transition or failed local button means isolate and restore the original harness.
4. Only in a separate authorized interval, after a clean shutdown and isolation, fit RST if qualified. A reset interrupts the OS. Use only an approved disposable state with no writes or attached media. Verify a single observed transition and normal recovery. If this test cannot be done, leave reset disconnected and disabled. Test no other server.
5. Leave enabled only channels with completed tests, mechanical retention, independent release and a recovery plan. Otherwise unplug and cap each isolated lead, restore disabled settings and use BMC. Software release retries alone do not make a stuck output safe.

#### 6. Sense the power light separately

- [ ] **Optional** — The simplest non-contact trial is a visible-light phototransistor facing the **actual case power LED** inside an opaque removable sleeve. Keep the original LED working. Do not use a standby, UID, network or disk light. If there is no distinct power LED, keep sense disabled. The BMC remains a separate source.
- [ ] **Bench example only** — For a verified [Vishay TEPT4400](https://www.vishay.com/docs/81341/tept4400.pdf), try emitter to Pi ground and collector to the proposed pin 22 input with a 10 kΩ pull-up to Pi 3.3 V. This starting resistor is an estimate. Measure light and dark levels before attaching the GPIO. Confirm the input thresholds with margin, varying room lighting and checking sleep/blink states. [Vishay application note](https://www.vishay.com/docs/84154/appnotesensors.pdf#page=3)
- [ ] **After verification** — If lit gives low and dark gives high, use `POWER_LED_PIN=gpiochip0:119` and `POWER_LED_ACTIVE_HIGH=0`. For another reviewed sensor match the actual polarity. Compare the authenticated `GET /api/power/state` with the real machine in both states. A slipped sensor can look like off. Leave `POWER_LED_PIN=-1` if ambiguous. Never feed either board's LED rail directly into the Pi.
- [ ] **CMOS remains a local service procedure.** Both board manuals require AC removal and describe JBT1 as pads. The X10 manual also requires removal of the onboard battery. A dark LED or a software “off” status cannot establish those conditions. Leave `CMOS_CLEAR_PIN=-1`, leave JBT1 untouched and keep approval/interlock tests on fakes. [X9 p. 2-27](https://www.supermicro.com/manuals/motherboard/C216/MNL-1330.pdf#page=53) · [X10 p. 2-28](https://www.supermicro.com/manuals/motherboard/C600/MNL-1689.pdf#page=50)

<a id="video"></a>
#### W08 alternative · Leave ordinary console capture connected

- [ ] **Conditional** — Verify the adapter converts **from VGA to HDMI**. With the Pi 3B+ off, seat the correctly oriented CSI ribbon in the compatible capture bridge and camera connector and close both latches according to their markings. Connect server VGA out → powered active VGA-to-HDMI converter → bridge HDMI in. Keep the other known console available.
- [ ] Power the 3B+ from an adequate supply. Cable its Ethernet to the private capture link. Verify you can still reach the capture node after putting away the local display. Match its source label to the right server. A missing converter supply, wrong-direction converter or reversed ribbon cannot be fixed by a remote restart.
- [ ] Check a changing local picture, boot-screen timing and an OS mode. If the receiver is already authorized and configured, confirm one permitted publisher, a fresh hub frame, correct target and stale-frame handling on the isolated test setup. Keep the stream private. Use the [capture-node runbook](../group_07_project-main/docs/CAPTURE-NODE.md) later for software activation. Record ten paired timing samples if practical. Keep BMC fallback if any part is missing. This is separate from the shelved thermal camera.

## Finish before walking out

<a id="w09"></a>
### W09 · Collect the evidence you cannot fetch over SSH

- [ ] **Likely** — Photograph board model and revision, DIMM bank lettering and orientation, populated slots, visible fan header labels, riser arrangement, drive labels, PSU bays, rack positions and a reference scale. Note what is inaccessible. Do not disturb live parts. Capture both ends of the new cables and any unused leads parked safely. Use [component-map requirements](../group_07_project-main/docs/COMPONENT-MAP.md) for the later drawing.
- [ ] **Conditional** — If the redundant PSU alarm or thermal behavior requires a physical observation, book an attended service window. Never interrupt the only supply. Low-duty trials, case closure and interventions requiring a battery, jumper, fan or new cable need another person on site. Keep the separate [fabrication list](HARDWARE-CHECKLIST-2026-12-19.md) outside this clock.
- [ ] **Conditional** — From cellular, confirm receipt and clearance of an approved harmless test alert. Name who checks the site if the Pi itself vanishes. The December observation found the monitor inactive. Without a working destination or independent check-in, mark alerts unproven. See [R11](REMOTE-ACCEPTANCE-2026-12-19.md#r11).

<a id="w10"></a>
### W10 · Rehearse with your hands off the equipment

- [ ] **Likely** — Put away the local keyboard and display. Use only the travel laptop on cellular. Start new VPN, SSH and web sessions. Find the machine from the private labels. Compare the moving console, power and sensors with its independent OS response. Verify the correct host receives any authorized benign input. Record every time you have to walk back to the rack.
- [ ] **Conditional** — If a restart or image boot was separately approved and already performed, confirm that the ordinary OS, disk choice, networking and login have returned. Do not create a fault or reboot just to complete this worksheet. Verify a helper can identify the right outlet and cable without touching either.
- [ ] **Likely** — If an outside test fails, fix wiring or record the exact visit needed. Reserve the final hour for restoring and observing. Avoid new installations or unreviewed config changes.

<a id="w11"></a>
### W11 · Freeze the resting state

- [ ] **P0 · Likely** — Restore the intended disk/menu, media, firmware flags, fan ownership, temporary roles and tokens, and cable routing. Compare to the W01 record. Review activity, failed units, timestamps, storage space and thermal trends for at least the final 30 minutes. Make no new upgrades in this interval.
- [ ] **P0 · Likely** — Keep this handoff privately for **each** target. Record date, release, operator, label, safe resting power/OS, normal boot, BMC and OS paths, input destination, independent fallback, cable or outlet label, alert recipient, tested-from-outside time, last successful action, remaining blocks, rollback owner and next allowed operation. Reference secrets by vault item only.
- [ ] **P0 · Likely** — Give each path one result. **Remote-ready** means observed from outside with a tested way back. **Observe only** means readable with no proven recovery. **Local visit needed** means a wire, part, person or safe intervention is still missing. Power down unsafe equipment by explicit owner decision. A missing peripheral does not prevent offline software work.

| Before leaving, mark each row | Minimum proof | If absent over break |
|---|---|---|
| Hub and site recovery | Fresh outside login plus a separate way back | Read-only work on a reachable hub, no risky network or startup changes |
| X9 and X10, separately | Identified console, appropriate access, visible response, disk fallback, safe cooling | Keep affected server observe-only or off. Do not assume one proves the other. |
| M4 and testing rescue | Wired host, isolated data path, dedicated storage and recoverable boot | Build and simulate, defer target persistence |
| M7/M8 evaluation | Approved expendable host, health check, console, rollback and independent operator | Rehearse and score synthetic runs only |
| T1–T6 and NCM | Tested connections left in place on that exact machine | Schedule a helper or return visit for missing connections |
| Fan policy and BIOS | Reliable sensors, retained settings, intervention plan | Use advice or readback only |

### Private departure record to fill in

Copy this blank table into a private note. Keep a timestamp and evidence reference in each tested cell. Use **unknown** if you did not verify it.

| Field | Hub and site | X9 | X10 |
|---|---|---|---|
| Physical identity, cable label and power source | ___ | ___ | ___ |
| Safe idle state, cooling owner and remaining alarms | ___ | ___ | ___ |
| Outside login and independently tested recovery | ___ | ___ | ___ |
| Startup service / normal OS and boot fallback | ___ | ___ | ___ |
| Observed role, screen, input and alternate console | ___ | ___ | ___ |
| Host path, health check, export and attached media | ___ | ___ | ___ |
| Alerts received, last test, contact and recovery notes | ___ | ___ | ___ |
| Remote-ready / observe only / local visit needed | ___ | ___ | ___ |
| Next allowed step and action requiring a local visit | ___ | ___ | ___ |
| GPIO destination, physical pins, switch pairs, isolation, measured release and LED truth | ___ | ___ | ___ |
| Missing item and who can physically install it | ___ | ___ | ___ |

Keep a private copy on the travel laptop. For remaining tasks use [the R01–R14 guide](REMOTE-ACCEPTANCE-2026-12-19.md) and [the older checklist crosswalk](REMOTE-ACCEPTANCE-2026-12-19.md#where-the-older-human-checklist-went). A blocked hardware step leaves offline development available.
