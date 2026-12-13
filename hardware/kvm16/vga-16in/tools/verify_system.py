"""Verify the actual five-module wiring, selected paths and transition sequence.

This checks ideal static connectivity, not signal integrity or measured EDID.
"""
import copy
import hashlib
import json
from collections import deque
from pathlib import Path
from control_sequence import plan,disabled,selection

ROOT=Path(__file__).resolve().parents[1]
MODULE=ROOT.parents[1]/'vga-switcher'/'4in-no-esd'
CHANNEL_PINS=[(2,3,4),(5,6,7),(11,10,9),(14,13,12)]
SIGNAL_PINS=(1,2,3,12,13,14,15)


def verify(system,design):
    parts={p['ref']:p for p in design['parts']}
    modules={m['id']:m for m in system['modules']}
    assert set(modules)=={'B1','B2','B3','B4','M1'}
    expected_control=set();expected_power=set()
    for name in modules:
        a,b=('S2','S3') if name=='M1' else ('S0','S1')
        en='EN_OUT' if name=='M1' else 'EN_'+name
        assert [modules[name][k] for k in ('select_a','select_b','enable')]==[a,b,en]
        expected_control|={(signal,f'{name}.J7.{pin}') for pin,signal in [(1,'CTRL_GND'),(2,a),(3,b),(4,en),(5,'CTRL_GND')]}
        expected_power|={('LOCAL_5V',f'{name}.J6.1'),('CTRL_GND',f'{name}.J6.2')}
    assert {(w['source'],w['target']) for w in system['control_wires']}==expected_control
    assert {(w['source'],w['target']) for w in system['power_wires']}==expected_power
    assert len(system['harnesses'])==21

    def node(endpoint):
        fields=endpoint.split('.')
        if fields[0] not in modules:return endpoint
        assert len(fields)==3,endpoint
        module,ref,pin=fields
        net=parts[ref]['pins'][pin]['net']
        return module+':'+(net or f'{ref}.{pin}:NC')

    fixed=[]
    for h in system['harnesses']:
        for w in h['wires']:fixed.append((node(w['source']),node(w['target']),0))
        if h['id'].startswith('HLINK'):
            assert not any(w['pin'] in (4,9,11) for w in h['wires'])
    for kind in ('control_wires','power_wires'):
        fixed += [(node(w['source']),node(w['target']),0) for w in system[kind]]
    for module in modules:
        fixed.append((node(f'{module}.F1.1'),node(f'{module}.F1.2'),0))

    def graph(state):
        edges=list(fixed)
        for name,module in modules.items():
            if not state[module['enable']]:continue
            for number in range(1,7):
                ref=f'U{number}'
                bit=state[module['select_a' if number<=4 else 'select_b']]
                for a,b,out in CHANNEL_PINS:
                    pin=b if bit else a
                    if parts[ref]['pins'][str(pin)]['net'] is None:continue
                    edges.append((node(f'{name}.{ref}.{pin}'),node(f'{name}.{ref}.{out}'),1))
        result={}
        for a,b,cost in edges:
            result.setdefault(a,[]).append((b,cost));result.setdefault(b,[]).append((a,cost))
        return result

    def distances(g,start):
        result={start:0};todo=deque([start])
        while todo:
            a=todo.popleft()
            for b,cost in g.get(a,[]):
                value=result[a]+cost
                if b not in result or value<result[b]:
                    result[b]=value
                    (todo.append if cost else todo.appendleft)(b)
        return result

    def check_state(state,expected):
        g=graph(state)
        for pin in SIGNAL_PINS:
            reached=distances(g,f'OUT.{pin}')
            for port in range(1,17):
                for other in SIGNAL_PINS:
                    endpoint=f'IN{port:02d}.{other}'
                    assert (endpoint in reached)==(port==expected and pin==other),(expected,pin,endpoint)
                    if endpoint in reached:assert reached[endpoint]==4,'Selected path must cross four switches'
            assert not {'LOCAL_5V','CTRL_GND'} & reached.keys()
        power=distances(g,'LOCAL_5V')
        assert 'CTRL_GND' not in power,'Local supply shorted to ground'
        for name in modules:
            for domain in ('3V3','OE_N'):
                reached=distances(g,f'{name}:{domain}')
                assert not {'CTRL_GND','LOCAL_5V'} & reached.keys(),(name,domain,'Domain tied to supply or ground')
                for other in modules:
                    if other!=name:
                        assert f'{other}:{domain}' not in reached,(name,other,domain,'Separate domains tied together')
        assert 'OUT.9' in power,'Final output identification supply missing'
        assert all(f'IN{p:02d}.9' not in power for p in range(1,17)),'Server power tied to local supply'
        grounds=distances(g,'CTRL_GND')
        for endpoint in [f'IN{p:02d}' for p in range(1,17)]+['OUT']:
            for pin in (5,6,7,8,10,16):assert f'{endpoint}.{pin}' in grounds
        for p in range(1,17):
            for pin in (4,9,11):assert not g.get(f'IN{p:02d}.{pin}'),'Unused server contact wired'
        return g

    cases=[]
    for channel in range(1,17):
        bits,bank=selection(channel)
        for enabled in (False,True):
            state={**bits,**disabled()}
            if enabled:state.update({f'EN_B{bank+1}':1,'EN_OUT':1})
            check_state(state,channel if enabled else None)
            cases.append(dict(input=channel,enabled=enabled,result='PASS'))
    # All 256 channel changes, including unchanged-channel requests. The old
    # source must disappear at the first operation; the new one appears last.
    for previous in range(1,17):
        bits,bank=selection(previous)
        initial={**bits,**disabled(),f'EN_B{bank+1}':1,'EN_OUT':1}
        for target in range(1,17):
            state=dict(initial)
            operations=plan(target)
            for index,operation in enumerate(operations):
                state.update(operation.get('write',{}))
                check_state(state,target if index==len(operations)-1 else None)
    return dict(result='PASS',selection_states=32,signal_cases=224,channel_transitions=256,
                switches_per_active_path=4,external_ports=17,source_power_isolated=True,
                ground_returns_connected=True,cases=cases,
                limits='Ideal connectivity/sequence only; analog bandwidth, EDID timing and mechanical fit require physical tests')


