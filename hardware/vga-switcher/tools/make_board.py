"""Create editable KiCad PCB, local footprint library, BOM and placement CSV.

Routing is loaded from routing.json. No hidden system libraries.
"""
import csv, json, math, uuid, sys
from pathlib import Path
from make_schematic import pcb_path
ROOT=Path(__file__).resolve().parents[1]
NS=uuid.UUID('10bbb21f-0f0e-4b18-850b-d26768ac247b')
def uid(s): return str(uuid.uuid5(NS,s))
def q(s): return json.dumps(str(s))
def netname(s):return s if s.startswith('unconnected-') else '/'+s.lstrip('/')
def pin_net(p,n):
    pin=p['pins'].get(n)
    if pin is None:return None
    return pin['net'] or f'unconnected-({p["ref"]}-{pin["name"]}-Pad{n})'
def xy(p,dx,dy):
    a=math.radians(p.get('rotation',0)); c,s=math.cos(a),math.sin(a)
    return (round(p['x']+c*dx+s*dy,6),round(p['y']-s*dx+c*dy,6))
def text(txt,x,y,layer='F.SilkS',size=1):
    return f'(gr_text {q(txt)} (at {x} {y}) (layer "{layer}") (effects (font (size {size} {size}) (thickness 0.15))))'
def footprint(p,nets,standalone=False):
    r=p.get('rotation',0); ref=p['ref']; name=p['footprint'].split(':')[1]
    out=[f'(footprint {q(name if standalone else p["footprint"])} (layer "F.Cu")']
    if standalone: out.append('(version 20240108) (generator vga_switcher)')
    else: out.extend([f'(at {p["x"]} {p["y"]} {r})',f'(uuid {uid(ref)})',f'(path "{pcb_path(ref)}")'])
    if standalone: r=0
    body=p['body']; minx,miny,maxx,maxy=body
    attr='board_only exclude_from_pos_files exclude_from_bom' if p['group']=='mechanical' else 'through_hole' if any(x['kind']=='thru_hole' for x in p['pads']) else 'smd'
    out.append(f'(attr {attr})')
    rx,ry,ra,rs=0,miny-1.3,r,1
    if p['group']=='esd':rx,ry,ra,rs=(1.7,0,0,.8) if r==90 else (0,-1.7,0,.8)
    elif r==90:rx,ry,ra,rs=-2.7,0,0,.8
    out.append(f'(property "Reference" {q("REF**" if standalone else ref)} (at {rx} {ry} {ra}) (layer "F.SilkS") (effects (font (size {rs} {rs}) (thickness 0.12))))')
    out.append(f'(property "Value" {q(p["value"])} (at 0 {maxy+1.3} {r}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))')
    for layer,margin,width in [('F.Fab',0,.1),('F.CrtYd',.25 if p['group']=='esd' else .5,.05)]:
        # Pads must also fit within the courtyard.
        x0=min(minx,min(a['x']-a['w']/2 for a in p['pads']))-margin
        x1=max(maxx,max(a['x']+a['w']/2 for a in p['pads']))+margin
        y0=min(miny,min(a['y']-a['h']/2 for a in p['pads']))-margin
        y1=max(maxy,max(a['y']+a['h']/2 for a in p['pads']))+margin
        out.append(f'(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width {width}) (type default)) (fill none) (layer "{layer}"))')
    # Body outline with conservative clearance from copper (no crowded pad-side silk).
    for yy in (miny,maxy):
        if p['group']=='esd':continue
        if ref=='F1':continue
        sy=yy+(.3 if yy>0 else -.3) if name.startswith('SOIC') else yy
        out.append(f'(fp_line (start {minx} {sy}) (end {maxx} {sy}) (stroke (width 0.12) (type default)) (layer "F.SilkS"))')
    if name.startswith('SOIC'):
        out.append('(fp_circle (center -1.4 -5.8) (end -1.2 -5.8) (stroke (width 0.12) (type default)) (fill solid) (layer "F.SilkS"))')
    for pa in p['pads']:
        n=pa['num']; net=pin_net(p,n)
        nn=f'(net {nets[net]} {q(netname(net))})' if net and not standalone else ''
        drill=f'(drill {pa["drill"]})' if pa['drill'] else ''
        layers='"F.Cu" "F.Paste" "F.Mask"' if pa['kind']=='smd' else '"*.Cu" "*.Mask"'
        out.append(f'(pad {q(n)} {pa["kind"]} {pa["shape"]} (at {pa["x"]} {pa["y"]} {r}) (size {pa["w"]} {pa["h"]}) {drill} (layers {layers}) {nn})')
    out.append(')'); return '\n'.join(out)

