"""Create editable KiCad PCB, local footprint library, BOM and placement CSV.

Routing is loaded from routing.json. No hidden system libraries.
"""
import csv, json, math, uuid, sys
from pathlib import Path
from make_schematic import pcb_path
ROOT=Path(__file__).resolve().parents[1]
NS=uuid.UUID('9f723d00-4911-4c0c-bdc2-51ade0b24831')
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
def text(txt,x,y,layer='F.Fab',size=1):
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
    out.append(f'(property "Reference" {q("REF**" if standalone else ref)} (at {rx} {ry} {ra}) (layer "F.Fab") (effects (font (size {rs} {rs}) (thickness 0.12))))')
    out.append(f'(property "Value" {q(p["value"])} (at 0 {maxy+1.3} {r}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))')
    for layer,margin,width in [('F.Fab',0,.1),('F.CrtYd',.25 if p['group']=='esd' else .5,.05)]:
        if p.get('distributed_lands'):
            # A harness footprint consists of separate solder sites, not a solid
            # connector body filling their bounding box.
            for a in p['pads']:
                x0,x1=a['x']-a['w']/2-margin,a['x']+a['w']/2+margin
                y0,y1=a['y']-a['h']/2-margin,a['y']+a['h']/2+margin
                out.append(f'(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width {width}) (type default)) (fill none) (layer "{layer}"))')
            continue
        # Pads must also fit within the courtyard.
        x0=min(minx,min(a['x']-a['w']/2 for a in p['pads']))-margin
        x1=max(maxx,max(a['x']+a['w']/2 for a in p['pads']))+margin
        y0=min(miny,min(a['y']-a['h']/2 for a in p['pads']))-margin
        y1=max(maxy,max(a['y']+a['h']/2 for a in p['pads']))+margin
        out.append(f'(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width {width}) (type default)) (fill none) (layer "{layer}"))')
    # Body outline with conservative clearance from copper (no crowded pad-side silk).
    for yy in (miny,maxy):
        if p.get('distributed_lands'):continue
        if p['group']=='esd':continue
        if ref=='F1':continue
        sy=yy+(.3 if yy>0 else -.3) if name.startswith('SOIC') else yy
        out.append(f'(fp_line (start {minx} {sy}) (end {maxx} {sy}) (stroke (width 0.12) (type default)) (layer "F.Fab"))')
    if name.startswith('SOIC'):
        out.append('(fp_circle (center -1.4 -5.8) (end -1.2 -5.8) (stroke (width 0.12) (type default)) (fill solid) (layer "F.Fab"))')
    for pa in p['pads']:
        n=pa['num']; net=pin_net(p,n)
        nn=f'(net {nets[net]} {q(netname(net))})' if net and not standalone else ''
        drill=f'(drill {pa["drill"]})' if pa['drill'] else ''
        layers='"F.Cu" "F.Paste" "F.Mask"' if pa['kind']=='smd' else '"*.Cu" "*.Mask"'
        solid='(zone_connect 2)' if net=='GND' and ref.startswith(('U','Q')) else ''
        out.append(f'(pad {q(n)} {pa["kind"]} {pa["shape"]} (at {pa["x"]} {pa["y"]} {r}) (size {pa["w"]} {pa["h"]}) {drill} (layers {layers}) {nn} {solid})')
    out.append(')'); return '\n'.join(out)

