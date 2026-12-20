"""Audit the actual draft PCB against the published Illinois shop constraints.

CAD vias represent rivets that must be installed and soldered on both faces.
No plated component holes are allowed. This does not qualify impedance, solder
access, material availability or measured VGA performance.
"""
import hashlib
import csv
import json
from collections import Counter
from pathlib import Path
import pcbnew as k

ROOT=Path(__file__).resolve().parents[1]
path=ROOT/'vga4.kicad_pcb'
b=k.LoadBoard(str(path))
traces=[t for t in b.GetTracks() if not isinstance(t,k.PCB_VIA)]
vias=[t for t in b.GetTracks() if isinstance(t,k.PCB_VIA)]
violations=[]
if b.GetCopperLayerCount()!=2:violations.append('Copper layer count is not two')
if len(vias)>50:violations.append(f'{len(vias)} rivets exceed limit of 50')
short=[t.m_Uuid.AsString() for t in traces if t.GetWidth()<k.FromMM(.3)]
if short:violations.append(f'{len(short)} traces narrower than 0.30 mm')
rivet_table={.9:1.4,1.1:1.7,1.5:2.5,1.7:2.7}
schedule=[]
for i,v in enumerate(sorted(vias,key=lambda v:(v.GetPosition().y,v.GetPosition().x)),1):
    drill=round(k.ToMM(v.GetDrillValue()),6)
    land=round(k.ToMM(v.GetWidth(k.F_Cu)),6)
    if drill not in rivet_table or land<rivet_table.get(drill,999):
        violations.append(f'Invalid rivet geometry at {k.ToMM(v.GetPosition().x)}, {k.ToMM(v.GetPosition().y)}')
    schedule.append(dict(id=f'RV{i}',net=v.GetNetname(),x_mm=k.ToMM(v.GetPosition().x),y_mm=k.ToMM(v.GetPosition().y),drill_mm=drill,pad_mm=land))
for f in b.GetFootprints():
    for p in f.Pads():
        if p.GetAttribute()==k.PAD_ATTRIB_PTH:
            violations.append(f'Unspecified plated component hole: {f.GetReference()}.{p.GetNumber()}')
silk=[item for item in b.GetDrawings() if item.GetLayer() in (k.F_SilkS,k.B_SilkS)]
for f in b.GetFootprints():
    silk += [x for x in f.GraphicalItems() if x.GetLayer() in (k.F_SilkS,k.B_SilkS)]
if silk:violations.append('Manufactured silkscreen objects remain')
drc_path=ROOT/'reports/drc.json'
drc=json.loads(drc_path.read_text()) if drc_path.exists() else None
stamp_path=ROOT/'reports/validation-run.json'
stamp=json.loads(stamp_path.read_text()) if stamp_path.exists() else {}
for field,target in [('board_sha256',path),('project_sha256',ROOT/'vga4.kicad_pro'),('schematic_sha256',ROOT/'vga4.kicad_sch'),('drc_sha256',drc_path)]:
    if not target.exists() or stamp.get(field)!=hashlib.sha256(target.read_bytes()).hexdigest():
        violations.append(f'Fresh validation record missing or stale: {field}')
if drc is None:violations.append('Native DRC not yet run')
elif drc['violations'] or drc['unconnected_items'] or drc['schematic_parity']:
    violations.append(f"Native DRC: {len(drc['violations'])} violations, {len(drc['unconnected_items'])} unconnected items, {len(drc['schematic_parity'])} parity differences")
report=dict(result='PASS_GEOMETRY_ONLY' if not violations else 'NOT_COMPLIANT',
    board_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),copper_layers=b.GetCopperLayerCount(),
    trace_count=len(traces),minimum_trace_mm=min((k.ToMM(t.GetWidth()) for t in traces),default=None),
    rivet_count=len(vias),rivet_limit=50,rivets_by_net=dict(Counter(v.GetNetname() for v in vias)),
    violations=violations,rivet_schedule=schedule,
    fabrication_release=False,
    pending=['Shop board thickness and maximum size','Video impedance/return-path review','Bare-copper assembly and rivet-tool access review','Physical VGA/EDID validation'])
(ROOT/'reports/shop-checks.json').write_text(json.dumps(report,indent=2)+'\n')
with (ROOT/'rivet-schedule.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=['id','net','x_mm','y_mm','drill_mm','pad_mm'])
    writer.writeheader();writer.writerows(schedule)
print(json.dumps({key:report[key] for key in ('result','copper_layers','minimum_trace_mm','rivet_count','violations')},indent=2))
if violations:raise SystemExit(1)