def main():
    seed='--routing-base' in sys.argv
    d=json.loads((ROOT/'design.json').read_text()); parts=d['parts']
    nets={n:i+1 for i,n in enumerate(sorted({pin_net(p,k) for p in parts for k in p['pins']}))}
    out=['(kicad_pcb (version 20240108) (generator vga_switcher)',
         '(general (thickness 1.6)) (paper "A4")',
         '(layers (0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power) (31 "B.Cu" signal) (32 "B.Adhes" user "B.Adhesive") (33 "F.Adhes" user "F.Adhesive") (34 "B.Paste" user) (35 "F.Paste" user) (36 "B.SilkS" user "B.Silkscreen") (37 "F.SilkS" user "F.Silkscreen") (38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user) (46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard") (48 "B.Fab" user) (49 "F.Fab" user))',
         '(setup (stackup (layer "F.SilkS" (type "Top Silk Screen")) (layer "F.Paste" (type "Top Solder Paste")) (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01)) (layer "F.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 1" (type "prepreg") (thickness 0.25) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02)) (layer "In1.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 2" (type "core") (thickness 0.96) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02)) (layer "In2.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 3" (type "prepreg") (thickness 0.25) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02)) (layer "B.Cu" (type "copper") (thickness 0.035)) (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01)) (layer "B.Paste" (type "Bottom Solder Paste")) (layer "B.SilkS" (type "Bottom Silk Screen")) (copper_finish "ENIG") (dielectric_constraints yes)) (pad_to_mask_clearance 0) (solder_mask_min_width 0.1))', '(net 0 "")']
    out += [f'(net {i} {q(netname(n))})' for n,i in nets.items()]
    for p in parts:
        out.append(footprint(p,nets))
        lib=ROOT/'footprints'/'VGA_Switch.pretty'/f'{p["footprint"].split(":")[1]}.kicad_mod'
        lib.write_text(footprint(p,nets,True)+'\n')
    for a,b in [((0,0),(150,0)),((150,0),(150,132)),((150,132),(0,132)),((0,132),(0,0))]:
        out.append(f'(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05) (type default)) (layer "Edge.Cuts"))')
    out.extend([text('VGA 3:1 | REV A PROTOTYPE',75,8,size=1.8),text('75 ohm RGB | 4 layer | 5V ONLY',75,12),text('IN 1',28,20),text('IN 2',28,58),text('IN 3',28,96),text('VGA OUT',126,57),text('5V  GND',35,125),text('PI: GND A B EN GND NC',106,120),text('SELECT BEFORE SERVER BOOT',75,128)])
    # Solid reference planes. KiCad zone fill is performed by kicad_finish.py.
    for layer in ['In1.Cu','In2.Cu']:
        out.append(f'(zone (net {nets["GND"]}) (net_name "/GND") (layer "{layer}") (uuid {uid(layer)}) (hatch edge 0.5) (connect_pads (clearance 0.25)) (min_thickness 0.25) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) (polygon (pts (xy 0.5 0.5) (xy 149.5 0.5) (xy 149.5 131.5) (xy 0.5 131.5))))')
    routepath=ROOT/'routing.json'
    if routepath.exists():
        routing=json.loads(routepath.read_text())
        if seed:
            routing['tracks']=[t for t in routing['tracks'] if t['net']=='GND' or (t['net']=='5V_FUSED' and min(t['x1'],t['x2'])>124.4 and max(t['y1'],t['y2'])<=68)]
            routing['vias']=[v for v in routing['vias'] if v['net']=='GND' or (v['net']=='5V_FUSED' and abs(v['x']-124.5)<.01 and abs(v['y']-63.5)<.01)]
        for i,t in enumerate(routing['tracks']):
            out.append(f'(segment (start {t["x1"]} {t["y1"]}) (end {t["x2"]} {t["y2"]}) (width {t["width"]}) (layer "{t["layer"]}") (net {nets[t["net"]]}) (uuid {uid("track"+str(i))}))')
        for i,v in enumerate(routing['vias']):
            if not 0 < v.get('drill',.3) < v.get('size',.6):
                raise ValueError(f'Invalid via drill in routing.json: {v}')
            out.append(f'(via (at {v["x"]} {v["y"]}) (size {v.get("size",.6)}) (drill {v.get("drill",.3)}) (layers "F.Cu" "B.Cu") (net {nets[v["net"]]}) (uuid {uid("via"+str(i))}))')
    out.append(')'); (ROOT/('vga3-routing-base.kicad_pcb' if seed else 'vga3.kicad_pcb')).write_text('\n'.join(out)+'\n')
    (ROOT/'fp-lib-table').write_text('(fp_lib_table (lib (name "VGA_Switch")(type "KiCad")(uri "${KIPRJMOD}/footprints/VGA_Switch.pretty")(options "")(descr "Verified part-specific local footprints")))\n')
    pro={'meta':{'filename':'vga3.kicad_pro','version':1},'board':{'design_settings':{'rules':{'min_clearance':.2,'min_track_width':.15,'min_via_diameter':.6,'min_through_hole_diameter':.3,'min_hole_clearance':.25,'min_copper_edge_clearance':.3}}},'net_settings':{'classes':[{'name':'Default','clearance':.2,'track_width':.2,'via_diameter':.6,'via_drill':.3,'microvia_diameter':.3,'microvia_drill':.1,'bus_width':12,'wire_width':6,'schematic_color':'rgba(0, 0, 0, 0.000)','pcb_color':'rgba(0, 0, 0, 0.000)'}],'version':3}}
    (ROOT/'vga3.kicad_pro').write_text(json.dumps(pro,indent=2)+'\n')
    with (ROOT/'bom.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['References','Quantity','Value','Manufacturer part number','Footprint','Populate'])
        groups={}
        for p in parts:
            if p['group']=='mechanical': continue
            key=(p['value'],p['mpn'],p['footprint']); groups.setdefault(key,[]).append(p['ref'])
        for key,refs in groups.items(): w.writerow([','.join(refs),len(refs),*key,'YES'])
    with (ROOT/'placement.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['Ref','Value','X_mm','Y_mm','Rotation_deg','Side'])
        for p in parts: w.writerow([p['ref'],p['value'],p['x'],p['y'],p['rotation'],'Top'])
    print(f'Wrote PCB: {len(parts)} footprints, {len(nets)} nets')
if __name__=='__main__':main()
