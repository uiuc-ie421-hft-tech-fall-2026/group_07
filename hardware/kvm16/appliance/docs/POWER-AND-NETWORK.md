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
| 2U | 11.35 W (2.27 A) | 23.1 W | 26.3 W → **802.3bt** Class 5 minimum | bt Class 6 (51 W) | 12 V 4 A |

The largest 2U-specific allowance is the internal switch, allocated at **8 W at the 12 V input** for a non-PoE 16FE+2GE board plus conversion loss. Most of these load figures are planning allowances (Pi 4B 7.5 W, capture 1 W, converter 1 W, selectors 1.25 W, logic 0.6 W, fans). Replace them with INA219 readings at bring-up. An 802.3af PSE (12.95 W) is **not** enough even for the 1U.

The Class 6/4 A selections are retained as margin while the switch donor and the other loads remain unmeasured. They also preserve headroom for the all-gigabit procurement fallback if no suitable 16FE+2GE board can be sourced. They are not evidence that the final box needs that much power; the present calculated minimum is bt Class 5.

Rev 0 uses bought splitters. The planned 2U board-level path is a **Silvertel Ag5810** (802.3bt Type 4, 60 W, 12 V output) on a small commercially fabbed carrier with PoE magnetics. Gigabit pairs and PoE magnetics are outside what the shop's unmasked two-layer process should carry.

## Network: where the BMC ports live

The box is one node on a **BMC management network**. That network also holds every server's own IPMI/BMC port, plus the hub's BMC-side port: port B in the hub's two-port layout (`docs/HUB-NETWORK.md` on the software branches). It does not carry server production traffic; the servers keep separate high-bandwidth production NICs.

The management fabric's target port plan is **16FE+2GE**: sixteen 10/100 server-BMC downlinks and two gigabit ports for the controller and hub/uplink. The bandwidth analysis, isolation policy, sourcing constraints and all-gigabit fallback are in [BMC-SWITCH.md](BMC-SWITCH.md).

### 1U: external switch

```
server BMC ports 1..16 ─┐
hub port B (BMC side) ──┼── external switch
KVM16 1U  KVM/PoE ──────┘   (can also be the PoE source, 802.3at)
```

The KVM/PoE port, on the rear, is the box's only network cable. If the external switch supplies 802.3at PoE using standards-based detection, that one cable is also the box's only power cable. When the external switch exists only for this management fabric, use the same 16FE+2GE target and isolation rules as the internal 2U board; passive/always-on PoE is not acceptable. Here, unlike inside the 2U, a standards-based PoE-capable 16FE+2GE surveillance-class switch can be appropriate because its PoE supply is actually used to power the KVM16.

### 2U: switch in the back

The internal board's jacks come straight through the rear panel:

| Port | Use |
| --- | --- |
| FE1–FE16 | Server BMC ports. The port number matches VGA and USB lead numbers. |
| GE1 | KVM/controller jumper in mode A; otherwise spare/expansion |
| GE2 | Hub/uplink |

The exact silkscreen numbering depends on the donor board. Functionally, the server BMCs must land on the Fast-Ethernet downlinks and the controller/hub cables on the gigabit ports. There are no spare Fast-Ethernet downlinks in this strict 16+2 design; unlike the earlier 24-port allocation, a PDU or extra management-network device cannot be assumed to have its own downlink.

The switch's ports all face out, so the controller's own Ethernet reaches it through the panel. There are two cabling modes:

- **Mode A, aux power**: a 0.15 m rear jumper connects **KVM/PoE → GE1**. GE2 goes to the hub's BMC-side port, or to the LAN in a one-port layout. That single external cable is the box's only network connection.
- **Mode B, PoE power**: KVM/PoE goes to an 802.3bt PSE, and GE2 goes to the hub's BMC-side port. The controller sits on the PoE switch's network and the server BMCs on the internal switch. The hub reaches both.

Rev 0 targets an **unmanaged or lightly managed** switch. Management features are not needed for bandwidth; port isolation/protected ports or equivalent VLAN control is the valuable feature because the server BMCs need the hub/controller uplinks, not lateral access to one another.

## Switching sequence

This is unchanged from the original branch (`kvm16/vga-16in` README, and `kvm16/usb-16in/docs/WIRING.md` once committed), using the BCM numbers in [BMC-BOARD.md](BMC-BOARD.md):

1. Refuse to switch while writable virtual media is attached.
2. Release keys, drop USB_REQUEST and unbind the gadget.
3. Disable EN_OUT, then every EN_Bn. Wait 1 ms.
4. Write S0–S3 = n − 1. Wait 1 ms.
5. Enable the selected bank, then EN_OUT. Raise USB_REQUEST. Rebind the gadget once HOST_ABSENT reads low.

One lock covers both subsystems. The BMC board adds telemetry and fans to this sequence; it does not change it.
