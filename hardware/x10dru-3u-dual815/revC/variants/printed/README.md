# Rev C, printed build option

The same chassis as `revC/` with two assemblies printed instead of cut, folded and drilled, wherever that makes assembly easier. Everything in this folder is generated:

```bash
python build_all.py --variant printed
```

Do not edit the outputs here by hand. The metal build (`python build_all.py`) is still the default and writes to `revC/`. The fit-test kit (`revC/fit-test/`) is the same for both, so only the metal build regenerates it.

| | Metal (default) | Printed option |
|---|---|---|
| PSU bay | S13 divider, S18 right guide and S14 cage top (3 waterjet parts, 8 tongues folded over), 4 printed P05 skids, J10 screws with washers and nuts | **P07_PSU_cage**: one PA612-CF print with the skids built in. Pegs drop into the same floor holes, and 2 × M3 × 5 go through the right skin into nuts dropped into the cage |
| Control bracket | A10 angle, sawn, with the control holes drilled through the band and bracket together; 6 LED panel clips | **P08_control_bracket**: holes printed to the band's waterjet positions (nothing to drill); the LEDs press in from behind, no clips |
| Card clamps | P06, PETG-GF; P09 LP clamp-duct (Rev C.5), PA612-CF | P06 in PA612-CF as well, so every print uses one filament |

The numbers for both builds are in `reports/fabrication_ops.csv` here and in `revC/reports/`; the README in `revC/` compares them.

## What stays metal, and why

Everything else: the shell, floor, lid, angle frame, dividers, fan wall and backplane clips. They are larger than the 256 mm bed (each would be 2–6 tiles screwed together), carry about 11 kg of drives and keep the backplanes square to them. They are also the earth bond and the fire enclosure around about 1.5 kW of PSUs. The backplane clips sit in a 2.8 mm gap between the boards, too tight for a printed tongue. PA612-CF is about 5 GPa: roughly 1/14 the stiffness of aluminium and 1/40 that of steel.

## Printing (PA612-CF, e.g. ELEGOO PA612-CF)

Use the spool's own settings where they differ. Typical for PA612-CF:

- **Hardened-steel nozzle**, 0.4 mm or larger (the Centauri Carbon 2's stock nozzle is hardened, 350 °C).
- **Dry the spool first** (typically 70–80 °C for 6–8 h). Wet nylon strings, bubbles and comes out weak. Print from a dry box.
- Nozzle about 260–290 °C. Bed 40–50 °C with glue stick on PEI; Polymaker says don't exceed 50 °C for its PA612-CF. Part fan low or off. Door closed.
- **Do not anneal.** Annealing shrinks the part and its holes. As printed, the heat margin is already more than 50 °C (`print_heat_margin_*` in `reports/checks.json`).
- Fumes: far below ABS, and PA612 isn't made from caprolactam (the fume nylon 6 is known for). The printer's HEPA plus carbon filter is enough; replace the carbon every few months if you print a lot of nylon.

| Part | Qty | How to print | Mass (est.) |
|---|---|---|---|
| `P07_PSU_cage` | 1 | **standing on its rear end**, tunnels vertical (as exported). Every face is a wall, so no supports; the nut slots and screw holes are short bridges. 0.2 mm layers, 4 walls, 30 % infill; brim recommended (187 mm tall on a 158 × 46 mm footprint) | see `reports/checks.json` → printed |
| `P08_control_bracket` | 1 | front face down (as exported), 0.2 mm layers, 100 % infill | |
| `P06_card_clamp_FH` | 2 | panel face down, nut pockets up, 100 % infill | |
| `P09_LP_clamp_duct` | 1 | standing on the clamp bar's panel face (as exported), 168 mm tall; the walls stand up, the chimney ramp is a 45° overhang, no supports. 0.2 mm layers, 3 walls, 100 % infill in the bar (BUILD.md §1) | |

Check before fitting: each PSU slides through its tunnel with a little side play (0.4 mm design clearance a side). An M3 nut drops to the bottom of each slot and lines up with its hole. A 3 mm LED pushes into each LED hole until its collar stops it. If the LED is loose, add a drop of glue; if it won't go in, open the hole with a 3.0 mm drill.

## Assembly (differences from `revC/BUILD.md` §5)

- **Step 6, control bracket:** press the six LEDs into P08 from behind first, legs out, then put the bracket behind the band. Push the buttons and USB connectors through both and tighten their nuts. Nothing is drilled.
- **Step 8, PSU bay:** one part instead of four steps.
  1. Drop a plain M3 nut into each of the two slots on top of the cage's right-hand block. It falls to the V at the bottom of the slot and centres on its hole.
  2. Lower the cage in, right side against the skin, until its eight pegs drop into the old skid holes in the floor.
  3. Drive the two M3 × 5 button screws through the right skin into the nuts (J10). No washer, and no wrench inside.
- **Step 9, rear panel:** as metal. The cage's rear face sits against the panel, which takes the load when a PSU is pulled out.

## Two things to check on this option

1. **PSU earth.** The metal cage touched both PSU cases and was bonded to the skin (with an internal-tooth washer on a J10 screw). The printed cage does not conduct. The PSUs then reach chassis earth only through the board: its card-edge ground, mounting holes and standoffs. **With the mains unplugged, meter each PSU case to bare chassis metal: it must read under 0.1 Ω.** If it doesn't, run a strip of conductive-adhesive copper tape inside the cage roof, where the PSU tops slide against it, out to a ring lug under a J10 screw head.
2. **PSU latch (M11, HOLD).** On the metal S14 the latch slot is marked from a real PSU and cut on the bench. The printed cage has the same open item: once M11 is measured, put the slot in the model, or cut it in the printed cage with a drill and knife (PA612 cuts cleanly).

The printed parts' checks (`psu_cage_*`, `control_led_reaches_band_face`, `print_heat_margin_*`) run in this build only. `test_build_all.py` injects two printed-option faults to make sure they catch mistakes.
