# BMC switch fabric

**Design decision, 2026-12-18 — a requirements decision, not a selected part or hardware verification.** The KVM16 management fabric is not a server data network. Server production traffic uses separate high-bandwidth NICs. This fabric connects only the servers' dedicated IPMI/BMC ports, the management hub's BMC-side interface, and — in some cabling modes — the KVM16 controller.

## Logical port plan

| Port | Link | Use |
| --- | --- | --- |
| FE1–FE16 | 10/100 Mb/s | Server dedicated BMC ports; the number matches the VGA input and USB lead number |
| GE1 | 10/100/1000 Mb/s | Controller jumper in 2U mode A; otherwise spare/expansion |
| GE2 | 10/100/1000 Mb/s | Hub/uplink |

Sixteen server ports plus controller/uplink connectivity means an **18-port logical fabric**. Procurement shorthand is **16FE+2GE**. A product sold simply as a "16-port switch" is insufficient: even one shared uplink consumes a port, and the integrated 2U mode-A cabling needs both the controller and hub/uplink ports. Do not connect GE1 and GE2 to the same network as a passive parallel pair; use the second gigabit port only as a spare, a separate segment, or a proper aggregated link when both ends support it.

## Performance envelope

The 100 Mb/s access ports do not affect server application traffic because that traffic never uses this fabric. They affect only management-plane work:

| Traffic | Expected effect |
| --- | --- |
| Power control, sensors, Redfish/IPMI, inventory, serial-over-LAN | Negligible bandwidth; no practical change |
| BIOS/text and ordinary incremental iKVM updates | Normally fine at 100 Mb/s |
| High-resolution or rapidly changing iKVM video | Lower peak frame rate and slower large repaints than gigabit |
| BMC virtual-media/ISO streaming | Main noticeable limit: 100 Mb/s has a 12.5 MB/s theoretical maximum before protocol overhead; real transfers are lower |

There is no measured ATEN bitrate in this repository yet, so treat bitrate examples as planning arithmetic rather than verification. One raw 1024 × 768 RGB555 frame is about 12.6 megabits: serialization alone is about 126 ms at 100 Mb/s versus 12.6 ms at 1 Gb/s. ATEN normally sends changed blocks and may use compressed encodings, so this is not a typical sustained rate. It does explain why first paint, resolution changes and full-screen animation can feel different while text and incremental updates do not.

The BMC-only aggregate math is favorable. Sixteen 100 Mb/s downlinks can offer at most 1.6 Gb/s in each direction, while one gigabit hub uplink carries 1.0 Gb/s in each direction: only **1.6:1 worst-case oversubscription** from the BMC downlinks. This is not the whole uplink budget in 1U or 2U mode A, where the same physical uplink can also carry the KVM16 controller's user/video traffic; size that uplink with controller headroom as well. In 2U mode B the controller uses the external PoE network, so the internal switch's GE2 uplink carries only the BMC fabric.

All-gigabit downlinks behind the same 1 Gb/s hub uplink would raise the nominal BMC ratio to 16:1 without increasing total hub-bound capacity; they would mainly improve single-BMC bursts. A USB 2.0 Ethernet adapter on the hub's management side would be a larger practical bottleneck than the switch uplink, so the hub-side port should be native gigabit or USB 3 where possible.

Supermicro documents the X8/X9 dedicated IPMI LAN as 100 Mb/s maximum; for those machines the switch adds no restriction. X10-generation dedicated-port capability is model/PHY-specific and is not treated as verified here. Newer BMCs may link faster, but the management workloads above rarely need that peak except during virtual-media streaming.

## Procurement and integration rules

Exact non-PoE 16FE+2GE boards are not common retail donor parts. Industrial boards with the right port mix and 12–48 V input exist but cost much more than commodity desktop switches; inexpensive surveillance boards with this port mix usually add an unwanted high-voltage PoE subsystem; commodity all-gigabit boards are easier to source and can even be cheaper, though representative models consume more power. No donor is selected yet, and the power/cost tradeoff remains candidate-specific. Compare candidates on measured/input power, cost, availability, isolation support, jack layout and supply voltage before committing the chassis cut-out.

1. **Architecture:** non-blocking 16FE+2GE, fanless, unmanaged or lightly managed. The two gigabit ports are for the controller and hub/uplink, not for server BMCs.
2. **Power:** planning allowance is **8 W at the 12 V input** for the switch plus its rail conversion. This is an allocation, not a measurement; replace it with INA219 readings at bring-up. A 12–48 V DC board avoids a custom converter. Otherwise measure the donor board's internal rail before selecting SW_DCDC.
3. **Port isolation:** server BMCs need to reach the hub/controller uplinks, not each other. Select a board with protected-port, port-isolation or private/asymmetric VLAN control sufficient to enforce that topology, and verify that both gigabit ports are uplink/promiscuous ports in that mode. If a rev-0 donor lacks it, record that as a security limitation instead of silently accepting lateral BMC-to-BMC connectivity.
4. **No powered BMC ports:** server BMC ports do not need PoE. For the internal 2U board, prefer non-PoE. Passive/always-on PoE is disqualifying everywhere. A standards-based PoE surveillance board is not an automatic substitute for the internal board: its high-voltage PSE supply can erase the cost and thermal benefit even if it never powers a non-PD BMC. The 1U's external switch may deliberately use standards-compliant PoE to power the KVM16 controller port; that is different from feeding power toward server BMCs.
5. **Mechanical:** measure the real board, jack positions, mounting holes and height before cutting metal. The 220 × 140 mm floor allocation and 194 × 30 mm rear window in `design.json` are placeholders, not evidence that a particular donor fits.
6. **Custom switch PCB:** out of scope for the shop-built carrier. Suitable 16FE+2GE switch silicon is a fine-pitch multilayer high-speed design with Ethernet magnetics; it belongs on a bought module, consistent with the carrier rule that the shop board carries no high-speed signals.

## Fallback

If no suitable non-PoE 16FE+2GE donor can be sourced, an all-gigabit 16+2 or 24-port board remains functionally compatible because gigabit copper PHYs negotiate 10/100 with older BMCs. That fallback can lose much of the expected power/thermal benefit, and its extra per-port burst capacity still does not increase aggregate traffic behind a 1 Gb/s hub connection. Make that substitution only after comparing measured power, cost, availability and isolation support; it is a procurement fallback, not a performance requirement.
