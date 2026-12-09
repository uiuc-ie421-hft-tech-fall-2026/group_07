# Panel VGA sockets and harness

Candidate socket: **NorComp 180-015-203L001**, five pieces for four inputs and one output. This is a three-row high-density female HD15/DE-15 solder-cup connector, nickel shell, gold-flash contacts, with no supplied mounting hardware. The manufacturer specifies wire up to 24 AWG, 24.99 mm mounting centers and a 30.80 mm overall flange. Choose separate panel fixings and cable-retaining jackposts to match the panel thickness.

- [Manufacturer family](https://www.norcomp.net/series/180SC)
- [Exact ordering code and mechanical drawing](https://content.norcomp.net/rohspdfs/Connectors/18Y/180/180-YYY-20YLYY1.pdf)
- [Manufacturer panel-cutout drawing](https://content.norcomp.net/rohspdfs/Connectors/PanelCutOuts/Panel_Cutout_D-Sub-Single.pdf)
- [Mouser listing for the exact part](https://www.mouser.com/en/ProductDetail/NorComp/180-015-203L001?qs=%2Fuobf7CwY0kJ7mnPbWlKpQ%3D%3D)

Stock and price are not guaranteed. An ordinary two-row 15-pin D-sub is not compatible with VGA. The similar `180-015-213R001` used in the older PCB is a PCB-mount termination and is not this solder-cup part.

## Wiring

PCB J1–J4 correspond to inputs 1–4. J5 is the output. Land numbers follow VGA electrical pin identities, **not** a drawing of the socket face; the solder-cup view is mirrored relative to the mating face. Check the manufacturer's numbering and verify every connection with a meter before connecting a server. PCB land 16 is the shell connection; it is not a sixteenth VGA signal pin.

The final footprint distributes each input's lands around its switch pair to avoid copper crossovers. Input 1/2 and input 3/4 lands are interleaved. Every land is labeled with its full identity (for example `J2.13`) in `preview/assembly.svg`, and `harness-land-map.csv` gives exact coordinates. These are wire solder sites, not locations for an inline connector. J7's second ground land, J7.5, is below the other control lands.

| VGA contact | Signal | Harness treatment |
| --- | --- | --- |
| 1 and 6 | Red and return | Short 75-ohm miniature coax; core to 1, shield to 6 |
| 2 and 7 | Green and return | Short 75-ohm miniature coax; core to 2, shield to 7 |
| 3 and 8 | Blue and return | Short 75-ohm miniature coax; core to 3, shield to 8 |
| 5 and 10 | Ground / sync return | Connect corresponding ground lands |
| 12 and 15 | DDC SDA / SCL | Connect corresponding numbered lands |
| 13 and 14 | H / V sync | Connect corresponding numbered lands, with nearby ground returns |
| 9 on inputs | Server +5 V | Leave isolated and insulate; do not join source supplies |
| 9 on output | Local fused +5 V | Connect to output J5.9 only; converter remains separately powered |
| 4 and 11 | Reserved / unused | Leave unconnected |
| Shell | Shield | PCB land 16; if a metal panel is used, bond shell directly to that panel |

Keep the internal harness as short as practical, retain RGB shielding to near the solder joints, and provide strain relief independent of the copper lands. The external server cables are expected to be approximately 1–2 m. Extra RF shielding hardware is not assumed for the user's test environment; ordinary return-path continuity and local bypass capacitors remain necessary.

The PCB uses bare copper without solder mask. Insulate exposed wire ends and avoid solder bridging to adjacent copper pours. Supply the numbered assembly drawing with the board; no printed PCB silkscreen is available.

## Harness materials allowance

| Item | Quantity | Selection status |
| --- | ---: | --- |
| NorComp 180-015-203L001 female HD15 socket | 5 | Manufacturer drawing checked; not purchased or fitted |
| RGB 75-ohm miniature coax sections | 15 | Cut lengths and exact cable depend on panel-to-board placement |
| Other signal/ground wires and insulation | 5 harness sets | Match solder-cup wire capacity; verify pinout individually |
| Panel mounting and cable-retention hardware | 5 sets | Select after panel thickness is known |
| Strain relief | 5 sets | Must prevent cable force lifting PCB solder lands |

The PCB BOM's `CUSTOM-PANEL-HD15-HARNESS-TBD` entries represent these assemblies, not additional PCB-mounted sockets. `WIRE-SOLDER-PADS` for J6/J7 identifies features of the PCB, not components to purchase.
