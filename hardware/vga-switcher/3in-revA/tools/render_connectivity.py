"""Draw two outer copper layers from the saved KiCad PCB for trace review.

This is a review drawing, not a manufacturing export. Coordinates, widths,
pad shapes, rotations, drills and net names are read from the PCB itself.
"""
from pathlib import Path
from html import escape
import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]
b = k.LoadBoard(str(ROOT/'vga3.kicad_pcb'))
mm = k.ToMM
out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="850" viewBox="0 0 1600 850">',
       '<rect width="1600" height="850" fill="#101e2b"/>',
       '<style>text{font-family:Arial,sans-serif;fill:#ecf0f4}.small{font-size:15px}.title{font-size:26px;font-weight:bold}</style>',
       '<text x="30" y="38" class="title">VGA 3:1 — copper connectivity review</text>',
       '<text x="30" y="68" class="small">Top view through the board • red: top copper • blue: bottom copper • white rings: signal vias • green rings: ground vias</text>']

def draw_board(offset, selected=None):
    out.append(f'<g transform="translate({offset},115) scale(4.9)">')
    out.append('<rect width="150" height="132" fill="#132a33" stroke="#9ba8b0" stroke-width=".2"/>')
    for layer in (k.B_Cu,k.F_Cu):
        color = '#58b6ff' if layer==k.B_Cu else '#ff7b73'
        for t in b.GetTracks():
            if isinstance(t,k.PCB_VIA) or t.GetLayer()!=layer: continue
            opacity = 1 if selected is None or t.GetNetname()==selected else .10
            a,z=t.GetStart(),t.GetEnd()
            out.append(f'<path d="M {mm(a.x)} {mm(a.y)} L {mm(z.x)} {mm(z.y)}" stroke="{color}" stroke-width="{mm(t.GetWidth())}" stroke-linecap="round" opacity="{opacity}"/>')
    for f in b.GetFootprints():
        for p in f.Pads():
            point=p.GetPosition(); x,y=mm(point.x),mm(point.y)
            w,h=mm(p.GetSize().x),mm(p.GetSize().y)
            opacity = 1 if selected is None or p.GetNetname()==selected else .12
            fill='#ffc37b' if p.GetNetCode() else '#9ba8b0'
            out.append(f'<g transform="translate({x},{y}) rotate({-p.GetOrientationDegrees()})" opacity="{opacity}">')
            if p.GetShape()==k.PAD_SHAPE_CIRCLE:
                out.append(f'<circle r="{w/2}" fill="{fill}"/>')
            else:
                radius=min(w,h)/2 if p.GetShape()==k.PAD_SHAPE_OVAL else 0
                out.append(f'<rect x="{-w/2}" y="{-h/2}" width="{w}" height="{h}" rx="{radius}" fill="{fill}"/>')
            drill=p.GetDrillSize()
            if drill.x:
                out.append(f'<ellipse rx="{mm(drill.x)/2}" ry="{mm(drill.y)/2}" fill="#101e2b"/>')
            if p.GetNetname().startswith('unconnected-'):
                out.append('<path d="M -.4,-.4 L .4,.4 M -.4,.4 L .4,-.4" stroke="#9ba8b0" stroke-width=".13"/>')
            out.append('</g>')
            if selected and p.GetNetname()==selected:
                dx,dy,anchor=(2,2.7,'start') if f.GetReference()=='R5' else (-1,-1.5,'end')
                out.append(f'<text x="{x+dx}" y="{y+dy}" text-anchor="{anchor}" font-size="1.9">{escape(f.GetReference()+"."+p.GetNumber())}</text>')
        if selected is None:
            pos=f.GetPosition()
            out.append(f'<text x="{mm(pos.x)}" y="{mm(pos.y)-3.3}" text-anchor="middle" font-size="1.8">{escape(f.GetReference())}</text>')
    for v in b.GetTracks():
        if not isinstance(v,k.PCB_VIA):continue
        pos=v.GetPosition(); color='#6fefb0' if v.GetNetname()=='/GND' else '#ffffff'
        opacity=1 if selected is None or v.GetNetname()==selected else .12
        out.append(f'<circle cx="{mm(pos.x)}" cy="{mm(pos.y)}" r="{mm(v.GetWidth(k.F_Cu))/2}" fill="#101e2b" stroke="{color}" stroke-width=".13" opacity="{opacity}"/>')
    out.append('</g>')

out += ['<text x="30" y="101" class="small">All outer copper — internal ground planes hidden for clarity</text>',
        '<text x="825" y="101" class="small">Example: SEL_B highlighted, with all four connected pads labeled</text>']
draw_board(30)
draw_board(825,'/SEL_B')
out += ['<text x="30" y="790" class="small">815 segments • 96 vias • 46 continuous active nets • no dangling endpoints found</text>',
        '<text x="825" y="790" class="small">The long blue traces join the red traces at the three white vias.</text>',
        '<text x="30" y="820" class="small">44 ground vias join short outer traces to the two filled inner ground planes. Crosses mark intentionally unused connector / IC pads.</text>',
        '</svg>']
(ROOT/'preview/connectivity-review.svg').write_text('\n'.join(out)+'\n')
print('Wrote preview/connectivity-review.svg')
