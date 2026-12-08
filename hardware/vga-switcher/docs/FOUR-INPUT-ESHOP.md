# Four-input revision: accepted direction

Updated 2026-10-30. The user selected four inputs in place of the proposed five-input circuit and accepts panel-mounted VGA sockets. The existing three-input revision A remains a separate four-layer prototype, not a shop-compatible design.

## Circuit and fabrication target

- Four VGA sources to one standard VGA output feeding the existing external converter/capture chain.
- Balanced tree: inputs 1/2 feed one node, inputs 3/4 another, and their outputs feed the final node. Two TS3V340 SOIC-16 ICs per node switch RGB, H/V sync and DDC; six ICs total, two stages on every selected path.
- Two selector GPIOs plus the existing active-high enable interface; disable before changing source.
- Illinois E-shop two-layer, no mask, no silkscreen, unplated-hole process, with 0.30 mm minimum trace/spacing and at most 50 specified copper rivets. Exact rivet dimensions are recorded in [the feasibility assessment](FIVE-INPUT-ESHOP.md).
- Panel sockets connect through short shielded harnesses to accessible PCB wire-solder lands. These lands avoid assuming that component holes are plated or consuming a rivet for every connector pin.
- Board thickness and maximum dimensions are unknown. Placement dimensions and material assumptions remain provisional; no controlled-impedance or fabrication-ready claim until those inputs are confirmed.

## Environment and interference

The user expects approximately 1–2 m VGA cables. The test environment does not reproduce the originally discussed dense-server RF environment, and the user requested that additional RF provisions not dominate this prototype.

Retain ordinary analog-video precautions: short internal RGB runs, shield/return continuity, minimal unshielded harness length, continuous nearby PCB ground where possible, local supply bypassing and separation from switching-power or fast control wiring. VGA RGB is analog and remains susceptible to visible noise and source-to-source crosstalk; low-resolution boot screens do not eliminate these effects. No extra RF shielding hardware or enclosure requirement is being added by assumption.

## Connector search

Search for **HD15 / DE-15 high-density female solder-cup**, not ordinary two-row DB15. NorComp's [180-series solder-cup family](https://www.norcomp.net/series/180SC) includes the female `180-015-203Lyy1` variants. `180-015-203L001` is a candidate with separate mounting hardware; confirm the exact manufacturer drawing, panel fit, solder-cup wire capacity and distributor availability before purchase. This is a selection candidate, not a purchased or fitted component.

## Status

Four-input circuit/schematic and a two-layer routing trial are in development under `hardware/vga-switcher-4in-eshop/`. The earlier five-input assessment is retained as design history and as the source of the supplied shop constraints. Neither document establishes a completed four-input layout, a rivet count, or measured VGA performance.
