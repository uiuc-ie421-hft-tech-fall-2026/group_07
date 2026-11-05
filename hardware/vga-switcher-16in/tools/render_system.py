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
              'VGA subsystem only • USB keyboard/mouse + virtual-media selector required separately; not yet designed')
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


def panel_2u():
    out=begin(1200,640,'2U fallback: 16 VGA inputs and rear USB cable entry',
              '2U FALLBACK arrangement • enclosure dimensions unconfirmed • not a cutting/drilling template')
    out.append('<g transform="translate(40,125) scale(2.7)">')
    out.append('<rect width="415" height="80" rx="2" fill="#dce3e9" stroke="#405870" stroke-width=".5"/>')
    for row in range(2):
        for col in range(8):
            number=row*8+col+1;x=25+col*40;y=24+row*32;color=COLORS[(number-1)//4]
            # 38 x 26 mm is a reserved hood envelope, not a measured connector.
            out.append(f'<rect x="{x-19}" y="{y-13}" width="38" height="26" rx="2" fill="none" stroke="#718091" stroke-width=".3" stroke-dasharray="1,1"/>')
            out.append(f'<rect x="{x-15.4}" y="{y-6.5}" width="30.8" height="13" rx="2" fill="white" stroke="{color}" stroke-width=".6"/>')
            out.append(f'<path d="M{x-9},{y-4} H{x+9} L{x+7.5},{y+4} H{x-7.5} Z" fill="#203044"/>')
            for r in range(3):
                for c in range(5):out.append(f'<circle cx="{x-5.5+c*2.7+(r%2)*.6}" cy="{y-2.4+r*2.4}" r=".42" fill="white"/>')
            out.append(f'<text x="{x}" y="{y-9}" text-anchor="middle" font-size="3.5" font-weight="bold">{number:02d}</text>')
    out.append('<rect x="350" y="18" width="50" height="44" rx="3" fill="#d8ece5" stroke="#17836c" stroke-width=".5"/>')
    out.append('<text x="375" y="37" text-anchor="middle" font-size="4">16 USB leads</text>')
    out.append('<text x="375" y="45" text-anchor="middle" font-size="3">entry reservation</text>')
    out.append('</g>')
    for y,line in [(407,'Illustrative region: 415 × 80 mm. VGA centers: 40 × 32 mm pitch. Right: 50 × 44 mm USB-entry reservation.'),
                   (438,'Dashed boxes reserve an assumed 38 × 26 mm cable-hood envelope. Measure your actual plugs and thumbscrews.'),
                   (469,'Sockets bolt to the panel; short harnesses run to the bank PCBs. The single VGA output can sit on the front.'),
                   (500,'Sixteen numbered captive USB-A leads exit at the rear; the separate USB selector hardware is not yet designed.'),
                   (550,'Fallback if the vertical 1U sockets or actual cable hoods do not fit. Chassis depth still needs checking.'),
                   (581,'Follow the selected Amphenol drawing for the actual flange, cutouts and mounting holes.')]:text(out,45,y,line)
    out.append('</svg>');(OUT/'rear-panel-2u.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


def panel():
    out=begin(1200,630,'1U target: 16 VGA inputs + 16 captive USB leads',
              'Dedicated chassis preferred • actual cable fit unverified • not a cutting/drilling template')
    out.append('<g transform="translate(40,150) scale(2.7)">')
    out.append('<rect width="415" height="43.7" rx="1" fill="#dce3e9" stroke="#405870" stroke-width=".5"/>')
    for i in range(16):
        x=14+24*i;y=21.85;color=COLORS[i//4]
        out.append(f'<rect x="{x-11}" y="{y-19}" width="22" height="38" rx="1" fill="none" stroke="#718091" stroke-width=".3" stroke-dasharray="1,1"/>')
        out.append(f'<g transform="translate({x},{y}) rotate(90)">')
        out.append(f'<rect x="-15.4" y="-6.5" width="30.8" height="13" rx="2" fill="white" stroke="{color}" stroke-width=".6"/>')
        out.append('<path d="M-9,-4 H9 L7.5,4 H-7.5 Z" fill="#203044"/>')
        for r in range(3):
            for c in range(5):out.append(f'<circle cx="{-5.5+c*2.7+(r%2)*.6}" cy="{-2.4+r*2.4}" r=".42" fill="white"/>')
        out.append('</g>')
        out.append(f'<text x="{x}" y="52" text-anchor="middle" font-size="4" font-weight="bold">{i+1:02d}</text>')
    out.append('<rect x="388" y="5.85" width="24" height="32" rx="2" fill="#d8ece5" stroke="#17836c" stroke-width=".5"/>')
    out.append('<text x="400" y="19" text-anchor="middle" font-size="3">USB</text>')
    out.append('<text x="400" y="25" text-anchor="middle" font-size="3">×16</text>')
    out.append('<text x="400" y="52" text-anchor="middle" font-size="3">LEADS</text>')
    out.append('</g>')
    for y,line in [(330,'Illustrative region: 415 × 43.7 mm. VGA pitch: 24 mm. USB cable-entry allocation: 24 × 32 mm at right.'),
                   (365,'Dashed outlines: assumed rotated hood + screw envelope of 22 × 38 mm. These are NOT measured cable sizes.'),
                   (400,'Only 2 mm between assumed hoods: trial-fit plugs, thumbscrew access and the actual sixteen-cable entry hardware.'),
                   (435,'Label USB leads 01–16 to match VGA. All USB-A plugs connect to servers; provide individual internal strain relief.'),
                   (480,'USB supports keyboard/mouse + virtual media as a requirement; the USB selector circuit and PCB are not yet designed.'),
                   (520,'Keep the single VGA output on the front. No gland or cutouts selected; use 2U if actual parts fail this fit check.'),
                   (560,'The boards use a deep, two-column floor plan. Verify internal depth and height before selecting the enclosure.')]:text(out,40,y,line)
    out.append('</svg>');(OUT/'rear-panel-concept.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


def enclosure():
    out=begin(1200,1050,'1U PCB floor plan — two columns, three rows',
              'All five 135 × 145 mm boards rotated 90° • top view • no measured chassis or harness routing yet')
    out.append('<g transform="translate(85,140) scale(1.6)">')
    out.append('<rect width="330" height="500" fill="#e7ecf1" stroke="#758699" stroke-dasharray="3,2"/>')
    out.append('<text x="165" y="24" text-anchor="middle" font-size="9">REAR: 50 mm wiring allowance</text>')
    positions=[('B1',15,50,COLORS[0]),('B2',170,50,COLORS[1]),('B3',15,195,COLORS[2]),('B4',170,195,COLORS[3]),('M1',15,340,'#172d42')]
    for name,x,y,color in positions:
        out.append(f'<rect x="{x}" y="{y}" width="145" height="135" fill="white" stroke="{color}" stroke-width="1"/>')
        out.append(f'<text x="{x+72.5}" y="{y+51}" text-anchor="middle" font-size="15" font-weight="bold">{name}</text>')
        out.append(f'<text x="{x+72.5}" y="{y+72}" text-anchor="middle" font-size="8">145 across × 135 deep</text>')
        out.append(f'<text x="{x+72.5}" y="{y+90}" text-anchor="middle" font-size="7">49 rivets / two layers</text>')
    out.append('<text x="242.5" y="395" text-anchor="middle" font-size="10">Unallocated space</text>')
    out.append('<text x="242.5" y="414" text-anchor="middle" font-size="7">USB/Pi/capture fit unverified</text>')
    out.append('<text x="165" y="490" text-anchor="middle" font-size="8">FRONT: 25 mm wiring allowance</text>')
    out.append('</g>')
    for y,line in [(175,'BOARD ENVELOPE: 300 × 425 mm'),
                   (210,'10 mm between boards; 15 mm side margins.'),
                   (260,'RESERVED CLEAR FLOOR: 330 × 500 mm'),
                   (295,'Rear-panel region requires more width.'),
                   (330,'Nominal rack width is not usable internal width.'),
                   (380,'Preliminary height budget: 27.6 mm'),
                   (415,'6 mm standoff + 1.6 mm PCB + 20 mm above.'),
                   (450,'Check actual rivets, cables, lid and supports.'),
                   (500,'16 VGA + 16 USB leads at the rear.'),
                   (535,'Some input harnesses cross the rear bank row.'),
                   (570,'No detailed harness routes are shown.'),
                   (620,'Measure longest coax paths and bench-test'),
                   (650,'two cascaded modules at those lengths.'),
                   (700,'The unused position is not a confirmed'),
                   (730,'USB selector / Pi / converter mount.'),
                   (790,'2U fallback keeps these floor requirements'),
                   (820,'unless the board placement is redesigned.')]:text(out,650,y,line)
    text(out,45,995,'Planning dimensions only. Select the chassis and actual cables before freezing mounting holes or panel machining.')
    out.append('</svg>');(OUT/'pcb-envelope.svg').write_text('\n'.join(out)+'\n',encoding='utf-8')


if __name__=='__main__':
    architecture();panel();panel_2u();enclosure()
    print('Wrote system diagram, 1U target, 2U fallback and PCB floor plan')
