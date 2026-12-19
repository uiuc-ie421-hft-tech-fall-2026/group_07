# KVM16 BMC appliance: 1U and 2U

A rack box that is the BMC, or the IP-KVM fallback, for **sixteen servers**. Sixteen VGA inputs go into the 16:1 module tree from [`kvm16/vga-16in`](../vga-16in/README.md). Sixteen captive USB leads come out of the 1-of-16 selector in `kvm16/usb-16in` (in progress). One controller handles both: a Pi 4B with VGA→HDMI→CSI capture, plus a new **BMC board**. The box runs from **aux 12 V or PoE** and joins a **BMC network** where every server's own IPMI/BMC port also lives.

- **1U**: one KVM/PoE cable to an external switch that holds all the BMC ports. Every cable lands on the rear: KVM/PoE and AUX DC are stacked in one column beside the 16 VGA sockets.
- **2U**: the switch is **built into the back**. A 16FE+2GE board (sixteen 10/100 BMC downlinks plus two gigabit ports) on a rear shelf takes the 16 server BMC cables directly, next to the 16 VGA inputs and the USB leads.

**Status: prototype.** The [Rev A carrier](pcb/README.md) has a schematic and a placed PCB with 147 connections still unrouted. Both chassis variants have [waterjet flats](cut/waterjet/). Enclosure checks use allocated component sizes. Release requires routing, power-sequencing verification and physical fit checks.

![Power and network](preview/system.svg)

## Documents

- [BMC board](docs/BMC-BOARD.md): connectors, power path (ideal-diode OR of aux and PoE, 5 V / 5.5 A rail), control buffers, GPIO map, fans, sensors, bring-up order.
- [Power and network](docs/POWER-AND-NETWORK.md): the power budget per variant, PoE class, and the 1U and 2U BMC-network cabling modes.
- [BMC switch fabric](docs/BMC-SWITCH.md): the 16FE+2GE port plan, bandwidth envelope, isolation and procurement rules.
- [Chassis](docs/CHASSIS.md): the 1U and 2U layouts, built from 1/32 in steel on the waterjet with 3/4 in angle rack ears, and the checks to do before cutting.
- [BOM](bom.csv): selected parts, parts to source, and allowances for both variants.
- `design.json`: the single source for chassis sizes, panel features, floor envelopes, loads and the GPIO map.

| | |
| --- | --- |
| ![1U rear](preview/1u-rear-panel.svg) | ![2U rear](preview/2u-rear-panel.svg) |
| ![1U floor](preview/1u-floor.svg) | ![2U upper deck](preview/2u-upper-deck.svg) |

## Reproduce

```text
python tools/build.py        # checks + reports/checks.json, reports/panel-features.csv, preview/*.svg
python tools/test_build.py   # each injected mistake must fail a check
```

The checks cover the following:
- **Panels**: every cut-out lies inside the panel field, with webs of 2 mm or more, and mating plugs neither clash nor overhang the chassis.
- **3D fit**: every floor, shelf and panel-body envelope is checked pairwise in 3D, along with lid clearance.
- **Rack**: width, rail opening, ear-slot position on the angle, and height per U.
- **Power**: power budget per source and variant, 5 V current, and the Pi's header feed.
- **GPIO**: one net per pin, agreement with the physical header, carrier J1 netlist and both selector harness pinouts, hardware PWM for the fans, and boot-safe pull-downs on every enable.

## Decisions to review

1. **Pi 4B stays the controller.** It is what the USB selector and its gadget wiring were designed around, it has hardware video encode, and it takes 5 V through the header while USB-C is the gadget port. A CM4 carrier is the later path, but it needs a commercial fab, not the shop.
2. **The BMC board carries no high-speed signals**, and targets the shop’s two-layer process. Gigabit, USB and CSI stay on the Pi and on bought modules.
3. **S2/S3 use BCM23/24.** BCM12/13 supply fan PWM. The [selector wiring guide](../usb-16in/docs/WIRING.md#control-j18) covers the J8 harness.
4. **2U targets a 16FE+2GE switch with port isolation.** Sixteen 10/100 ports are enough for the server BMC management fabric; the two gigabit ports keep the controller and hub/uplink off that bottleneck. In mode A the controller joins the internal switch through the GE1 rear jumper; in mode B it uses the external PoE network instead.
5. **Depth is 590 mm**, driven by the USB selector's provisional 170 × 160 mm outline. A USB board routed to fit one 135 × 145 mm module slot would cut roughly 170 mm off.

## Next steps

1. Measure the plugs, keystone patch, splitters, capture chain and a candidate 16FE+2GE board, then update `design.json`.
2. Resolve source-sense isolation and route the carrier within the 50-rivet shop limit.
3. Verify the generated flats against measured panel hardware before cutting.
4. Software: a BMC-board service for the INA219, LM75B, fans and source-present pins, reporting to the hub.
