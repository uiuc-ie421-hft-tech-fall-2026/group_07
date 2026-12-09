"""Independently check manifest pin maps, USB connectivity, sensing and power separation."""
import copy,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
USB_NAMES={1:'NC',2:'S',3:'1D+',4:'2D+',5:'D+',6:'GND',7:'NC',8:'NC',9:'D-',10:'2D-',11:'1D-',12:'OE_N',13:'VCC',14:'NC'}
def check(d):
    p={x['ref']:x for x in d['parts']}
    def net(ref,pin):return p[ref]['pins'][str(pin)]['net']
    def eq(ref,pin,value):assert net(ref,pin)==value,(ref,pin,net(ref,pin),value)
    def resistor(ref,a,b,value):
        assert {net(ref,1),net(ref,2)}=={a,b},ref
        assert p[ref]['value']==value+' 1%',ref
    assert len([v for v in p.values() if v['mpn']=='TC7USB40FT(EL)'])==15
    for i in range(1,16):
        ref=f'U{i}';assert {int(k):v['name'] for k,v in p[ref]['pins'].items()}==USB_NAMES,ref
        eq(ref,13,'3V3');eq(ref,6,'GND');eq(ref,12,'USB_OE_N')
        for pin in (1,7,8,14):eq(ref,pin,None)
        expected_bit=3-(i.bit_length()-1);eq(ref,2,f'S{expected_bit}')
        resistor(f'R{400+i}','3V3','USB_OE_N','100k')
    # Actual pad-net assignments, not the manifest's descriptive tree metadata.
    cases=0
    for channel in range(1,17):
        for request in (False,True):
            for present in (False,True):
                graph={}
                if request and present:
                    for i in range(1,16):
                        ref=f'U{i}';bit=int(net(ref,2)[1:]);choice=((channel-1)>>bit)&1
                        for common,source in [(5,4 if choice else 3),(9,10 if choice else 11)]:
                            a,b=net(ref,common),net(ref,source)
                            graph.setdefault(a,[]).append(b);graph.setdefault(b,[]).append(a)
                for suffix in ('DP','DM'):
                    distances={f'PI_{suffix}':0};todo=list(distances)
                    for node in todo:
                        for nxt in graph.get(node,[]):
                            if nxt not in distances:distances[nxt]=distances[node]+1;todo.append(nxt)
                    hosts={n for n in distances if n.startswith('H')}
                    assert hosts==({f'H{channel:02d}_{suffix}'} if request and present else set()),(channel,request,present,hosts)
                    if hosts:assert distances[next(iter(hosts))]==4
                    cases+=1
    for i,sensepin in enumerate([9,8,7,6,5,4,3,2,23,22,21,20,19,18,17,16],1):
        prefix=f'H{i:02d}'
        for pin,n in [(1,prefix+'_VBUS'),(2,prefix+'_DM'),(3,prefix+'_DP'),(4,'GND'),(5,'GND')]:eq(f'J{i}',pin,n)
        eq(f'Q{i}',1,prefix+'_GATE');eq(f'Q{i}',2,'GND');eq(f'Q{i}',3,prefix+'_ABSENT')
        eq('U16',sensepin,prefix+'_ABSENT')
        resistor(f'R{100+i}',prefix+'_VBUS',prefix+'_GATE','100k')
        resistor(f'R{200+i}',prefix+'_GATE','GND','1M')
        resistor(f'R{300+i}','3V3',prefix+'_ABSENT','10k')
        ends={(v['ref'],int(k)) for v in p.values() for k,info in v['pins'].items() if info['net']==prefix+'_VBUS'}
        assert ends=={(f'J{i}',1),(f'R{100+i}',1)},ends
    for pin,n in [(1,'SELECTED_ABSENT'),(10,'S0'),(11,'S1'),(13,'S3'),(14,'S2'),(12,'GND'),(15,'GND'),(24,'3V3')]:eq('U16',pin,n)
    resistor('R1','3V3','SELECTED_ABSENT','10k')
    eq('U17',1,'SELECTED_ABSENT');eq('U17',2,'HOST_PRESENT')
    eq('U18',1,'REQUEST');eq('U18',2,'HOST_PRESENT');eq('U18',3,'ALLOW')
    eq('U17',3,'ALLOW');eq('U17',4,'OE_LOGIC')
    eq('U20',13,'OE_LOGIC');eq('U20',7,'USB_OE_N')
    for j,(a,o,name) in enumerate([(2,18,'S0'),(4,16,'S1'),(6,14,'S2'),(8,12,'S3'),(11,9,'REQUEST')]):
        eq('U20',a,name+'_IN');eq('U20',o,name)
        resistor(f'R{10+j}',f'GPIO_{name}',name+'_IN','1k');resistor(f'R{20+j}',name+'_IN','GND','100k')
    eq('U20',1,'GND');eq('U20',19,'GND');eq('U20',10,'GND');eq('U20',20,'3V3')
    for i in (17,18):eq(f'U{i}',7,'GND');eq(f'U{i}',14,'3V3')
    for pin in (5,9,11,13):eq('U17',pin,'GND')
    for pin in (4,5,9,10,12,13):eq('U18',pin,'GND')
    for pin in (15,17):eq('U20',pin,'GND')
    eq('Q18',1,'HOST_PRESENT');eq('Q18',2,'GND');eq('Q18',3,'PI_HOST_ABSENT');resistor('R4','PI_3V3','PI_HOST_ABSENT','10k')
    assert {v['net'] for v in p['J17']['pins'].values()}=={'PI_DM','PI_DP','GND'}
    for ref,pin,value in [('U19',1,'5V_FUSED'),('U19',2,'GND'),('U19',3,'5V_FUSED'),('U19',5,'3V3'),('F1',1,'5V_IN'),('F1',2,'5V_FUSED'),('J19',1,'5V_IN'),('J19',2,'GND')]:eq(ref,pin,value)
    pi_rail={(v['ref'],k) for v in p.values() for k,info in v['pins'].items() if info['net']=='PI_3V3'}
    assert pi_rail=={('J18','8'),('R4','1')},pi_rail
    return dict(result='PASS',selection_signal_cases=cases,host_vbus_domains_checked=16,
                scope='Ideal circuit connectivity and logic; not analog signal-integrity, physical layout or fabricated hardware',
                powered_off_safety='Depends on specified device Ioff and MOSFET gate isolation; not a transistor-level simulation')
def main():
    raw=(ROOT/'design.json').read_bytes();d=json.loads(raw);report=check(d);faults=[]
    for fault,ref,pin,new in [('swapped_data','U8','3','H02_DP'),('wrong_select','U1','2','S0'),
        ('host_backfeed','J1','1','5V_IN'),('gate_power_tie','Q1','1','3V3'),('enable_short','U20','7','GND'),
        ('sense_wrong_host','U16','9','H02_ABSENT'),('pi_rail_tie','R4','1','3V3')]:
        bad=copy.deepcopy(d);next(p for p in bad['parts'] if p['ref']==ref)['pins'][pin]['net']=new
        try:check(bad)
        except AssertionError:faults.append(dict(fault=fault,detected=True))
        else:raise AssertionError('Undetected fault: '+fault)
    report.update(design_sha256=hashlib.sha256(raw).hexdigest(),fault_injection=faults)
    (ROOT/'reports/circuit-checks.json').write_text(json.dumps(report,indent=2)+'\n')
    print('PASS: 128 USB signal cases, 16 VBUS domains, 7 injected wiring faults')
if __name__=='__main__':main()
