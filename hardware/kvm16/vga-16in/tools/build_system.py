"""Build the 16-input system interconnect and material schedule.

Five instances of the existing, routed 4:1 PCB are used without altering copper.
This is a multi-board assembly, not a 245-via single PCB. No stock/price claims.
"""
import csv
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MODULE=ROOT.parents[1]/'vga-switcher'/'4in-no-esd'
SIGNALS={1:'R',2:'G',3:'B',12:'SDA',13:'HS',14:'VS',15:'SCL'}
RETURNS={5:'GND',6:'R_RTN',7:'G_RTN',8:'B_RTN',10:'SYNC_RTN',16:'SHELL_DRAIN'}
PASS_PINS=sorted(SIGNALS.keys() | RETURNS.keys())


def main():
    source=json.loads((MODULE/'design.json').read_text())
    modules=[dict(id=f'B{i+1}',role='input_bank',input_ports=list(range(i*4+1,i*4+5)),
                  select_a='S0',select_b='S1',enable=f'EN_B{i+1}') for i in range(4)]
    modules.append(dict(id='M1',role='final_selector',input_ports=[],
                        select_a='S2',select_b='S3',enable='EN_OUT'))
    system=dict(title='16:1 VGA switcher - modular no-ESD prototype',
                revision='M1 DRAFT',module_project='../../vga-switcher/4in-no-esd/vga4.kicad_pro',
                module_board='../../vga-switcher/4in-no-esd/vga4.kicad_pcb',
                module_design='../../vga-switcher/4in-no-esd/design.json',
                module_board_sha256=hashlib.sha256((MODULE/'vga4.kicad_pcb').read_bytes()).hexdigest(),
                module_design_sha256=hashlib.sha256((MODULE/'design.json').read_bytes()).hexdigest(),
                modules=modules,external_input_count=16,external_output_count=1,
                signal_pins={str(k):v for k,v in SIGNALS.items()},
                ground_pins=sorted(RETURNS),gpio_count=9,esd_clamps=False,
                edid_mode='Selected source only; select before boot/reset; qualify on actual server BMC/VGA',
                chassis_preference='Dedicated 1U preferred; 2U fallback',
                usb_requirement=dict(host_count=16,location='Rear',connection='Captive USB-A male leads',
                    functions=['keyboard','mouse','virtual_media'],selection='Same server as VGA',
                    implementation_status='NOT IMPLEMENTED: USB selector schematic, PCB, power isolation and controller pending',
                    electrically_verified=False),
                board_envelope_mm=[300,425],
                reserved_internal_floor_mm=[330,500],
                mechanical_status='PROVISIONAL: awaiting chassis and cable-hood dimensions',
                fabrication_release=False,
                harnesses=[],control_wires=[],power_wires=[])

    def harness(name,source_node,target_node,pin9=False):
        wires=[]
        for pin in PASS_PINS+([9] if pin9 else []):
            signal=SIGNALS.get(pin,RETURNS.get(pin,'LOCAL_5V'))
            style=('75-ohm coax core' if pin in (1,2,3) else
                   'Corresponding RGB coax shield' if pin in (6,7,8) else
                   'Shield/drain or ground wire' if pin==16 else 'Insulated wire')
            wires.append(dict(pin=pin,signal=signal,source=f'{source_node}.{pin}',
                              target=f'{target_node}.{pin}',construction=style))
        system['harnesses'].append(dict(id=name,source=source_node,target=target_node,
            wires=wires,omit_pins=[4,11]+([] if pin9 else [9]),
            length='Cut to verified chassis layout; keep RGB runs short'))

    for port in range(1,17):
        bank=(port-1)//4+1
        local=(port-1)%4+1
        harness(f'HIN{port:02d}',f'IN{port:02d}',f'B{bank}.J{local}')
    for bank in range(1,5):
        harness(f'HLINK{bank}',f'B{bank}.J5',f'M1.J{bank}')
    harness('HOUT','M1.J5','OUT',pin9=True)
    for module in modules:
        name=module['id']
        for pin,signal in [(1,'CTRL_GND'),(2,module['select_a']),
                           (3,module['select_b']),(4,module['enable']),(5,'CTRL_GND')]:
            system['control_wires'].append(dict(source=signal,target=f'{name}.J7.{pin}'))
        system['power_wires'] += [dict(source='LOCAL_5V',target=f'{name}.J6.1'),
                                  dict(source='CTRL_GND',target=f'{name}.J6.2')]
    (ROOT/'system.json').write_text(json.dumps(system,indent=2)+'\n')
    with (ROOT/'harness-wiring.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['Harness','From','To','Signal','Construction','Do not connect'])
        for h in system['harnesses']:
            for wire in h['wires']:
                w.writerow([h['id'],wire['source'],wire['target'],wire['signal'],
                            wire['construction'],'VGA '+','.join(map(str,h['omit_pins']))])
    with (ROOT/'control-power-wiring.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['Type','From','To'])
        for kind in ['control_wires','power_wires']:
            for wire in system[kind]:w.writerow([kind,wire['source'],wire['target']])
    with (ROOT/'selection-table.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['Input','Bank','Local input','S3','S2','S1','S0',
                                  'EN_B1','EN_B2','EN_B3','EN_B4','EN_OUT'])
        for port in range(1,17):
            value=port-1;bank=value//4
            w.writerow([port,f'B{bank+1}',value%4+1]+[(value>>bit)&1 for bit in (3,2,1,0)]+
                       [int(i==bank) for i in range(4)]+[1])
    groups={}
    for part in source['parts']:
        if part['group'] in ('inputs','output','mechanical') or part['mpn']=='WIRE-SOLDER-PADS':continue
        key=(part['mpn'],part['value'],part['footprint'])
        groups.setdefault(key,[]).append(part['ref'])
    with (ROOT/'system-bom.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['Item','Quantity','Unit','Manufacturer part number','Description','Notes'])
        w.writerow(['PCBs',5,'boards','vga4 compact no-ESD NE1 module','135 x 145 mm two-layer PCB',
                    'Fabricate the same linked PCB five times; each board has 49 rivets'])
        for (mpn,value,fp),refs in groups.items():
            w.writerow([','.join(refs)+' on each board',5*len(refs),'pieces',mpn,value,
                        fp+'; bare components for five boards, not additional assembled boards'])
        w.writerow(['Rivets',245,'pieces','EasyContac shop stock','0.6 ID / 0.8 OD / 0.9 drill / 1.4 land mm','49 per board; verify length against actual thickness'])
        w.writerow(['External VGA sockets',17,'pieces','L77HDE15S','Female HD15 panel solder-cup',
                    'Mouser 523-L77HDE15S; 16 inputs plus one output; no internal-link sockets'])
        w.writerow(['Socket mounting / jackpost hardware',17,'sets','Select for panel','Panel fixings and cable retention','Not included with bare socket; confirm thread/panel thickness'])
        w.writerow(['External harnesses',17,'assemblies','Build to harness-wiring.csv','16 input plus one output harness','Assembly labor only; material counts below'])
        w.writerow(['Internal links',4,'assemblies','Build HLINK1-HLINK4','Direct board-to-board harness','Assembly labor only; omit pins 4,9,11; no extra 75-ohm loads'])
        w.writerow(['75-ohm miniature coax',63,'cut lengths','Select after mechanical layout','Three RGB sections for each of 21 harnesses','Buy cable by total measured length with allowance; no loose untwisted RGB bundles'])
        w.writerow(['Other harness wires',1,'lot','24-30 AWG at socket cups','Sync, DDC, grounds, output pin9 and insulation','Use exact wiring schedule; actual wire size also depends on current/mechanics'])
        w.writerow(['Power and control distribution',1,'harness set','Build to control-power-wiring.csv','Five parallel 5V feeds; common ground; nine GPIO outputs','No PCB jumper wires; these are chassis interconnects'])
        w.writerow(['Board mounting and insulation',20,'mounting points','M3 hardware suitable for chassis','Four 3.2 mm NPTH mounting holes per board','Set spacer height from underside rivet clearance and chassis'])
        w.writerow(['Harness strain relief',21,'sets','Select for enclosure','Prevent cable load reaching solder lands','Plus control/power cable restraint'])
        w.writerow(['Local supply',1,'unit','Regulated 5 V +/-2%, at least 0.5 A','Switcher supply only','Supply choice not yet fixed; converter and Pi have separate power budgets'])
        w.writerow(['Chassis / panel',1,'assembly','TBD','Dedicated 1U preferred; 2U fallback','VGA floor allowance 330 x 500 mm; USB/Pi/capture placement additional and unverified; see usb-provisional-allowances.csv'])
    print('Built 16 inputs, 4 interstage links, 1 output; 5 PCBs, 125 SMD parts, 17 sockets')


if __name__=='__main__':main()
