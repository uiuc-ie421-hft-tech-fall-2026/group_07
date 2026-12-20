"""Readable, numbered assembly and copper review SVGs from the saved PCB."""
import json
from html import escape
from pathlib import Path
import pcbnew as k
ROOT=Path(__file__).resolve().parents[1]
b=k.LoadBoard(str(ROOT/'vga4.kicad_pcb'))
design=json.loads((ROOT/'design.json').read_text())
parts={p['ref']:p for p in design['parts']}
width,height=design['board']['width'],design['board']['height']
scale=min(1024/width,1088/height)
mm=k.ToMM
for copper in (False,True):
    out=['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="1240" viewBox="0 0 1120 1240">',
         '<rect width="1120" height="1240" fill="#ffffff"/>',
         '<style>text{font-family:Arial,sans-serif;fill:#142b3b}</style>',
         '<text x="40" y="36" font-size="25" font-weight="bold">VGA 4:1 NO ESD — '+('copper review' if copper else 'assembly drawing')+'</text>',
         '<text x="40" y="65" font-size="17">DRAFT • thickness / shop size unconfirmed • top view • no printed silkscreen</text>',
         f'<g transform="translate(48,95) scale({scale})">',
         f'<rect width="{width}" height="{height}" fill="#f8fafb" stroke="#263d4c" stroke-width=".15"/>']
    if copper:
        for layer,color in [(k.B_Cu,'#267bbe'),(k.F_Cu,'#c44236')]:
            for t in b.GetTracks():
                if isinstance(t,k.PCB_VIA) or t.GetLayer()!=layer:continue
                a,z=t.GetStart(),t.GetEnd()
                out.append(f'<path d="M {mm(a.x)} {mm(a.y)} L {mm(z.x)} {mm(z.y)}" fill="none" stroke="{color}" stroke-width="{mm(t.GetWidth())}"/>')
    for f in b.GetFootprints():
        ref=f.GetReference();p=parts[ref];pos=f.GetPosition();x,y=mm(pos.x),mm(pos.y)
        angle=-f.GetOrientationDegrees(); x0,y0,x1,y1=p['body']
        if p['group'] not in ('inputs','output','mechanical') and not p.get('distributed_lands'):
            out.append(f'<g transform="translate({x},{y}) rotate({angle})"><rect x="{x0}" y="{y0}" width="{x1-x0}" height="{y1-y0}" fill="none" stroke="#4b5c68" stroke-width=".13"/></g>')
        for pad in f.Pads():
            pos=pad.GetPosition();px,py=mm(pos.x),mm(pos.y);w,h=mm(pad.GetSize().x),mm(pad.GetSize().y)
            fill='#83cdb6' if pad.GetNetname()=='/GND' else '#f2cb85' if not pad.GetNetname().startswith('unconnected-') else '#d8dde1'
            out.append(f'<g transform="translate({px},{py}) rotate({-pad.GetOrientationDegrees()})">')
            if pad.GetShape()==k.PAD_SHAPE_CIRCLE:out.append(f'<circle r="{w/2}" fill="{fill}" stroke="#52616b" stroke-width=".08"/>')
            else:out.append(f'<rect x="{-w/2}" y="{-h/2}" width="{w}" height="{h}" fill="{fill}" stroke="#52616b" stroke-width=".08"/>')
            if pad.GetDrillSize().x:out.append(f'<circle r="{mm(pad.GetDrillSize().x)/2}" fill="#ffffff"/>')
            out.append('</g>')
            if ref.startswith('J'):
                out.append(f'<text x="{px}" y="{py+.22}" text-anchor="middle" font-size=".62">{ref}.{escape(pad.GetNumber())}</text>')
            elif ref.startswith(('U','Q')):
                shift=-1.25 if px<x else 1.25
                out.append(f'<text x="{px+shift}" y="{py+.2}" text-anchor="middle" font-size=".65">{escape(pad.GetNumber())}</text>')
        if p['group']=='esd':tx,ty=x,y+2.4
        elif ref.startswith('C') or ref.startswith('R'):tx,ty=x,y-2.4
        else:tx,ty=x,y+y0-1.2
        if p['group']=='mechanical':tx,ty=x,y+4
        if ref=='D32':tx,ty=113,77
        if ref not in ('J1','J2','J3','J4'):
            out.append(f'<text x="{tx}" y="{ty}" text-anchor="middle" font-size="1.25" font-weight="bold">{ref}</text>')
        if p['group'] in ('inputs','output'):
            if ref in ('J1','J3'):
                label='INPUTS '+ref[1:]+' / '+str(int(ref[1:])+1)
                out.append(f'<text x="35" y="{6 if ref=="J1" else 72}" text-anchor="middle" font-size="1.8" font-weight="bold">{label}</text>')
            elif ref=='J5':out.append('<text x="111" y="69" text-anchor="middle" font-size="1.8" font-weight="bold">OUTPUT J5</text>')
    for i,v in enumerate(sorted((v for v in b.GetTracks() if isinstance(v,k.PCB_VIA)),key=lambda v:(v.GetPosition().y,v.GetPosition().x)),1):
        if not isinstance(v,k.PCB_VIA):continue
        pos=v.GetPosition();color='#178f66' if v.GetNetname()=='/GND' else '#6f4ea7'
        out.append(f'<circle cx="{mm(pos.x)}" cy="{mm(pos.y)}" r="{mm(v.GetWidth(k.F_Cu))/2}" fill="#ffffff" stroke="{color}" stroke-width=".14"/>')
        if not copper:
            vx,vy=mm(pos.x),mm(pos.y)
            left=any(p['ref'].startswith('U') and 0<p['x']-vx<8 and abs(p['y']-vy)<7 for p in parts.values())
            out.append(f'<text x="{vx-1 if left else vx+1}" y="{vy-.6}" text-anchor="{"end" if left else "start"}" font-size=".7">RV{i}</text>')
    out += ['</g>', '<text x="40" y="1210" font-size="16">Green pads: ground • gray pads: unused • rings: rivets • see BOM for values and harness guide for wiring</text>', '</svg>']
    name='copper-review' if copper else 'assembly'
    (ROOT/f'preview/{name}.svg').write_text('\n'.join(out)+'\n')
print('Wrote numbered assembly and combined outer-copper review SVGs; ground pours hidden in review.')
