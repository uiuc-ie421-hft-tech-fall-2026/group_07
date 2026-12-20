"""Check the routed board against the shop process (run in the KiCad Python environment).

  python3 tools/check_shop.py [board.kicad_pcb]

Shop process: two copper layers, no plated holes, no mask or silk,
>= 0.30 mm track and clearance, rivets (0.9 mm drill, 1.4 mm land) as the only vias,
at most 50 rivets. Board convention (see make_design.py): every land is on B.Cu.

Checks:
  * every SMD pad is on B.Cu (its footprint is on the bottom);
  * every through-hole pad is an unplated-hole land: KiCad keeps a through-hole
    pad on *.Cu, so it must remove unused layers with keep_end_layers off, and
    nothing on F.Cu may connect to it (no F.Cu track end within its land, no F.Cu
    zone joining pads), so its F.Cu ring is never flashed;
  * tracks are >= 0.30 mm wide and on F.Cu/B.Cu;
  * vias are exactly the rivet padstack, through, and there are <= 50;
  * no copper on mask or silk layers is required (none is emitted).
Exit status 1 on any failure.
"""
import sys
from pathlib import Path

import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]
MAX_RIVETS = 50
TRACK_MIN = 0.30


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "kvm16-bmc.kicad_pcb"
    board = k.LoadBoard(str(path))
    fails = []
    mm = k.ToMM

    if board.GetCopperLayerCount() != 2:
        fails.append(f"copper layers = {board.GetCopperLayerCount()}, want 2")

    tht_pads = []
    for f in board.GetFootprints():
        ref = f.GetReference()
        for pad in f.Pads():
            attr = pad.GetAttribute()
            name = f"{ref}.{pad.GetNumber() or 'hole'}"
            if attr == k.PAD_ATTRIB_SMD:
                if pad.IsOnLayer(k.F_Cu) or not pad.IsOnLayer(k.B_Cu):
                    fails.append(f"{name}: SMD land not on B.Cu only")
            elif attr == k.PAD_ATTRIB_PTH:
                tht_pads.append(pad)
                if not pad.GetRemoveUnconnected() or pad.GetKeepTopBottom():
                    fails.append(f"{name}: unplated land must remove unused layers (keep_end_layers off)")
                if pad.FlashLayer(k.F_Cu):
                    fails.append(f"{name}: F.Cu ring would be flashed (something joins it on F.Cu)")
                if mm(pad.GetDrillSize().x) < 0.8:
                    fails.append(f"{name}: drill {mm(pad.GetDrillSize().x):.2f} mm < 0.8 mm")
            elif attr == k.PAD_ATTRIB_NPTH:
                if pad.IsOnCopperLayer() and (pad.FlashLayer(k.F_Cu) or pad.FlashLayer(k.B_Cu)):
                    fails.append(f"{name}: mounting hole has copper")
            else:
                fails.append(f"{name}: unsupported pad attribute {attr}")

    rivets = 0
    for t in board.GetTracks():
        if isinstance(t, k.PCB_VIA):
            rivets += 1
            if t.GetViaType() != k.VIATYPE_THROUGH:
                fails.append(f"via at {mm(t.GetPosition().x):.2f},{mm(t.GetPosition().y):.2f}: not through")
            if abs(mm(t.GetDrillValue()) - 0.9) > 1e-3 or abs(mm(t.GetWidth(k.F_Cu)) - 1.4) > 1e-3:
                fails.append(f"via at {mm(t.GetPosition().x):.2f},{mm(t.GetPosition().y):.2f}: "
                             f"{mm(t.GetWidth(k.F_Cu)):.2f}/{mm(t.GetDrillValue()):.2f}, want rivet 1.40/0.90")
            continue
        if t.GetLayer() not in (k.F_Cu, k.B_Cu):
            fails.append(f"track on {board.GetLayerName(t.GetLayer())}")
        if mm(t.GetWidth()) < TRACK_MIN - 1e-6:
            fails.append(f"track {t.GetNetname()} width {mm(t.GetWidth()):.3f} < {TRACK_MIN}")
        if t.GetLayer() == k.F_Cu:
            for pad in tht_pads:
                r = mm(pad.GetSizeX()) / 2
                for end in (t.GetStart(), t.GetEnd()):
                    if mm((end - pad.GetPosition()).EuclideanNorm()) < r:
                        fails.append(f"F.Cu track ends on unplated land {pad.GetParentFootprint().GetReference()}"
                                     f".{pad.GetNumber()}")
    if rivets > MAX_RIVETS:
        fails.append(f"{rivets} rivets > {MAX_RIVETS}")

    for z in board.Zones():
        if z.GetIsRuleArea():
            continue
        if z.IsOnLayer(k.F_Cu) and z.GetPadConnection() != k.ZONE_CONNECTION_NONE:
            fails.append("F.Cu pour may join pads")

    print(f"{path.name}: {len(tht_pads)} unplated lands, {rivets} rivets (limit {MAX_RIVETS}), "
          f"{len(fails)} failure(s)")
    for f in fails[:40]:
        print("  FAIL", f)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
