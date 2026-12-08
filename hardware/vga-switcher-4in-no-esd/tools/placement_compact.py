"""Optional placement trial with individually positioned panel-harness lands.

Call ``apply_compact_placement(parts)`` after constructing the circuit and before
writing design.json. This changes coordinates, footprints and assembly notes only;
electrical pin numbers and nets remain unchanged. The board writer must honor
``distributed_lands`` by drawing separate courtyards around individual lands.

This is a placement experiment, not a routed/fabrication-qualified design.
"""


def apply_compact_placement(parts_or_design):
    parts = (parts_or_design["parts"] if isinstance(parts_or_design, dict)
             else parts_or_design)
    by_ref = {part["ref"]: part for part in parts}

    # The two first-stage ICs in each pair share a compact, symmetric fanout.
    positions = {
        "U1": (45, 35), "U2": (45, 65),
        "U3": (45, 110), "U4": (45, 140),
        "U5": (112, 60), "U6": (112, 105),
    }
    for ref, (x, y) in positions.items():
        by_ref[ref].update(x=x, y=y, rotation=0)
        cap = by_ref["C" + ref[1:]]
        cap.update(x=x, y=y - 8, rotation=0)

    def harness(ref, anchor, absolute_lands):
        part = by_ref[ref]
        part.update(x=anchor[0], y=anchor[1], rotation=0,
                    distributed_lands=True,
                    footprint="VGA_Switch4:DistributedHarness_" + ref + "_16Lands",
                    body=[-1, -1, 1, 1])
        assert set(absolute_lands) == set(range(1, 17))
        # Wide lands suit a wire laid horizontally; 4.4 mm minimum row pitch
        # leaves comfortable bare-copper solder access between neighboring wires.
        for pad in part["pads"]:
            x, y = absolute_lands[int(pad["num"])]
            pad.update(x=x - anchor[0], y=y - anchor[1], w=2.8, h=1.6)
        part["assembly_note"] = (
            "Distributed panel-harness solder lands: use the coordinate/pin map; "
            "there is no connector-shaped pin sequence. Strain-relieve the "
            "harness to the enclosure before it branches onto these lands. "
            "RGB return lands remain beside their respective signal lands. "
            "Pin 16 is shell/drain; bond panel shells directly to chassis. "
            "Unused 4/11 and input 9 are isolated parking lands, not wires to join.")

    # Inputs enter both sides of each IC. The left-side order is R1,R2,G1,G2;
    # the right-side order is HS1,HS2,B1,B2. The auxiliary IC uses VS,SCL,SDA.
    # Each side preserves the actual SOIC pin order, avoiding harness crossovers.
    for pair, (rgb_y, aux_y) in enumerate(((35, 65), (110, 140))):
        for source in range(2):
            port = pair * 2 + source + 1
            upper = -9 + source * 4.4
            lower = 4.6 + source * 4.4
            lands = {
                1: (22, rgb_y + upper),       # R
                2: (22, rgb_y + lower),       # G
                3: (68, rgb_y + lower),       # B
                13: (68, rgb_y + upper),      # HS
                14: (22, aux_y + upper),      # VS
                15: (22, aux_y + lower),      # SCL
                12: (68, aux_y + lower),      # SDA
                6: (16, rgb_y + upper),       # R return
                7: (16, rgb_y + lower),       # G return
                8: (74, rgb_y + lower),       # B return
                10: (74, rgb_y + upper),      # sync return
                5: (16, aux_y + upper),       # general return
                16: (74, aux_y + lower),      # shell/drain
                4: (9, rgb_y + upper),        # unused parking lands
                9: (9, rgb_y + lower),
                11: (9, aux_y + upper),
            }
            harness("J" + str(port), (45, (rgb_y + aux_y) / 2), lands)
            for offset, signal_pin in enumerate((1, 2, 3, 13, 14, 15, 12)):
                diode = by_ref["D" + str((port - 1) * 7 + offset + 1)]
                wire_x, wire_y = lands[signal_pin]
                # Pin 1 is on the horizontal signal route; pin 2 points upward
                # into local ground copper rather than obstructing that route.
                diode.update(x=29 if wire_x == 22 else 61,
                             y=wire_y - .4, rotation=90)

    # Final outputs can escape down the open center of each SOIC body.
    # Left-bank R/VS use an inner route; lower G/SCL use the outside route.
    # Right-bank HS uses an inner route and B/SDA the outside route.
    out_lands = {
        2: (104, 74), 1: (109, 74), 13: (114, 74), 3: (119, 74),
        7: (104, 79), 6: (109, 79), 5: (114, 79), 8: (119, 79),
        10: (124, 74), 16: (129, 74), 9: (130, 84),
        15: (104, 119), 14: (109, 119), 12: (119, 119),
        4: (130, 116), 11: (130, 122),
    }
    harness("J5", (117, 96), out_lands)
    for offset, signal_pin in enumerate((1, 2, 3, 13, 14, 15, 12)):
        diode = by_ref["D" + str(29 + offset)]
        x, y = out_lands[signal_pin]
        # A vertical signal route meets pin 1, while the ground pad sits beside it.
        diode.update(x=x + .4, y=y - 4, rotation=0)

    # Put these protection-device returns on the open side of the signal
    # corridor. Their signal-pad centers stay fixed, so the signal routing
    # remains unchanged while the ground pin can reach the surrounding pour.
    for ref in ('D29','D33'):
        diode=by_ref[ref]
        diode.update(x=diode['x']-.8,rotation=180)
    by_ref['D32'].update(x=117,y=76.8,rotation=270)
    # Separate the second control ground land from the selector-trace corridor.
    control=by_ref['J7']
    control['distributed_lands']=True
    control['footprint']='VGA_Switch4:ControlHarness_6Lands'
    control['body']=[-9,-1.5,9,7.5]
    next(p for p in control['pads'] if p['num']=='5')['y']=6

    return parts_or_design


# Small alias for callers that import a placement function by convention.
apply = apply_compact_placement