def main():
    system=json.loads((ROOT/'system.json').read_text())
    design=json.loads((MODULE/'design.json').read_text())
    assert system['module_board_sha256']==hashlib.sha256((MODULE/'vga4.kicad_pcb').read_bytes()).hexdigest()
    assert system['module_design_sha256']==hashlib.sha256((MODULE/'design.json').read_bytes()).hexdigest()
    stamp=json.loads((MODULE/'reports/validation-run.json').read_text())
    for field,relative in [('board_sha256','vga4.kicad_pcb'),
                           ('schematic_sha256','vga4.kicad_sch'),
                           ('project_sha256','vga4.kicad_pro'),
                           ('design_sha256','design.json'),
                           ('circuit_sha256','reports/circuit-checks.json'),
                           ('drc_sha256','reports/drc.json'),('erc_sha256','reports/erc.json')]:
        assert stamp[field]==hashlib.sha256((MODULE/relative).read_bytes()).hexdigest(),('Stale module validation',relative)
    assert not any(stamp['return_codes'].values())
    copper=json.loads((MODULE/'reports/copper-audit.json').read_text())
    assert copper['result']=='PASS' and copper['board_sha256']==stamp['board_sha256']
    report=verify(system,design)
    # Check plausible assembly mistakes, not just the intended table.
    faults=[]
    for name in ('swapped_banks','joined_ddc','server_5v_connected',
                 'supply_ground_short','joined_3v3','joined_oe_n'):
        bad=copy.deepcopy(system)
        links={h['id']:h for h in bad['harnesses']}
        if name=='swapped_banks':
            for wire in links['HLINK1']['wires']:wire['target']=wire['target'].replace('M1.J1.','M1.J2.')
            for wire in links['HLINK2']['wires']:wire['target']=wire['target'].replace('M1.J2.','M1.J1.')
        elif name=='joined_ddc':
            links['HLINK1']['wires'].append(dict(pin=12,source='B1.J1.12',target='B2.J1.12'))
        elif name=='server_5v_connected':
            links['HIN01']['wires'].append(dict(pin=9,source='IN01.9',target='LOCAL_5V'))
        else:
            endpoints={'supply_ground_short':('B1.J6.1','B1.J6.2'),
                       'joined_3v3':('B1.U1.16','B2.U1.16'),
                       'joined_oe_n':('B1.U1.15','B2.U1.15')}[name]
            links['HIN01']['wires'].append(dict(pin=0,source=endpoints[0],target=endpoints[1]))
        caught=False
        try:verify(bad,design)
        except AssertionError:caught=True
        assert caught,name
        faults.append(dict(fault=name,detected=True))
    report.update(verification_scope='VGA subsystem only; the USB selector has separate circuit and transition checks',
                  fault_injection=faults,module_board_sha256=system['module_board_sha256'],
                  system_sha256=hashlib.sha256((ROOT/'system.json').read_bytes()).hexdigest())
    (ROOT/'reports/system-checks.json').write_text(json.dumps(report,indent=2)+'\n')
    print('PASS: 32 selection states, 224 signal cases, all 256 channel transitions, 6 assembly faults detected')


if __name__=='__main__':main()
