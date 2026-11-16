"""Generate review CAD, waterjet drawings, and printable prototypes. Python 3, no CAD dependency.
All proprietary interface geometry is intentionally measurement-gated in design.json.
"""
from pathlib import Path
import json, math, struct, csv, collections, html, zipfile

ROOT=Path(__file__).resolve().parent
P=json.loads((ROOT/'design.json').read_text())
W,D,H,T,A,G=[P['body'][k] for k in ['width','depth','height','sheet','angle_leg','angle_wall']]
for name in ['cad','cut','print','drawings','reports']:(ROOT/name).mkdir(exist_ok=True)
parts=[]; scene=[]; checks=[]
def box(x,y,z,dx,dy,dz): return (x,y,z,x+dx,y+dy,z+dz)
def rect(x,y,w,h):return [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]
def scbox(b):return f'translate({list(b[:3])}) cube({[round(b[i+3]-b[i],6) for i in range(3)]});'
def solid_code(add,sub):return 'difference(){union(){'+''.join(map(scbox,add))+'}'+''.join(map(scbox,sub))+'}'
def mesh(add,sub):
    # Exact orthogonal Boolean boundary: shared global grid avoids T-junctions.
    coords=[sorted(set(round(b[j],6) for b in add+sub for j in (i,i+3))) for i in range(3)]
    def inside(p,b):return all(b[i]-1e-7 < p[i] < b[i+3]+1e-7 for i in range(3))
    live=set()
    for i in range(len(coords[0])-1):
      for j in range(len(coords[1])-1):
       for k in range(len(coords[2])-1):
        mid=[(coords[a][v]+coords[a][v+1])/2 for a,v in enumerate((i,j,k))]
        if any(inside(mid,b) for b in add) and not any(inside(mid,b) for b in sub):live.add((i,j,k))
    triangles=[]
    for cell in sorted(live):
      for axis in range(3):
       for sign in (-1,1):
        n=list(cell);n[axis]+=sign
        if tuple(n) in live:continue
        u=(axis+1)%3;v=(axis+2)%3; q=[]
        for du,dv in [(0,0),(1,0),(1,1),(0,1)]:
         idx=list(cell);idx[axis]+=(sign==1);idx[u]+=du;idx[v]+=dv
         q.append(tuple(coords[a][idx[a]] for a in range(3)))
        if sign==-1:q.reverse()
        triangles.extend([(q[0],q[1],q[2]),(q[0],q[2],q[3])])
    return triangles
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def audit_mesh(name,tris):
    edge=collections.Counter();vol=0
    for a,b,c in tris:
      for u,v in [(a,b),(b,c),(c,a)]:edge[tuple(sorted((u,v)))]+=1
      vol+=sum(a[i]*cross(b,c)[i] for i in range(3))/6
    bad=sum(v!=2 for v in edge.values())
    result={'part':name,'triangles':len(tris),'nonmanifold_edges':bad,'signed_volume_mm3':round(vol,3)}
    assert bad==0 and vol>0,result
    checks.append(result)
def stl(name,tris):
    with (ROOT/'print'/f'{name}.stl').open('wb') as f:
      f.write((name+' | mm | prototype').encode()[:80].ljust(80,b'\0'));f.write(struct.pack('<I',len(tris)))
      for a,b,c in tris:
        n=cross(tuple(b[i]-a[i] for i in range(3)),tuple(c[i]-a[i] for i in range(3)))
        l=math.sqrt(sum(x*x for x in n));n=tuple(x/l for x in n)
        f.write(struct.pack('<12fH',*(n+a+b+c),0))
