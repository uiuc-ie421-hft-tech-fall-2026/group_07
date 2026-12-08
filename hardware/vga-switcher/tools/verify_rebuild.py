"""Rebuild in a temporary copy, compare copper geometry, and run native DRC.

The delivered PCB and fabrication files are never overwritten by this check.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import pcbnew as k

ROOT=Path(__file__).resolve().parents[1]

def geometry(path):
    b=k.LoadBoard(str(path)); tracks=[]; vias=[]; pads=[]
    for item in b.GetTracks():
        if isinstance(item,k.PCB_VIA):
            p=item.GetPosition()
            vias.append((item.GetNetname(),p.x,p.y,item.GetWidth(k.F_Cu),item.GetDrillValue()))
        else:
            a,z=item.GetStart(),item.GetEnd()
            ends=sorted([(a.x,a.y),(z.x,z.y)])
            tracks.append((item.GetNetname(),b.GetLayerName(item.GetLayer()),*ends,item.GetWidth()))
    for f in b.GetFootprints():
        for p in f.Pads():
            pos=p.GetPosition(); size=p.GetSize(); drill=p.GetDrillSize()
            pads.append((f.GetReference(),p.GetNumber(),p.GetNetname(),pos.x,pos.y,size.x,size.y,drill.x,drill.y,p.GetShape(),p.GetOrientationDegrees()))
    return dict(tracks=sorted(tracks),vias=sorted(vias),pads=sorted(pads))

expected=geometry(ROOT/'vga3.kicad_pcb')
with tempfile.TemporaryDirectory(prefix='vga-rebuild-') as temporary:
    copy=Path(temporary)/'design'
    shutil.copytree(ROOT,copy,ignore=shutil.ignore_patterns('preview','fabrication','assembly','reports','*.zip','*.dsn','*.ses','vga3-routing-base*','__pycache__'))
    for script,args in [('make_board.py',[]),('kicad_finish.py',['fill'])]:
        subprocess.run([sys.executable,str(copy/'tools'/script),*args],cwd=copy,check=True)
    actual=geometry(copy/'vga3.kicad_pcb')
    assert actual==expected,'Rebuilt tracks, vias or pads differ from delivered board'
    subprocess.run(['kicad-cli','pcb','drc','--all-track-errors','--schematic-parity','--severity-all','--exit-code-violations','--format','json','-o',str(ROOT/'reports/rebuild-drc.json'),str(copy/'vga3.kicad_pcb')],cwd=copy,check=True)
    # Negative controls: prove the copper audit detects actual breaks and stubs.
    controls={}
    for fault in ('broken_SEL_B','isolated_stub'):
        board=k.LoadBoard(str(copy/'vga3.kicad_pcb'))
        if fault=='broken_SEL_B':
            candidates=[t for t in board.GetTracks() if not isinstance(t,k.PCB_VIA) and t.GetNetname()=='/SEL_B']
            board.Remove(max(candidates,key=lambda t:t.GetLength()))
        else:
            stub=k.PCB_TRACK(board)
            stub.SetStart(k.VECTOR2I(k.FromMM(8),k.FromMM(8)))
            stub.SetEnd(k.VECTOR2I(k.FromMM(10),k.FromMM(8)))
            stub.SetWidth(k.FromMM(.2));stub.SetLayer(k.F_Cu)
            stub.SetNetCode(board.FindNet('/SEL_B').GetNetCode());board.Add(stub)
        test_board=copy/(fault+'.kicad_pcb');test_report=copy/(fault+'.json')
        k.SaveBoard(str(test_board),board)
        run=subprocess.run([sys.executable,str(ROOT/'tools/audit_copper.py'),'--board',str(test_board),'--output',str(test_report)],capture_output=True,text=True)
        assert run.returncode==1,(fault,run.stdout,run.stderr)
        report=json.loads(test_report.read_text())
        assert '/SEL_B' in report['split_nets'],fault
        if fault=='isolated_stub':
            assert len(report['dangling_endpoints'])==2 and report['copper_without_pads'],fault
        controls[fault]=dict(result='DETECTED',split_nets=report['split_nets'],dangling_endpoints=len(report['dangling_endpoints']),copper_without_pads=len(report['copper_without_pads']))
    (ROOT/'reports/audit-negative-controls.json').write_text(json.dumps(controls,indent=2)+'\n')
print('PASS: rebuilt tracks, vias and pads match the delivered PCB; fresh fill and DRC passed.')
print('PASS: audit detected a deliberately broken net and a deliberately isolated stub in temporary copies.')