def main():
    seed='--routing-base' in sys.argv
    d=json.loads((ROOT/'design.json').read_text()); parts=d['parts']
    nets={n:i+1 for i,n in enumerate(sorted({pin_net(p,k) for p in parts for k in p['pins']}))}
    width,height=d['board']['width'],d['board']['height']
    out=['(kicad_pcb (version 20240108) (generator vga_switcher)',
         f'(general (thickness {d["board"]["thickness"]})) (paper "A4")',
         '(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (34 "B.Paste" user) (35 "F.Paste" user) (36 "B.SilkS" user "B.Silkscreen") (37 "F.SilkS" user "F.Silkscreen") (38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user) (46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard") (48 "B.Fab" user) (49 "F.Fab" user))',
         '(setup (pad_to_mask_clearance 0))', '(net 0 "")']
    out += [f'(net {i} {q(netname(n))})' for n,i in nets.items()]
    for p in parts:
        out.append(footprint(p,nets))
        lib=ROOT/'footprints'/'VGA_Switch4.pretty'/f'{p["footprint"].split(":")[1]}.kicad_mod'
        lib.parent.mkdir(parents=True,exist_ok=True)
        lib.write_text(footprint(p,nets,True)+'\n')
    for a,b in [((0,0),(width,0)),((width,0),(width,height)),((width,height),(0,height)),((0,height),(0,0))]:
        out.append(f'(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05) (type default)) (layer "Edge.Cuts"))')
    out.extend([text('VGA 4:1 DRAFT | SHOP THICKNESS UNCONFIRMED',80,5),text('ASSEMBLY LAYER ONLY - NO PRINTED SILK',80,9)])
    for p in parts:
        if p['group'] in ('inputs','output','mechanical') or p['mpn']=='WIRE-SOLDER-PADS':continue
        # Rivet flanges cannot sit underneath component bodies. Reserve an
        # extra 0.15 mm around each body. KiCad checks the full 0.70 mm
        # rivet-land radius against the area (not only its center).
        x0,y0,x1,y1=p['body']
        corners=[xy(p,x,y) for x,y in [(x0-.15,y0-.15),(x1+.15,y0-.15),(x1+.15,y1+.15),(x0-.15,y1+.15)]]
        points=' '.join(f'(xy {x} {y})' for x,y in corners)
        out.append(f'(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid {uid("rivet_access_"+p["ref"])}) (hatch edge 0.5) (keepout (tracks allowed) (vias not_allowed) (pads allowed) (copperpour allowed) (footprints allowed)) (polygon (pts {points})))')
    # Bare copper ground on both sides; all intentional interlayer joins need rivets.
    for layer in ['F.Cu','B.Cu']:
        out.append(f'(zone (net {nets["GND"]}) (net_name "/GND") (layer "{layer}") (uuid {uid(layer)}) (hatch edge 0.5) (connect_pads (clearance 0.4)) (min_thickness 0.3) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.4)) (polygon (pts (xy 0.5 0.5) (xy {width-.5} 0.5) (xy {width-.5} {height-.5}) (xy 0.5 {height-.5}))))')
    # Provisional ground stitches for routing trial; retain every one in rivet count.
    for i,(x,y) in enumerate([(145,135),(15,80)]):
        out.append(f'(via (at {x} {y}) (size 1.4) (drill 0.9) (layers "F.Cu" "B.Cu") (net {nets["GND"]}) (uuid {uid("stitch"+str(i))}))')
    routepath=ROOT/'routing.json'
    if routepath.exists():
        routing=json.loads(routepath.read_text())
        if seed:
            routing['tracks']=[]
            routing['vias']=[]
        for i,t in enumerate(routing['tracks']):
            out.append(f'(segment (start {t["x1"]} {t["y1"]}) (end {t["x2"]} {t["y2"]}) (width {t["width"]}) (layer "{t["layer"]}") (net {nets[t["net"]]}) (uuid {uid("track"+str(i))}))')
        for i,v in enumerate(routing['vias']):
            if v.get('seed'): continue
            if not 0 < v.get('drill',.3) < v.get('size',.6):
                raise ValueError(f'Invalid via drill in routing.json: {v}')
            out.append(f'(via (at {v["x"]} {v["y"]}) (size {v.get("size",.6)}) (drill {v.get("drill",.3)}) (layers "F.Cu" "B.Cu") (net {nets[v["net"]]}) (uuid {uid("via"+str(i))}))')
    out.append(')'); (ROOT/('vga4-routing-base.kicad_pcb' if seed else 'vga4.kicad_pcb')).write_text('\n'.join(out)+'\n')
    (ROOT/'fp-lib-table').write_text('(fp_lib_table (lib (name "VGA_Switch4")(type "KiCad")(uri "${KIPRJMOD}/footprints/VGA_Switch4.pretty")(options "")(descr "Verified part-specific local footprints")))\n')
    pro={'meta':{'filename':'vga4.kicad_pro','version':1},'board':{'design_settings':{'rules':{'min_clearance':.3,'min_track_width':.3,'min_via_diameter':1.4,'min_through_hole_diameter':.9,'min_hole_clearance':.3,'min_copper_edge_clearance':.5}}},'net_settings':{'classes':[{'name':'Default','clearance':.3,'track_width':.3,'via_diameter':1.4,'via_drill':.9,'microvia_diameter':.3,'microvia_drill':.1,'bus_width':12,'wire_width':6,'schematic_color':'rgba(0, 0, 0, 0.000)','pcb_color':'rgba(0, 0, 0, 0.000)'}],'version':3}}
    (ROOT/'vga4.kicad_pro').write_text(json.dumps(pro,indent=2)+'\n')
    with (ROOT/'bom.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['References','Quantity','Value','Manufacturer part number','Footprint','Assembly type'])
        groups={}
        for p in parts:
            if p['group']=='mechanical': continue
            key=(p['value'],p['mpn'],p['footprint']); groups.setdefault(key,[]).append(p['ref'])
        for key,refs in groups.items():
            category='PCB FEATURE / WIRE TERMINATION' if key[1]=='WIRE-SOLDER-PADS' else 'HARNESS ASSEMBLY (materials below)' if key[1].startswith('CUSTOM-PANEL') else 'SMD COMPONENT'
            w.writerow([','.join(refs),len(refs),*key,category])
        rivets=2+sum(not v.get('seed') for v in json.loads(routepath.read_text())['vias']) if routepath.exists() else 2
        w.writerow(['RV1-RV'+str(rivets),rivets,'EasyContac rivet: 0.6 mm ID / 0.8 mm OD','SHOP STOCK - verify length for actual board thickness','0.9 mm drill / 1.4 mm land','INSTALL AND SOLDER BOTH FACES'])
        w.writerow(['J1-J5 socket materials',5,'HD15 female panel solder-cup socket','180-015-203L001','Panel-mounted','HARNESS MATERIAL'])
        w.writerow(['J1-J5 RGB cable materials',15,'75-ohm miniature coax sections','Select length / wire size for enclosure','External harness','HARNESS MATERIAL'])
        w.writerow(['J1-J5 hardware',5,'Panel hardware and cable-retaining jackpost sets','Select for panel thickness','Panel-mounted','HARNESS MATERIAL'])
        w.writerow(['J1-J5 strain relief',5,'Independent harness strain-relief sets','Select for enclosure','Enclosure-mounted','HARNESS MATERIAL'])
        w.writerow(['Wiring',1,'Signal/control/power wire and insulation allowance','Select for harness lengths','External wiring','ASSEMBLY MATERIAL'])
    with (ROOT/'placement.csv').open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['Ref','Value','X_mm','Y_mm','Rotation_deg','Side'])
        for p in parts: w.writerow([p['ref'],p['value'],p['x'],p['y'],p['rotation'],'Top'])
    with (ROOT/'harness-land-map.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['PCB land','Signal','Net','X_mm','Y_mm','Wire instruction'])
        for p in parts:
            if not p['ref'].startswith('J'):continue
            for a in sorted(p['pads'],key=lambda a:int(a['num'])):
                pin=p['pins'][a['num']];x,y=xy(p,a['x'],a['y'])
                w.writerow([p['ref']+'.'+a['num'],pin['name'],pin['net'] or 'NC',x,y,'Leave unwired / insulate' if pin['net'] is None else 'Connect per HARNESS.md'])
    print(f'Wrote PCB: {len(parts)} footprints, {len(nets)} nets')
if __name__=='__main__':main()
