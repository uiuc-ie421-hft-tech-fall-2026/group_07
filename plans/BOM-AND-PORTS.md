# Lab BOM & Port Map

Revised 2026-11-16 for the hub-and-peripherals platform in [ARCHITECTURE.md](ARCHITECTURE.md). The earlier revision assumed one Raspberry Pi 4 doing capture, USB gadget HID/media and GPIO; that single-board design is retired. Rows marked **verify** come from published board descriptions and have not been checked on our hardware.

## Boards

| Board | Role | Runs |
|---|---|---|
| Orange Pi 4 Pro 4 GB | **Hub.** The only board operators and the agent talk to. | Caddy, kvm-web, MediaMTX, kvm-bmc, netboot services, agent, storage |
| Raspberry Pi 3B+ | **Capture node.** Video in; optionally the motherboard pins. | Capture + encode, publishing to the hub. A pin service only if pins are wired here. |
| RP2040 Pi Pico | **Input emulator.** USB keyboard and mouse to the target. | Firmware only |

## Hub ports (Orange Pi 4 Pro)

| Port | Reported | Role |
|---|---|---|
| Gigabit Ethernet | 1 (**verify**) | Uplink and PoE+ power |
| PoE | Optional module on a 4-pin header (**verify** module, class and 5 V output current) | Powers the hub; see power budget |
| USB 3.0 host | 1 (**verify**) | NVMe enclosure |
| USB 2.0 host | 3 (**verify**) | USB Ethernet adapters; see port math |
| USB 2.0 Type-C OTG | 1; one source lists it as power input only (**verify** device mode, and that it is free when PoE powers the board) | Mass-storage gadget for virtual media if device mode works; otherwise unused |
| 40-pin header | GPIO, UART, I²C, SPI | UART to the Pico; motherboard pins if wired to the hub |
| Wi-Fi | Present (**verify**) | Not used for control paths |

## Capture node ports (Raspberry Pi 3B+)

| Port | Role |
|---|---|
| CSI | HDMI capture bridge, fed by a VGA→HDMI converter from the target |
| Ethernet (≈300 Mbit, shares the USB 2.0 bus) | Link to the hub; ample for one H.264 stream |
| GPIO | Motherboard pins through the opto board, **only if** that option is chosen |
| USB | Unused. The 3B+ has no USB device mode, which is why input is on the Pico. |

## Input emulator (Pico)

| Port | Role |
|---|---|
| USB | Device to the target: keyboard + mouse |
| UART | Link to the hub. The single USB port faces the target, so the hub link cannot also be USB. |
| GPIO | Spare; a candidate for motherboard pins |

## Hub port math

| Hub port | Device |
|---|---|
| Ethernet | Uplink + PoE |
| USB 3.0 | NVMe |
| USB 2.0 #1 | Ethernet adapter → BMC |
| USB 2.0 #2 | Ethernet adapter → target boot network |
| USB 2.0 #3 | Ethernet adapter → capture node |
| UART (header) | Pico |

Every host port is used, so a 5G modem, thermal camera or JTAG probe needs a powered hub or frees a port by sharing a segment. USB 2.0 adapters cap the boot network near 30–40 MB/s, which is acceptable for rescue images and slow for large disk images; if that matters, put the boot adapter on USB 3.0 through a powered hub with the NVMe.

## Open hardware decisions

| Decision | Options | Recommendation |
|---|---|---|
| Hub ↔ capture node link | **A)** dedicated USB Ethernet adapter. **B)** one adapter plus a small switch shared with the BMC. **C)** Wi-Fi. | **A.** B saves a port but puts the BMC on the same segment as the capture node; C makes video depend on radio conditions. |
| Motherboard pins (power, reset, CMOS, LED sense) | **A)** hub 40-pin header. **B)** capture node GPIO with a pin service. **C)** Pico GPIO over the same UART. | **A.** Power and reset should work when the capture node is down, and the existing GPIO code only needs its pin tool replaced. Choose B or C only if cable length to the front-panel header forces it. |
| Virtual media | **A)** hub Type-C in device mode as mass storage. **B)** netboot and BMC virtual media only. | Decide after testing device mode on the hub. Plan on **B** until then. |
| Boot network adapter | **A)** dedicated. **B)** shared with the BMC segment. | **A.** DHCP for PXE must not reach the BMC or uplink. |
| Capture node power | **A)** hub 5 V. **B)** own supply. | Decide from the measured power budget. |

## Power budget

PoE+ (802.3at) delivers at most 25.5 W at the powered device, less after the PoE module's conversion. The hub, NVMe, three USB adapters, the capture node and the Pico must fit inside that if everything is powered from the hub. A 3B+ with a capture bridge and a bus-powered NVMe are the largest loads after the hub itself. Measure each at the wall before committing to a single-cable design; an externally powered NVMe or capture node is the fallback.

## Cable sets

**Minimum to manage one target without a BMC**

| Need | Hardware |
|---|---|
| Uplink + power | Hub Ethernet → PoE+ switch |
| Video | Target VGA → VGA/HDMI converter → HDMI/CSI bridge → capture node |
| Capture link | Capture node Ethernet → hub USB adapter |
| Input | Pico USB → target; Pico UART → hub header |
| Power and reset | Opto board → front-panel header |
| Boot | Hub USB adapter → target NIC |
| Image storage | NVMe on hub USB 3.0 |

**With a BMC:** add hub USB adapter → BMC port. The capture node, Pico and pins stay connected as the fallback path.

## Reduced feature matrix

| If missing… | Capability | Fallback |
|---|---|---|
| BMC adapter or no usable BMC | `bmc=false` | IP-KVM path: capture node, Pico, pins |
| Capture node | No video on the IP-KVM path | BMC remote console if available; otherwise blind power and boot control |
| Pico | No keyboard or mouse on the IP-KVM path | BMC remote console; netboot for unattended recovery |
| Pins | No GPIO power, reset or CMOS | BMC power control |
| Boot adapter | `netboot=false` | Virtual media if available |
| Hub device mode | No USB virtual media | Netboot; BMC virtual media |
| NVMe | RAM images only | No heavy NFS/iSCSI read-write |
