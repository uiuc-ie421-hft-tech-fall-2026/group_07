# KVM16 BMC board: Rev A draft

One board serves both chassis. The 1U and 2U builds differ only by fitted parts: **F2 and J4 (the 12 V switch branch) are fitted on the 2U only** (`design.json` → `variants`). The circuit is described in [`../docs/BMC-BOARD.md`](../docs/BMC-BOARD.md).

Status: **DRAFT, NOT FABRICATION-QUALIFIED.** See "Open items" below.

## Files

| File | What it is |
| --- | --- |
| `design.json` | Source of truth: parts, pins, nets, footprints, placement, variants. Written by `tools/make_design.py` |
| `kvm16-bmc.kicad_sch`, `KVM16_BMC.kicad_sym` | Generated schematic and symbols (`tools/make_schematic.py`) |
| `footprints/KVM16_BMC.pretty` | Generated footprints (`tools/make_board.py`) |
| `kvm16-bmc.kicad_pcb` | Board with routing from `routing.json` (`tools/make_board.py`) |
| `kvm16-bmc-routing-base.kicad_pcb` | Same board, unrouted: the router's input |
| `routing.json` | Tracks and rivets imported from the autorouter (`tools/route.py import`) |
| `purchasing.csv` | Buy list per variant with manufacturer, MPN, supplier PN and price status (`tools/make_bom.py`) |
| `reports/` | ERC, DRC and shop-check results |

## Regenerating

The KiCad steps run in WSL with KiCad 9 (`pcbnew` Python module and `kicad-cli`). From this folder:

```
python3 tools/make_design.py
python3 tools/make_schematic.py
python3 tools/make_bom.py
python3 tools/route.py export          # writes kvm16-bmc.dsn from the unrouted board
freerouting -de kvm16-bmc.dsn -do kvm16-bmc.ses -mp 30 \
  --router.scoring.via_costs=400 --router.automatic_neckdown=false \
  --router.copper_to_edge_clearance_um=600
python3 tools/route.py import          # writes routing.json
python3 tools/make_board.py            # writes kvm16-bmc.kicad_pcb with the routing
kicad-cli sch erc --format json -o reports/erc.json kvm16-bmc.kicad_sch
kicad-cli pcb drc --schematic-parity --format json -o reports/drc.json kvm16-bmc.kicad_pcb
python3 tools/check_shop.py
```

Freerouting 2.5 drops the whole netlist if the DSN contains an `autoroute_settings` scope, so the rivet cost goes on the command line.

## Assembly convention (shop process)

The shop makes two copper layers with no plated holes, no mask and no silkscreen. Its rules are 0.30 mm track and clearance, rivets (0.9 mm drill, 1.4 mm land) as vias, and **at most 50 rivets**. To fit that process:

- **Every land is on B.Cu.** SMD parts are on the bottom. Through-hole bodies sit on top, and their leads pass through unplated holes and are soldered on the bottom.
- In KiCad a through-hole land is a `thru_hole` pad with *remove unused layers* on and *keep end layers* off. A rule area keeps F.Cu pour and tracks 0.3 mm clear of each hole, so the F.Cu ring is never flashed. `tools/check_shop.py` fails the board if any land would flash on F.Cu.
- F.Cu is the ground pour and the crossover layer. Each F.Cu route costs two rivets, so the router is told rivets are expensive.
- No rivet may sit under a component body (rule areas from each body outline).

## Sourcing

Mouser is the default supplier (`purchasing.csv` → `supplier_pn`). It is departed from only where another source is cheaper or Mouser does not stock the part:

| Part | Source | Why |
| --- | --- | --- |
| U1 Pololu D36V50F5 (#4091) | Pololu direct, $44.95 | Mouser does not list it |
| U6 INA219AIDR | Mouser listed; LCSC C138706 is about $0.73 against about $1.89 | Buy from LCSC if an LCSC order is being placed anyway |
| U2/U5 LM74700QDBVRQ1 | Mouser listed; LCSC C2941042 is about $0.56 | Price ladders disagree; check at order time |

Mouser part numbers follow Mouser's manufacturer prefixes (TI 595-, Diodes 621-, NXP 771-, Littelfuse 576-, Bourns 652-, Panasonic 667-, Yageo 603-, Molex 538-, Phoenix 651-, Würth 710-). Mouser's pages refuse automated fetches, so **every Mouser PN and price marked `check` must be confirmed in a cart before ordering**.

## Open items before fabrication

1. Resolve the raw-input sense paths through R4/R7 to J1 before connecting a Pi. Check isolation with Pi 3.3 V off and AUX or PoE present. U2/U5 pin numbers match the [TI DBV top view, p. 3](https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf).
2. Confirm the board thickness with the shop (1.6 mm assumed).
3. Confirm Mouser PNs and prices (`purchasing.csv`).
4. Print the board 1:1 and check every through-hole footprint against the real parts, especially the Pololu module and the Molex 47053 fan headers.
5. **Route the board.** See below.

## Current state and routing trials

The committed board is **placed but not routed** (`routing.json` is absent). On that board, ERC has 0 violations, schematic parity is clean, `check_shop.py` passes, and DRC reports only the 147 unrouted connections plus one isolated F.Cu pour fragment. Freerouting 2.5 trials on this placement:

| Trial | Unrouted | Rivets |
| --- | --- | --- |
| Default costs, GND routed, 1.8 mm lands | 16 | 129 |
| Rivet cost 150 / 400, 1.6 mm lands, 2.0 mm 12 V | 67 / 70 | about 115 |
| B.Cu GND kept as a plane, rivet cost 60 / 150 | 16 / 26 | about 90 |

None comes near the 50-rivet limit. With every land on B.Cu this is a single-sided board, and each crossing costs two rivets. The count is set by topology, not by router tuning. The next step is to plan the crossings before routing:

- Reassign Pi GPIOs and buffer channels so the Pi → buffer → harness order is planar. Both are free choices, within the rule that enables sit on boot-pull-down pins.
- Re-place the buffers beside the harness column, and run S0/S1 as buses alongside the VGA headers.
- Then route with GND as a B.Cu plane and stitch any ground islands to the F.Cu pour.
