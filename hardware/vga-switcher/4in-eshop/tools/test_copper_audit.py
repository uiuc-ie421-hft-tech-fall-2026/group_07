"""Fault injection: prove that copper verification rejects broken board copies."""
import hashlib,json,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if len(sys.argv)>1 and sys.argv[1]=='--make-fault':
    import pcbnew as k
    name,path=sys.argv[2],Path(sys.argv[3])
    board=k.LoadBoard(str(ROOT/'vga4.kicad_pcb'))
    if name=='cut_control_trace':
        candidates=[t for t in board.GetTracks() if not isinstance(t,k.PCB_VIA) and t.GetNetname()=='/GPIO_A']
        assert candidates
        board.Remove(max(candidates,key=lambda t:t.GetLength()))
    elif name=='orphan_trace':
        track=k.PCB_TRACK(board);track.SetNet(board.FindNet('/OUT_R'));track.SetLayer(k.F_Cu)
        track.SetWidth(k.FromMM(.3));track.SetStart(k.VECTOR2I(k.FromMM(5),k.FromMM(10)));track.SetEnd(k.VECTOR2I(k.FromMM(10),k.FromMM(10)));board.Add(track)
    elif name=='remove_ground_rivets':
        for via in list(board.GetTracks()):
            if isinstance(via,k.PCB_VIA) and via.GetNetname()=='/GND':board.Remove(via)
    else:raise ValueError(name)
    k.SaveBoard(str(path),board)
    raise SystemExit(0)
source=ROOT/'vga4.kicad_pcb'
before=source.read_bytes()
tests=[]
with tempfile.TemporaryDirectory(prefix='vga4-audit-') as folder:
    folder=Path(folder)
    for name in ('cut_control_trace','orphan_trace','remove_ground_rivets'):
        path=folder/(name+'.kicad_pcb');report_path=folder/(name+'.json')
        made=subprocess.run([sys.executable,__file__,'--make-fault',name,str(path)],capture_output=True,text=True)
        assert made.returncode==0,made.stderr
        result=subprocess.run([sys.executable,str(ROOT/'tools/audit_copper.py'),'--board',str(path),'--output',str(report_path)],capture_output=True,text=True)
        assert report_path.exists(),result.stderr
        report=json.loads(report_path.read_text())
        detected=(report['split_nets'].get('/GPIO_A',0)>1 if name=='cut_control_trace' else
                  bool(report['copper_without_pads'] and report['dangling_endpoints']) if name=='orphan_trace' else
                  report['split_nets'].get('/GND',0)>1)
        tests.append(dict(fault=name,detected=detected,exit_code=result.returncode,
                          split_nets=report['split_nets'],dangling_endpoints=len(report['dangling_endpoints']),orphan_groups=len(report['copper_without_pads'])))
        assert result.returncode==1 and detected,tests[-1]
assert source.read_bytes()==before,'Fault tests must not change the real PCB'
record=dict(result='PASS',board_sha256=hashlib.sha256(before).hexdigest(),tests=tests)
(ROOT/'reports/audit-negative-controls.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(record,indent=2))
raise SystemExit(0)