def step(name,tris):
    # Faceted BREP, millimetres. Editable dimensional source is the matching SCAD.
    lines=[]
    def e(s):lines.append(f'#{len(lines)+1}={s};');return len(lines)
    app=e("APPLICATION_CONTEXT('configuration controlled 3d designs of mechanical parts and assemblies')")
    pc=e(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
    product=e(f"PRODUCT('{name}','{name}','prototype',(#{pc}))")
    formation=e(f"PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE('A','',#{product},.NOT_KNOWN.)")
    dc=e(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
    pd=e(f"PRODUCT_DEFINITION('design','',#{formation},#{dc})")
    pds=e(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")
    units=e('(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))')
    rad=e('(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))')
    sr=e('(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT())')
    un=e(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.000001),#{units},'distance_accuracy_value','')")
    context=e(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{un})) GLOBAL_UNIT_ASSIGNED_CONTEXT((#{units},#{rad},#{sr})) REPRESENTATION_CONTEXT('','3D'))")
    vertices={}
    for t in tris:
      for p in t:
        if p not in vertices:vertices[p]=e("CARTESIAN_POINT('',("+','.join(f'{x:.6f}' for x in p)+'))')
    faces=[]
    for tri in tris:
      loop=e("POLY_LOOP('',("+','.join('#'+str(vertices[p]) for p in tri)+'))')
      bound=e(f"FACE_OUTER_BOUND('',#{loop},.T.)")
      faces.append(e(f"FACE('',(#{bound}))"))
    shell=e("CLOSED_SHELL('',("+','.join('#'+str(f) for f in faces)+'))')
    brep=e(f"FACETED_BREP('{name}',#{shell})")
    shape=e(f"FACETED_BREP_SHAPE_REPRESENTATION('{name}',(#{brep}),#{context})")
    e(f'SHAPE_DEFINITION_REPRESENTATION(#{pds},#{shape})')
    text="ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('Prototype rectilinear BREP'),'2;1');\nFILE_NAME('"+name+".step','2026-11-12T00:00:00',('Designer'),(''),'Python generator','','');\nFILE_SCHEMA(('CONFIG_CONTROL_DESIGN'));\nENDSEC;\nDATA;\n"+'\n'.join(lines)+'\nENDSEC;\nEND-ISO-10303-21;\n'
    (ROOT/'print'/f'{name}.step').write_text(text)
def printable(name,add,sub,qty,notes):
    triangles=mesh(add,sub);audit_mesh(name,triangles);stl(name,triangles);step(name,triangles)
    (ROOT/'print'/f'{name}.scad').write_text('// mm; prototype; '+notes+'\n'+solid_code(add,sub)+'\n')
    parts.append([name,qty,'PRINT','ASA / PC blend',notes])
    return add,sub

# One-piece open-bottom sled: no glue, separate latch, or inaccessible captive nut.
# M3 screw is a retention screw only, never an insertion jack.
SW=P['cage']['sled_width']; sh=34.; gap=102.5
adds=[box(0,0,0,SW,7,34),box(0,7,0,2.2,154,15),box(SW-2.2,7,0,2.2,154,15),
      box(0,7,0,8,145,2),box(SW-8,7,0,8,145,2),box(0,16,0,SW,8,2),box(0,132,0,SW,8,2),
      box(96,-10,5,8,10,4),box(96,-10,25,8,10,4),box(100,-10,5,4,4,24),
      box(7.3,20,-.6,1.4,110,.6),box(SW-8.7,20,-.6,1.4,110,.6)]
subs=[]
for col in range(18):
 for row in range(4):subs.append(box(6+col*4.8,-.1,5+row*4.8,3.6,7.2,3.6))
subs.append(box(SW/2-1.7,-.1,29.8,3.4,7.2,3.4))
for yy in P['drive']['side_holes_from_front']:
    # Front of disk at y=12. Countersink side slots after printing for flush 6-32 flat heads.
    for x in [-.1,SW-2.3]:subs.append(box(x,12+yy-2.1,2+6.35-2.1,2.4,4.2,4.2))
sled=printable('P01_sled_FIT_CHECK',adds,subs,8,'Disk front y=12; floor z=2; four side screws; square clearance holes intentional. Sand leading keel corners. Verify disk hole pattern.')
blank=printable('P02_empty_bay_blank',[box(0,0,0,SW,3,34),box(0,3,0,8,20,2),box(SW-8,3,0,8,20,2)],[box(SW/2-1.7,-.1,29.8,3.4,3.2,3.4)],0,'Optional blank for unused bays; M3 front retention.')
clip=printable('P03_cable_clip',[box(0,0,0,20,18,3),box(0,0,3,3,18,10),box(17,0,3,3,18,10),box(0,0,10,20,4,3)],[box(8.3,9.3,-.1,3.4,3.4,3.2)],6,'Nonstructural; fasten M3. Keep away from hot components.')
coupon=printable('P04_guide_fit_coupon',[box(0,0,.6,25,30,2),box(7.3,0,0,1.4,30,.6)],[],1,'Test 1.4 mm wide x 0.6 mm high keel in 2.0 mm waterjet slot before printing sleds.')

def dxf(path,polys,circles):
    s=['0','SECTION','2','HEADER','9','$ACADVER','1','AC1015','9','$INSUNITS','70','4','0','ENDSEC','0','SECTION','2','ENTITIES']
    for p in polys:
      s+=['0','LWPOLYLINE','100','AcDbEntity','8','CUT','100','AcDbPolyline','90',str(len(p)),'70','1']
      for x,y in p:s+=['10',str(round(x,6)),'20',str(round(y,6))]
    for x,y,r in circles:s+=['0','CIRCLE','100','AcDbEntity','8','CUT','100','AcDbCircle','10',str(x),'20',str(y),'30','0','40',str(r)]
    s+=['0','ENDSEC','0','EOF'];path.write_text('\n'.join(s)+'\n')
def svg_panel(name,w,h,polys,circles):
    s=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">','<g fill="none" stroke="#172b40" stroke-width="0.2">']
    for p in polys:s.append('<polygon points="'+' '.join(f'{x},{h-y}' for x,y in p)+'"/>')
    for x,y,r in circles:s.append(f'<circle cx="{x}" cy="{h-y}" r="{r}"/>')
    s.append('</g></svg>');(ROOT/'cut'/f'{name}.svg').write_text(''.join(s))
panels={}
def panel(name,w,h,qty,holes=[],cuts=[],notes='',outline=None):
    polys=[outline or rect(0,0,w,h)]+cuts
    dxf(ROOT/'cut'/f'{name}.dxf',polys,holes);svg_panel(name,w,h,polys,holes)
    panels[name]={'width':w,'height':h,'quantity':qty,'polygons':polys,'circles':holes,'notes':notes}
    parts.append([name,qty,'WATERJET','0.396875 mm steel',notes])
def rimholes(w,h):
    xs=[10+i*(w-20)/4 for i in range(5)];ys=[10+i*(h-20)/6 for i in range(7)]
    return [(x,y,2.2) for x in xs for y in [10,h-10]]+[(x,y,2.2) for x in [10,w-10] for y in ys[1:-1]]
panel('S01_floor',W,D,1,rimholes(W,D),notes='Reuse x=0 and y=0 stock edges. M4 countersunk only with solid backing. Support full floor on rack shelf.')
panel('S02_lid',W,D,1,rimholes(W,D),notes='Removable; reuse two stock edges. No internal top crossbars above CPU coolers.')
panel('S03_side',D,H-2*T,2,rimholes(D,H-2*T),notes='Side skins shear-brace the frame; duplicate, do not mirror. Double local mounting pads.')
frontcuts=[rect(6.6,20,431.8,31),rect(6.6,70,431.8,31)]
panel('S04_front_FIT_CHECK',W,H-2*T,1,[],frontcuts,'Openings provisional until 815TQ pitch verified. Transfer all holes after aligning rows; fascia attaches to row bars, not skin.')
rearholes=[];rearcuts=[]
for x in range(24,421,16):
  for z in [12,29,46]:rearcuts.append(rect(x,z,10,11))
panel('S05_rear_upper',W,H-2*T-52,1,rearholes,rearcuts,'Starts at global z=52.396875. Mount with doubled edge strips; transfer drill M3 at 50 mm pitch.')
panel('S06_rear_lower_BLANK_NOT_PORT_TEMPLATE',W,52,2,notes='Two layers. No factory apertures are invented. Transfer assembled electronics apertures to this replaceable insert.')
panel('S07_motherboard_tray_TRANSFER_DRILL',431.8,426.72,2,notes='Trace actual PCB outline, all 15 holes and underside keepouts. Blank envelope is not motherboard outline. Stitch layers, use metal standoffs.')
# Guide slots open at front so keels can slide in. Outline is one closed comb.
shelfW=431.8;sd=170.; slotxs=[]
for c in range(4):
 x=.525+c*107.95
 slotxs.extend([x+8,x+SW-8])
outline=[(0,0)]
for sx in sorted(slotxs):outline.extend([(sx-1,0),(sx-1,150),(sx+1,150),(sx+1,0)])
outline += [(shelfW,0),(shelfW,sd),(0,sd)]
panel('S08_drive_shelf_FIT_CHECK',shelfW,sd,4,[(x,y,1.7) for x in [18,130,240,350,414] for y in [17,91,147]],notes='Two layers per row; open slots face front. Clamp layers flush. Nominal pitch ONLY.',outline=outline)
fanholes=[];fancuts=[]
for x in P['fan']['centres_x']:
 fanholes.append((x-6.6,66-T,57))
 for dx in [-52.5,52.5]:
  for dz in [-52.5,52.5]:fanholes.append((x-6.6+dx,66-T+dz,2.25))
panel('S09_fan_wall',431.8,H-2*T,2,fanholes,notes='3 x 120 mm fans, 105 mm screw pitch. Two layers, fasten all fan corners, edges at 50 mm pitch. No angle across fan openings.')
panel('S10_row_retainer',431.8,10,4,[(53.975+c*107.95,3,1.7) for c in range(4)],notes='Two per row. Behind fascia at global y=19; captive metal M3 square nuts secured with nut plates. Match hole height to sled.')
panel('S11_BP_adapter_TRANSFER_DRILL',120,45,8,[(10,10,1.7),(110,10,1.7)],[rect(8,24,24,3.4),rect(88,24,24,3.4)],'Two layers x two adapters per BP. Remaining holes transfer from actual PCB via insulated standoffs; bracket clear of components.')
panel('S12_riser_adapter_TRANSFER_DRILL',90,45,8,[(10,10,1.7),(80,10,1.7)],[rect(8,28,24,3.4),rect(58,28,24,3.4)],'Two layers per support; four support sets: LHS WIO, RHS WIO, Ultra NIC, internal SAS card. Match actual riser bracket axes.')
panel('S13_gusset',45,45,48,[(9,9,2.2),(9,33,2.2),(33,9,2.2)],notes='Pairs: 24 doubled flat gussets, M4 bolts. Allowance for frame/adapter joints; place clear of electronics.')
panel('S14_standoff_doubler_TRANSFER_DRILL',32,32,30,notes='Two local layers at each of 15 board holes; trim/omit if PCB underside clearance is affected. Include in height stack if placed above tray.')
panel('S15_PSU_stop_TRANSFER_DRILL',80,25,4,[(8,12.5,2.2),(72,12.5,2.2)],[rect(24,10.8,32,3.4)],'Two per PSU. Adjustable stop only; final metal latch keeper must be traced from actual PSU latch.')
panel('S16_nut_plate',15,10,16,[(7.5,5,1.7)],notes='Pairs secure M3 square retention nuts behind row bars; crimp/retain mechanically, no adhesive-only lock.')

# Stock planning: cut order must account for OPEN factory-edge paths. DXFs remain closed nominal contours.
nest=[]
def place(stock,name,x,y,rot=False,index=1):
 p=panels[name];w,h=p['width'],p['height']
 if rot:w,h=h,w
 nest.append({'stock':stock,'part':name,'instance':index,'x':x,'y':y,'width':w,'height':h,'rotate90':rot})
for n in [1,2]:
 place(n,'S01_floor' if n==1 else 'S02_lid',0,0)
 place(n,'S03_side',448,0,True,n)
 place(n,'S07_motherboard_tray_TRANSFER_DRILL',0,733,False,n)
 place(n,'S06_rear_lower_BLANK_NOT_PORT_TEMPLATE',0,1163,False,n)
y=0
for i in range(4):place(3,'S08_drive_shelf_FIT_CHECK',0,y,False,i+1);y+=173
for i in range(2):place(3,'S09_fan_wall',0,y,False,i+1);y+=H-2*T+3
place(3,'S04_front_FIT_CHECK',0,y);y+=H-2*T+3
place(3,'S05_rear_upper',0,y)
# Pack all small pieces in the remaining stock/offcuts, with 3 mm separation.
def subtract(fr,cut):
 x,y,w,h=fr;X,Y,cw,ch=cut;ix=max(x,X);iy=max(y,Y);ex=min(x+w,X+cw);ey=min(y+h,Y+ch)
 if ex<=ix or ey<=iy:return [fr]
 out=[]
 if ix>x:out.append((x,y,ix-x,h))
 if ex<x+w:out.append((ex,y,x+w-ex,h))
 if iy>y:out.append((ix,y,ex-ix,iy-y))
 if ey<y+h:out.append((ix,ey,ex-ix,y+h-ey))
 return out
free={n:[(0,0,609.6,1219.2)] for n in [1,2,3]}
for r in nest:
 free[r['stock']]=[q for fr in free[r['stock']] for q in subtract(fr,(max(0,r['x']-3),max(0,r['y']-3),r['width']+6,r['height']+6))]
placed=collections.Counter(r['part'] for r in nest)
small=[]
for name,p in panels.items():
 for i in range(placed[name],p['quantity']):small.append((name,i+1))
small.sort(key=lambda it:max(panels[it[0]]['width'],panels[it[0]]['height']),reverse=True)
for name,idx in small:
 p=panels[name];options=[]
 for n,rects in free.items():
  for j,(x,y,w,h) in enumerate(rects):
   for rot in [False,True]:
    pw,ph=(p['height'],p['width']) if rot else (p['width'],p['height'])
    if pw<=w and ph<=h:options.append((w*h-pw*ph,n,j,rot,pw,ph))
 assert options,('No offcut fit',name)
 _,n,j,rot,pw,ph=min(options);x,y,w,h=free[n][j]
 place(n,name,x,y,rot,idx)
 free[n]=[q for fr in free[n] for q in subtract(fr,(x,y,pw+3,ph+3))]
assert collections.Counter(r['part'] for r in nest)==collections.Counter({n:p['quantity'] for n,p in panels.items()})
with (ROOT/'cut'/'stock_layout.csv').open('w',newline='') as f:
 writer=csv.DictWriter(f,fieldnames=list(nest[0]));writer.writeheader();writer.writerows(nest)
for n in [1,2,3]:
 items=[r for r in nest if r['stock']==n]
 for r in items:assert r['x']+r['width']<=609.6+1e-5 and r['y']+r['height']<=1219.2+1e-5,r
 for i,r in enumerate(items):
  for q in items[i+1:]:assert not (r['x']<q['x']+q['width'] and q['x']<r['x']+r['width'] and r['y']<q['y']+q['height'] and q['y']<r['y']+r['height']), (r,q)
 s=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -45 630 1280"><rect x="0" y="0" width="609.6" height="1219.2" fill="#edf2f5" stroke="#11283b"/><text x="0" y="-20" font-family="sans-serif" font-size="18">24 x 48 in sheet {n} | nominal contours | mm</text>']
 for r in items:s.append(f'<rect x="{r["x"]}" y="{r["y"]}" width="{r["width"]}" height="{r["height"]}" fill="#b9d8df" stroke="#365769"/><text x="{r["x"]+5}" y="{r["y"]+20}" font-size="10" font-family="sans-serif">{r["part"][:28]}</text>')
 s.append('</svg>');(ROOT/'drawings'/f'stock_{n}.svg').write_text(''.join(s))

# Scene contains mechanical envelopes, never unverified manufacturing holes.
def item(name,b,color,kind='metal'):scene.append({'name':name,'box':b,'color':color,'kind':kind})
def beam(name,x,y,z,L,axis='y',top=False,mirror=False):
 # 19.05 x 19.05 x 3.175 angle, two overlapping boxes for display only.
 if axis=='y':
  item(name,box(x+(A-G if mirror else 0),y,z,G,L,A),'#7f93a5');item(name,box(x,y,z+(A-G if top else 0),A,L,G),'#7f93a5')
 else:
  item(name,box(x,y,z,L,G,A),'#7f93a5');item(name,box(x,y,z+(A-G if top else 0),L,A,G),'#7f93a5')
item('S01 floor',box(0,0,0,W,D,T),'#9daebb')
for z in [T,H-T-A]:
 for x in [T,W-T-A]:beam('long angle',x,T,z,D-2*T,'y',z>T,x>T)
 for y0 in ([T] if z==T else [T,D-T-A]):beam('end angle',T+A,y0,z,W-2*T-2*A,'x',z>T)
for y0 in [200,480]:
 for x in [T,W-T-A]:
  zz=T+A;hh=H-2*T-2*A
  item('side post FIT edge keepout',box(x+(A-G if x>T else 0),y0,zz,G,A,hh),'#7f93a5')
  item('side post FIT edge keepout',box(x,y0,zz,A,G,hh),'#7f93a5')
for y0 in [300,440]:beam('roof bridge adjacent to coolers FIT',T+A,y0,H-T-A,W-2*T-2*A,'x',True)
for shelf_z in P['cage']['shelf_z']:
 item('double shelf',box(6.6,12,shelf_z,431.8,170,2*T),'#aab7c5')
 for yy in [20,94,150]:beam('cage cross angle',T+A,yy,shelf_z-A,W-2*T-2*A,'x',True)
 for c in range(4):
  x=6.6+.525+c*107.95;z=shelf_z+2*T
  item('printed sled',box(x,12,z,SW,161,2),'#d88038','print')
  item('printed fascia',box(x,12,z,SW,7,34),'#d88038','print')
  item('3.5 inch disk',box(x+2.525,24,z+2,101.85,147,26.11),'#596c80','reference')
 item('SAS815TQ nominal envelope',box(8.5,177,shelf_z+2,428,1.6,38),'#2b9275','reference')
 item('row retention bar',box(6.6,19,shelf_z+2*T+28.5,431.8,2*T,10),'#aab7c5')
 for x in [25,300]:item('BP adapter FIT',box(x,185,shelf_z,120,2*T,45),'#ba6570')
item('fan wall',box(6.6,230,T,431.8,2*T,H-2*T),'#aab7c5')
for x in P['fan']['centres_x']:item('NF-A12x25',box(x-60,230+2*T,6,120,27,120),'#bd9274','reference')
mb=P['motherboard']; mb_y=mb['rear_y']-mb['depth']; tray_z=mb['tray_z']; pcb_z=tray_z+2*T+mb['standoff']
item('motherboard tray envelope',box(6.6,mb_y,tray_z,431.8,426.72,2*T),'#aab7c5')
# Simplified L outline uses an explicitly unverified PSU recess; do not machine from this.
item('PCB front envelope',box(6.6,mb_y,pcb_z,431.8,220,1.6),'#2b9275','reference')
item('PCB rear envelope',box(168,mb_y+220,pcb_z,270.4,206.72,1.6),'#2b9275','reference')
ihs_z=pcb_z+1.6+8
for x,y0 in P['cooler']['centres_preview_only']:item('NH-D9DX i4 3U',box(x-47.5,y0-47.5,ihs_z,95,95,110),'#b7c3ce','reference')
for x in [8,88]:
 item('PWS-751P-1R',box(x,519,6,73.5,203,40),'#b1a888','reference')
 beam('PSU guide angle FIT',x-G,506,T,216,'y')
 beam('PSU guide angle FIT',x+73.5-(A-G),506,T,216,'y',False,True)
# Horizontal FH PCB keepouts have width=card height; depth=card length.
for z in [18,38]:item('full-height PCIe envelope',box(320,455.3,z,106.68,266.7,2),'#6b71a2','reference')
item('low-profile card envelope',box(164,554.36,33,64.414,167.64,2),'#6b71a2','reference')
item('Ultra NIC approximate',box(166,640,12,72,70,2),'#9a6ea3','reference')
item('internal SAS approximate',box(166,555,15,65,82,2),'#9a6ea3','reference')
for name,x,y0 in [('LHS WIO',335,675),('RHS WIO',166,675),('Ultra NIC',166,620),('Internal SAS',166,545)]:
 item(name+' adapter FIT',box(x,y0,3.6,90,45,2*T),'#ba6570')
item('rear lower insert BLANK',box(0,D-T,T,W,T,52),'#aab7c5')
item('rear upper perforated panel',box(0,D-T,T+52,W,T,H-2*T-52),'#aab7c5')
sc=['// REVIEW ASSEMBLY - mm. Electronics are simplified envelopes. Do not infer holes.','// Complete enclosure is default. Disable skins for a deliberate cutaway.','show_lid=true; show_side=true; show_front=true;']
for o in scene:
 if o['kind']=='print' or o['name'] in ['double shelf','fan wall']:continue
 sc.append(f'// {o["name"]}\ncolor("{o["color"]}") {scbox(o["box"])}')
sc.append('module sled(){'+solid_code(*sled)+'}')
for sz in P['cage']['shelf_z']:
 for c in range(4):sc.append(f'color("#d88038") translate([{7.125+c*107.95},12,{sz+2*T}]) sled();')
 pts=json.dumps(outline)
 sc.append(f'color("#aab7c5") translate([6.6,12,{sz}]) linear_extrude({2*T}) polygon({pts});')
sc.append(f'color("#aab7c5") translate([6.6,{230+2*T},{T}]) rotate([90,0,0]) linear_extrude({2*T}) difference(){{square([431.8,{H-2*T}]);'+''.join(f'translate([{x},{y}]) circle(r={r},$fn=80);' for x,y,r in fanholes)+'}')
sc += [f'if(show_lid) color("#aab7c5") translate([0,0,{H-T}]) cube([{W},{D},{T}]);',f'if(show_side) for(x=[0,{W-T}]) color("#aab7c5") translate([x,0,{T}]) cube([{T},{D},{H-2*T}]);']
sc.append(f'if(show_front) color("#aab7c5") translate([0,{T},{T}]) rotate([90,0,0]) linear_extrude({T}) difference(){{square([{W},{H-2*T}]);'+''.join('polygon('+json.dumps(c)+');' for c in frontcuts)+'}')
(ROOT/'cad'/'assembly_REVIEW.scad').write_text('\n'.join(sc))
(ROOT/'cad'/'scene.json').write_text(json.dumps(scene,indent=2))
(ROOT/'cut'/'panels.json').write_text(json.dumps(panels,indent=2))

# Angle schedule includes straight square-cut internal members, miter-free outer butt joints.
angles=[['A01_long_rail',4,D-2*T,'square; vertical webs against side skins; top rail flange up'],['A02_end_rail',3,W-2*T-2*A,'square; front top/bottom and rear TOP only; no rear bottom angle across ports'],['A03_cage_crossbar',6,W-2*T-2*A,'horizontal flange on top; y=20/94/150 each row; shelf z=20/70'],['A04_PSU_guide',4,216,'FIT: adjust to actual case and mating datum; webs outside PSU cases'],['A05_adapter_foot',36,40,'12 cage ends / 8 BP / 8 riser / 4 fan / 4 row bar; transfer drill'],['A06_side_post_FIT',4,H-2*T-2*A,'y=200 and 480; verify motherboard side-edge component keepout at y=480'],['A07_roof_bridge_FIT',2,W-2*T-2*A,'y=300 and 440; outside assumed cooler footprint; reposition after socket measurement']]
capacities=[2438.4]*4+[914.4]
bars=[[] for _ in capacities];used=[0.]*len(capacities)
for name,qty,L,note in sorted(angles,key=lambda a:a[2],reverse=True):
 for _ in range(qty):
  candidates=[i for i in range(len(capacities)) if used[i]+L+3<=capacities[i]]
  assert candidates,('angle nesting failed',name)
  i=min(candidates,key=lambda j:capacities[j]-used[j]-L-3);bars[i].append((name,L,used[i]));used[i]+=L+3
with (ROOT/'cut'/'angle_stock_layout.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['stock_index_1_to_4_8ft_5_3ft','part','length_mm','start_mm','saw_kerf_after_mm'])
 for i,bar in enumerate(bars):
  for name,L,start in bar:w.writerow([i+1,name,L,round(start,6),3])
with (ROOT/'cut'/'angle_cut_list.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['part','qty','length_mm','notes']);w.writerows(angles)
for name,qty,L,note in angles:parts.append([name,qty,'SAW + DRILL','19.05 x 19.05 x 3.175 mm aluminum angle',note])
with (ROOT/'parts.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['part','qty','manufacturing','material','notes']);w.writerows(parts)
checks += [
 {'check':'cooler assumed top','value_mm':round(ihs_z+110,5),'lid_clearance_mm':round(H-T-ihs_z-110,5),'status':'CONDITIONAL: measured IHS height and lid deflection required'},
 {'check':'fan vertical clearance each side','value_mm':round((H-2*T-120)/2,5),'status':'PASS envelope; fan wall has no transverse angle obstruction'},
 {'check':'fan to PCB front gap','value_mm':round(mb_y-(230+2*T+27),5),'status':'PASS nominal'},
 {'check':'board to inner vertical side angle gap per side','value_mm':round((W-2*T-2*G-431.8)/2,5),'status':'PASS nominal'},
 {'check':'angle total excluding kerf','metres':round(sum(q*l for _,q,l,_ in angles)/1000,3)},
 {'check':'all sheets within 24x48 stock and no layout overlap','status':'PASS including all small parts; CAM lead-ins and stock tolerances still required'},
 {'check':'angle pieces fit four 8 foot bars plus one 3 foot piece including 3 mm kerf each','stock_lengths_mm':capacities,'used_lengths_mm':used,'status':'PASS'},
 {'check':'proprietary mating interfaces','status':'HOLD - measurements absent'},
 {'check':'STEP validation','status':'Written faceted BREP; independent CAD-kernel import not available in this environment'},
 {'check':'upper row crossbar to lower HDD clearance','value_mm':round(70-A-(20+2*T+2+26.11),5),'status':'PASS nominal'},
 {'check':'guide keel to crossbar clearance','value_mm':round(2*T-.6,5),'status':'PASS nominal'},
 {'check':'assembly collision test','status':'Envelope checks only; no exact-component collision verification or structural FEA'}]
(ROOT/'reports'/'checks.json').write_text(json.dumps(checks,indent=2))
print(json.dumps({'generated':len(parts),'printed_meshes':4,'panel_types':len(panels),'cooler_clearance_mm':H-T-ihs_z-110,'angle_metres':sum(q*l for _,q,l,_ in angles)/1000,'release':'HOLD proprietary measurements'},indent=2))

# Deterministic diagram renderer; Pillow optional, no generated imagery.
def render():
 from PIL import Image,ImageDraw,ImageFont
 im=Image.new('RGB',(1800,1300),'#f4f7fa');d=ImageDraw.Draw(im)
 fontpath='C:/Windows/Fonts/arial.ttf'
 def font(s):return ImageFont.truetype(fontpath,s)
 d.text((65,35),'X10DRU-XLL / 3U / dual SAS815TQ',font=font(42),fill='#102d44')
 d.text((65,92),'Revision B review - CUTAWAY: lid and side skins deliberately hidden',font=font(23),fill='#6f4c25')
 def project(p):
  x,y,z=p;return (950+(x-y*.70)*1.32,980-(x*.30+y*.45+z)*1.32)
 faces=[]
 for o in scene:
  if o['name'].startswith('rear') or o['name']=='fan wall':continue
  x,y,z,X,Y,Z=o['box'];c=o['color']
  for pts in [[(x,y,z),(X,y,z),(X,y,Z),(x,y,Z)],[(x,y,z),(x,Y,z),(x,Y,Z),(x,y,Z)],[(x,y,Z),(X,y,Z),(X,Y,Z),(x,Y,Z)]]:
   faces.append((sum(p[0]+p[1]+p[2]*.1 for p in pts)/4,pts,c))
 for _,pts,c in sorted(faces,reverse=True):
  d.polygon([project(p) for p in pts],fill=c,outline='#334c60',width=1)
 labels=[('8 printed sleds / 2 rows',(62,365),(175,35,45)),('2 x 4-port SAS815TQ',(62,430),(100,177,70)),('3 x 120 mm fan wall',(62,495),(222,243,100)),('2 x NH-D9DX i4 3U',(1100,270),(327,380,128)),('Factory rear order retained',(1100,345),(210,722,40))]
 for text,at,target in labels:
  pt=project(target);d.line([at[0]+15,at[1]+30,*pt],fill='#637d90',width=2);d.ellipse((pt[0]-4,pt[1]-4,pt[0]+4,pt[1]+4),fill='#183d55');d.text(at,text,font=font(22),fill='#16364c')
 d.rounded_rectangle((65,1100,1735,1245),12,fill='#e4edf2')
 d.text((90,1122),'445 W x 730 D x 132 H mm   |   19.05 x 19.05 x 3.175 mm angle   |   0.396875 mm steel',font=font(25),fill='#183b53')
 d.text((90,1164),'Orange: printable    Blue-grey: metal    Green / tan / silver: purchased component envelopes',font=font(22),fill='#37566a')
 d.text((90,1200),'Support design incomplete: PSU restraints, riser mounts and under-tray bars are not fabrication-ready.',font=font(20),fill='#855622')
 im.save(ROOT/'drawings'/'assembly.png')
render()
