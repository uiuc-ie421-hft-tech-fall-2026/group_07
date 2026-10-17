# Lab BOM & Port Map

Pi 4 USB/host limits are a first-class risk. Do not assume the full vision cabling in week 1.

## Pi 4 ports (fixed)

| Port | Role |
|---|---|
| USB-C OTG | **Only** gadget to target (HID + MS ± NCM) |
| USB-A ×2 (USB2) + USB-A ×2 (USB3) | Host devices only |
| Gigabit Ethernet | Prefer **uplink** (engineer / WG) |
| CSI | HDMI capture bridge |
| GPIO | Opto → power / reset / CMOS / LED sense |

## MVP cable set (ship evaluation)

Minimum to demo OOB recovery on **one** target:

| Need | Hardware |
|---|---|
| Uplink | Onboard eth0 → site LAN |
| Target video | HDMI → CSI bridge |
| Target HID/media | USB-C OTG → target USB |
| Target power | Opto GPIO → front panel |
| Boot (pick **one**) | **A)** USB-Ethernet Pi→target NIC **or** **B)** USB-NCM if firmware supports |
| Storage for images | USB3 NVMe enclosure (highly recommended) |

**Not required for MVP:** second NIC for BMC, 5G modem, thermal camera, dedicated eth-bmc.

## Full vision cable set (stretch hardware)

| Need | Hardware | Bus |
|---|---|---|
| Uplink | eth0 | onboard |
| eth-boot | USB3 NIC | USB-A |
| eth-bmc | USB2/3 NIC | USB-A |
| NVMe | USB3 enclosure | USB-A |
| 5G | USB modem | USB-A |
| Thermal | USB camera | USB-A |

If USB ports/power are exhausted: powered hub on USB3; put modem+thermal on hub; keep NICs+NVMe on direct ports.

## Reduced feature matrix by BOM

| If missing… | Disable capability flag | Fallback |
|---|---|---|
| eth-boot and NCM unsupported | `netboot=false` | USB ISO media only |
| BMC NIC / no BMC | `bmc=false` | GPIO power + HDMI only |
| NVMe | still boot RAM images | no heavy NFS/iSCSI RW |
| Thermal cam | `thermal_camera=false` | BMC sensors / none |
| 5G | `wireguard` may still be eth-only | |

## Power budget note

Bus-powered NVMe + dual USB NIC + modem can brown out Pi. Prefer powered hub or externally powered NVMe; document measured current in lab notes.
