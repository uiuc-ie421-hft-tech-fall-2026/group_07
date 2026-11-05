"""Render review diagrams, not fabrication templates or confirmed chassis CAD."""
from pathlib import Path
from html import escape

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'preview'
COLORS=['#2d6fbc','#17836c','#9462b4','#bf7425']


def begin(width,height,title,subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            f'<rect width="{width}" height="{height}" fill="#f6f8fb"/>',
            '<style>text{font-family:Arial,sans-serif;fill:#172d42} .small{font-size:15px} .label{font-size:19px;font-weight:bold}</style>',
            f'<text x="36" y="42" font-size="28" font-weight="bold">{escape(title)}</text>',
            f'<text x="36" y="72" class="small">{escape(subtitle)}</text>']


def text(out,x,y,value,cls='small',**attributes):
    attrs=' '.join(f'{k.replace("_","-")}="{v}"' for k,v in attributes.items())
    out.append(f'<text x="{x}" y="{y}" class="{cls}" {attrs}>{escape(value)}</text>')


def architecture():
    out=begin(1200,800,'16 VGA inputs → one capture output',
              'Five identical two-layer PCBs • nine GPIO controls • no external ESD clamps')
    out.append('<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8" fill="#566c82"/></marker></defs>')
    for i,color in enumerate(COLORS):
        y=118+i*123
        out.append(f'<rect x="35" y="{y}" width="230" height="90" rx="10" fill="white" stroke="{color}" stroke-width="2"/>')
        text(out,55,y+33,f'REAR INPUTS {4*i+1}–{4*i+4}','label')
        text(out,55,y+61,'Panel-mounted HD15 sockets')
        out.append(f'<path d="M265,{y+45} H333" fill="none" stroke="{color}" stroke-width="3"/>')
        out.append(f'<rect x="333" y="{y}" width="245" height="90" rx="10" fill="white" stroke="{color}" stroke-width="2"/>')
        text(out,352,y+30,f'B{i+1} · 4:1 bank PCB','label')
        text(out,352,y+55,'Select: S1/S0 · two switch stages')
        text(out,352,y+77,f'Enable: EN_B{i+1} · 49 rivets')
        end_y=267+i*50
        out.append(f'<path d="M578,{y+45} H{610+i*15} V{end_y} H719" fill="none" stroke="{color}" stroke-width="3" marker-end="url(#arrow)"/>')
    out.append('<rect x="720" y="227" width="230" height="240" rx="12" fill="white" stroke="#172d42" stroke-width="2"/>')
    text(out,740,258,'M1 · final 4:1 PCB','label')
    text(out,740,286,'Select: S3/S2')
    text(out,740,312,'Enable: EN_OUT')
    text(out,740,348,'Two additional switch stages')
    text(out,740,378,'49 rivets')
    text(out,740,426,'Only selected bank enabled')
    out.append('<path d="M950,345 H999" stroke="#172d42" stroke-width="3" marker-end="url(#arrow)"/>')
    out.append('<rect x="1000" y="282" width="163" height="130" rx="10" fill="#e4edf7"/>')
    text(out,1014,315,'VGA OUTPUT','label')
    text(out,1014,345,'External converter')
    text(out,1014,369,'and Pi capture')
    out.append('<rect x="35" y="645" width="1128" height="119" rx="12" fill="#e6edf4"/>')
    for y,line in [(673,'All seven signals are switched: R, G, B, HS, VS, SDA and SCL. RGB uses individual 75-ohm coax sections.'),
                   (699,'Four internal links have NO pin-9 wire. Supply each PCB at J6 from common regulated 5 V; join grounds.'),
                   (725,'Selected video crosses four switch elements. DDC/EDID reaches only the selected server in this version.'),
                   (751,'PCB geometry is checked; four-stage VGA performance and actual chassis fit still require qualification.')]:text(out,53,y,line)
    out.append('</svg>');(OUT/'system-overview.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


def panel():
    out=begin(1200,640,'Rear-panel concept: two rows of eight VGA inputs',
              'PROVISIONAL 2U arrangement • enclosure dimensions unconfirmed • not a cutting/drilling template')
    out.append('<g transform="translate(45,125) scale(3)">')
    out.append('<rect width="370" height="80" rx="2" fill="#dce3e9" stroke="#405870" stroke-width=".5"/>')
    for row in range(2):
        for col in range(8):
            number=row*8+col+1;x=35+col*40;y=24+row*32;color=COLORS[(number-1)//4]
            # 38 x 26 mm is a reserved hood envelope, not a measured connector.
            out.append(f'<rect x="{x-19}" y="{y-13}" width="38" height="26" rx="2" fill="none" stroke="#718091" stroke-width=".3" stroke-dasharray="1,1"/>')
            out.append(f'<rect x="{x-15.4}" y="{y-6.5}" width="30.8" height="13" rx="2" fill="white" stroke="{color}" stroke-width=".6"/>')
            out.append(f'<path d="M{x-9},{y-4} H{x+9} L{x+7.5},{y+4} H{x-7.5} Z" fill="#203044"/>')
            for r in range(3):
                for c in range(5):out.append(f'<circle cx="{x-5.5+c*2.7+(r%2)*.6}" cy="{y-2.4+r*2.4}" r=".42" fill="white"/>')
            out.append(f'<text x="{x}" y="{y-9}" text-anchor="middle" font-size="3.5" font-weight="bold">{number:02d}</text>')
    out.append('</g>')
    for y,line in [(407,'Illustrative panel insert: 370 × 80 mm. Socket centers: 40 mm horizontally and 32 mm vertically.'),
                   (438,'Dashed boxes reserve an assumed 38 × 26 mm cable-hood envelope. Measure your actual plugs and thumbscrews.'),
                   (469,'Sockets bolt to the panel; short harnesses run to the bank PCBs. The single VGA output can sit on the front.'),
                   (500,'A generic motherboard I/O-shield opening is not assumed. A populated server needs its own measured panel design.'),
                   (550,'1U is not claimed to fit this arrangement. Rework port orientation and hood access after selecting an enclosure.'),
                   (581,'Follow the selected Amphenol drawing for the actual flange, cutouts and mounting holes.')]:text(out,45,y,line)
    out.append('</svg>');(OUT/'rear-panel-concept.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


def enclosure():
    out=begin(1200,1040,'PCB arrangement envelope — preliminary top view',
              'Five 135 × 145 mm boards at one level • shows space requirement, not an approved chassis layout')
    out.append('<g transform="translate(80,155) scale(2.35)">')
    out.append('<rect x="-10" y="-20" width="445" height="345" fill="#e7ecf1" stroke="#758699" stroke-dasharray="3,2"/>')
    positions=[('B1',0,0,COLORS[0]),('B2',145,0,COLORS[1]),('B3',0,155,COLORS[2]),('B4',145,155,COLORS[3]),('M1',290,77.5,'#172d42')]
    for name,x,y,color in positions:
        out.append(f'<rect x="{x}" y="{y}" width="135" height="145" fill="white" stroke="{color}" stroke-width="1"/>')
        out.append(f'<text x="{x+67.5}" y="{y+60}" text-anchor="middle" font-size="12" font-weight="bold">{name}</text>')
        out.append(f'<text x="{x+67.5}" y="{y+76}" text-anchor="middle" font-size="6">135 × 145 mm</text>')
        out.append(f'<text x="{x+67.5}" y="{y+89}" text-anchor="middle" font-size="5">49 rivets / two layers</text>')
    out.append('</g>')
    for y,line in [(125,'REAR PANEL — allow additional space for solder cups, cable bends and strain relief'),
                   (940,'Board-only bounding envelope: 425 × 300 mm with 10 mm inter-board gaps. Supports and wiring need extra room.'),
                   (971,'This uses 245 rivets across five boards; no individual PCB exceeds 50. The sockets do not sit on the PCB edges.'),
                   (1002,'Confirm usable chassis dimensions, host hardware clearance and cable lengths before freezing placement.')]:text(out,45,y,line)
    out.append('</svg>');(OUT/'pcb-envelope.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


if __name__=='__main__':
    architecture();panel();enclosure()
    print('Wrote system diagram and provisional panel/PCB-envelope drawings')
