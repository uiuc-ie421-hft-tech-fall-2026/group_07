"""Functional ideal-switch checks independent of PCB routing/ERC.

This does not simulate voltage, parasitics, transient overlap, EDID or signal quality.
"""
import csv,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
d=json.loads((ROOT/'design.json').read_text()); parts={p['ref']:p for p in d['parts']}
def net(ref,pin):return parts[ref]['pins'][str(pin)]['net']
signals={1:'R',2:'G',3:'B',12:'SDA',13:'HS',14:'VS',15:'SCL'}
results=[]
for enabled in [False,True]:
    for a in [0,1]:
        for b in [0,1]:
            graph={}
            def join(x,y):
                if x is not None and y is not None:graph.setdefault(x,set()).add(y);graph.setdefault(y,set()).add(x)
            for ref,sel in [('U1',a),('U2',a),('U3',b),('U4',b)]:
                if enabled:
                    for p0,p1,pd in [(2,3,4),(5,6,7),(11,10,9),(14,13,12)]:join(net(ref,p1 if sel else p0),net(ref,pd))
            def reachable(n):
                seen={n};todo=[n]
                while todo:
                    for nn in graph.get(todo.pop(),[]):
                        if nn not in seen:seen.add(nn);todo.append(nn)
                return seen
            target=3 if b else 2 if a else 1
            for pin,sig in signals.items():
                found=reachable(net('J4',pin))
                for port in range(1,4):
                    assert (net(f'J{port}',pin) in found)==(enabled and port==target),(enabled,a,b,port,sig)
                for other_pin in signals:
                    if other_pin!=pin:assert net('J4',other_pin) not in found
            results.append(dict(enable=enabled,select_a=a,select_b=b,connected_input=target if enabled else None,seven_channels='PASS'))
for j in ('J1','J2','J3'):assert net(j,9) is None
assert net('J4',9)=='5V_FUSED'
for j in ('J1','J2','J3','J4'):
    for pin in (5,6,7,8,10,16):assert net(j,pin)=='GND'
assert net('Q1',1)=='EN_GATE' and net('Q1',2)=='GND' and net('Q1',3)=='OE_N'
refs=[]
with (ROOT/'bom.csv').open(newline='') as f:
    for row in csv.DictReader(f):
        r=row['References'].split(',');assert len(r)==int(row['Quantity']);refs.extend(r)
assert len(refs)==len(set(refs))==55
assert set(refs)=={p['ref'] for p in d['parts'] if p['group']!='mechanical'}
erc=json.loads((ROOT/'reports/erc.json').read_text())
drc=json.loads((ROOT/'reports/drc.json').read_text())
assert not any(s['violations'] for s in erc['sheets'])
assert not drc['violations'] and not drc['unconnected_items'] and not drc['schematic_parity']
report=dict(result='PASS',selection_cases=results,source_5v_isolation='PASS',bom_reference_coverage='PASS',kicad_erc_drc_parity='PASS',limits='Ideal static connectivity only; no physical measurements or dynamic switching simulation.')
(ROOT/'reports/design-checks.json').write_text(json.dumps(report,indent=2)+'\n')
print('PASS: 8 selection states x 7 channels; source power isolation; 55-part BOM; native ERC/DRC/parity')
