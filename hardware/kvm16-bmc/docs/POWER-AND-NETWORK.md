# Power and network

![Power and network](../preview/system.svg)

## Power: aux or PoE, either variant

Both variants run from a single **12 V bus** on the BMC board. That bus can be fed from:

- **AUX**: a 12 V DC adapter into the panel jack (10.8–14 V).
- **PoE**: on the **KVM / PoE IN** RJ45. An internal gigabit splitter takes the power off and passes the data through to the Pi.

Ideal-diode OR-ing lets both sources be connected at once. The higher one carries the load, and pulling either one does not reset the box. The BMC reads which sources are present on BCM27/BCM4 and measures the bus with the INA219. The hub can then report something like "running on PoE, aux lost".

Budget (`python tools/build.py`, full detail in `reports/checks.json`):

| | 5 V rail | 12 V bus | Needed at the PoE PD | Planned PoE | Aux adapter |
| --- | --- | --- | --- | --- | --- |
| 1U | 11.35 W (2.27 A) | 14.1 W | 16.0 W → **802.3at** (25.5 W) | at Class 4 | 12 V 2 A |
| 2U | 11.35 W (2.27 A) | 30.1 W | 34.2 W → **802.3bt** Class 5 minimum | bt Class 6 (51 W) | 12 V 4 A |

The 2U figure is dominated by the 24-port switch, allocated at 15 W. Most of these load figures are planning allowances (Pi 4B 7.5 W, capture 1 W, converter 1 W, selectors 1.25 W, logic 0.6 W, fans). Replace them with INA219 readings at bring-up. An 802.3af PSE (12.95 W) is **not** enough even for the 1U.

Rev 0 uses bought splitters. The planned 2U board-level path is a **Silvertel Ag5810** (802.3bt Type 4, 60 W, 12 V output) on a small commercially fabbed carrier with PoE magnetics. Gigabit pairs and PoE magnetics are outside what the shop's unmasked two-layer process should carry.

## Network: where the BMC ports live

The box is one node on a **BMC network**. That network is a switch that also holds every server's own IPMI/BMC port, plus the hub's BMC-side port: port B in the hub's two-port layout (`docs/HUB-NETWORK.md` on the software branches).

### 1U: external switch

```
server BMC ports 1..16 ─┐
hub port B (BMC side) ──┼── external switch
KVM16 1U  KVM/PoE ──────┘   (can also be the PoE source, 802.3at)
```

The KVM/PoE port, on the rear, is the box's only network cable. If the external switch supplies PoE, that one cable is also the box's only power cable.

### 2U: switch in the back

The 24-port board's jacks come straight through the rear panel:

| Port | Use |
| --- | --- |
| 1–16 | Server BMC ports. The port number matches VGA and USB lead numbers. |
| 17–22 | Spare: the hub, a PDU, a second KVM |
| 23 | KVM jumper (mode A) |
| 24 | Uplink |

The switch's ports all face out, so the controller's own Ethernet reaches it through the panel. There are two cabling modes:

- **Mode A, aux power**: a 0.15 m rear jumper connects **KVM/PoE → port 23**. Port 24 goes to the hub's BMC-side port, or to the LAN in a one-port layout. That single cable is the box's only network connection.
- **Mode B, PoE power**: KVM/PoE goes to an 802.3bt PSE, and port 24 goes to the hub's BMC-side port. The controller sits on the PoE switch's network and the server BMCs on the internal switch. The hub reaches both.

Rev 0 uses an **unmanaged** switch. A managed board could later replace the rear jumper with a VLAN and let the hub configure ports, but it costs more and draws more power.

## Switching sequence

This is unchanged from the original branch (`vga-switcher-16in` README, and `usb-switcher-16in/docs/WIRING.md` once committed), using the BCM numbers in [BMC-BOARD.md](BMC-BOARD.md):

1. Refuse to switch while writable virtual media is attached.
2. Release keys, drop USB_REQUEST and unbind the gadget.
3. Disable EN_OUT, then every EN_Bn. Wait 1 ms.
4. Write S0–S3 = n − 1. Wait 1 ms.
5. Enable the selected bank, then EN_OUT. Raise USB_REQUEST. Rebind the gadget once HOST_ABSENT reads low.

One lock covers both subsystems. The BMC board adds telemetry and fans to this sequence; it does not change it.
