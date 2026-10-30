"""KiCad 9 native zone fill, DSN export, SES import and routing extraction."""
import json,sys
from pathlib import Path
import pcbnew as k
ROOT=Path(__file__).resolve().parents[1]
mode=sys.argv[1] if len(sys.argv)>1 else 'fill'
board=k.LoadBoard(str(ROOT/('vga3-routing-base.kicad_pcb' if mode in ['export','import'] else 'vga3.kicad_pcb')))
if mode=='export':
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones())
    # Preserve the authored board; the stripped routing input is a separate file.
    k.SaveBoard(str(ROOT/'vga3-routing-base.kicad_pcb'),board)
    if not k.ExportSpecctraDSN(board,str(ROOT/'vga3.dsn')):raise RuntimeError('DSN export failed')
elif mode=='import':
    if not k.ImportSpecctraSES(board,str(ROOT/'vga3.ses')):raise RuntimeError('SES import failed')
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones())
    k.SaveBoard(str(ROOT/'vga3.kicad_pcb'),board)
    tracks=[];vias=[]
    for t in board.GetTracks():
        if isinstance(t,k.PCB_VIA):
            pos=t.GetPosition();vias.append(dict(net=t.GetNetname().lstrip('/'),x=k.ToMM(pos.x),y=k.ToMM(pos.y),size=k.ToMM(t.GetWidth(k.F_Cu)),drill=k.ToMM(t.GetDrillValue())))
        else:
            a,b=t.GetStart(),t.GetEnd();tracks.append(dict(net=t.GetNetname().lstrip('/'),x1=k.ToMM(a.x),y1=k.ToMM(a.y),x2=k.ToMM(b.x),y2=k.ToMM(b.y),width=k.ToMM(t.GetWidth()),layer=board.GetLayerName(t.GetLayer())))
    (ROOT/'routing.json').write_text(json.dumps(dict(router='freerouting 2.5.0 + KiCad 9.0.8',tracks=tracks,vias=vias),separators=(',',':'))+'\n')
else:
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones());k.SaveBoard(str(ROOT/'vga3.kicad_pcb'),board)
print(mode,'done;',len(list(board.GetFootprints())),'footprints;',len(list(board.GetTracks())),'tracks/vias')
