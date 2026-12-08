"""Native KiCad fill/export/import for the separate two-layer routing trial."""
import json
import re
import subprocess
import sys
from pathlib import Path
import pcbnew as k

ROOT=Path(__file__).resolve().parents[1]
mode=sys.argv[1]
if mode=='export':
    # Always start a new route from the current placement, never from old copper.
    subprocess.run([sys.executable,str(ROOT/'tools/make_board.py')]+([] if '--resume' in sys.argv else ['--routing-base']),check=True)
    if '--resume' in sys.argv:
        import shutil
        shutil.copyfile(ROOT/'vga4.kicad_pcb',ROOT/'vga4-routing-base.kicad_pcb')
path=ROOT/('vga4-routing-base.kicad_pcb' if mode in ('import','export') else 'vga4.kicad_pcb')
board=k.LoadBoard(str(path))
if mode=='export':
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones())
    k.SaveBoard(str(ROOT/'vga4-routing-base.kicad_pcb'),board)
    assert k.ExportSpecctraDSN(board,str(ROOT/'vga4.dsn'))
    dsn=(ROOT/'vga4.dsn').read_text()
    # KiCad's exporter inserts a relaxed SMD-pad override: replace it explicitly.
    dsn=dsn.replace('(clearance 75 (type smd_smd))','(clearance 300 (type smd_smd))')
    dsn=dsn.replace('(clearance 50 (type smd_smd))','(clearance 300 (type smd_smd))')
    # pcbnew.LoadBoard does not load JSON project netclasses in this environment.
    dsn=dsn.replace('(width 200)','(width 300)').replace('(clearance 200)','(clearance 300)')
    dsn=dsn.replace('(via "Via[0-1]_600:300_um" "Via[0-1]_1400:900_um")','(via "Via[0-1]_1400:900_um")')
    dsn=dsn.replace('(use_via "Via[0-1]_600:300_um")','(use_via "Via[0-1]_1400:900_um")')
    # With no seed vias the exporter emits only a 600/300 padstack. Replace
    # its physical geometry too, not just the routing rule's name.
    dsn=dsn.replace('Via[0-1]_600:300_um','Via[0-1]_1400:900_um')
    dsn=dsn.replace('(shape (circle F.Cu 600))','(shape (circle F.Cu 1400))')
    dsn=dsn.replace('(shape (circle B.Cu 600))','(shape (circle B.Cu 1400))')
    if '--defer-ground' in sys.argv:
        # Unfilled outlines are not proof of ground connectivity. Route signal
        # copper first; native refill and DRC must subsequently verify ground.
        dsn=re.sub(r'^    \(plane .*\n','',dsn,flags=re.M)
        dsn=dsn.replace('/EN_GATE /GND /GPIO_A','/EN_GATE /GPIO_A')
        dsn=dsn.replace('    (class kicad_default',
            '    (class GND_PLANE /GND (circuit (use_via "Via[0-1]_1400:900_um")) '
            '(rule (width 300) (clearance 300)))\n    (class kicad_default')
    (ROOT/'vga4.dsn').write_text(dsn)
elif mode in ('import','extract'):
    seeds=set()
    if mode=='import':assert k.ImportSpecctraSES(board,str(ROOT/'vga4.ses'))
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones())
    k.SaveBoard(str(ROOT/'vga4.kicad_pcb'),board)
    tracks=[];vias=[]
    for t in board.GetTracks():
        if isinstance(t,k.PCB_VIA):
            p=t.GetPosition()
            vias.append(dict(net=t.GetNetname().lstrip('/'),x=k.ToMM(p.x),y=k.ToMM(p.y),size=k.ToMM(t.GetWidth(k.F_Cu)),drill=k.ToMM(t.GetDrillValue()),seed=(p.x,p.y) in seeds))
        else:
            a,z=t.GetStart(),t.GetEnd()
            tracks.append(dict(net=t.GetNetname().lstrip('/'),x1=k.ToMM(a.x),y1=k.ToMM(a.y),x2=k.ToMM(z.x),y2=k.ToMM(z.y),width=k.ToMM(t.GetWidth()),layer=board.GetLayerName(t.GetLayer())))
    (ROOT/'routing.json').write_text(json.dumps(dict(router='freerouting 2.5.0; engineering trial',tracks=tracks,vias=vias),separators=(',',':'))+'\n')
    print('Rivets:',len(vias),'(hard limit 50)')
elif mode=='fill':
    board.BuildConnectivity();k.ZONE_FILLER(board).Fill(board.Zones());k.SaveBoard(str(path),board)
else:raise ValueError(mode)
print(mode,'completed')
