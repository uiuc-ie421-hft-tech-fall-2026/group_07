from pathlib import Path
import json,struct,math,collections,zipfile,csv
from PIL import Image,ImageDraw,ImageFont
R=Path(__file__).resolve().parent
results=[]
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
meshes={}
for path in (R/'print').glob('*.stl'):
 data=path.read_bytes();n=struct.unpack_from('<I',data,80)[0];assert len(data)==84+n*50
 tris=[];edges=collections.defaultdict(list);volume=0
 for i in range(n):
  nums=struct.unpack_from('<12fH',data,84+i*50);tri=[tuple(round(v,5) for v in nums[j:j+3]) for j in [3,6,9]];tris.append(tri)
  a,b,c=tri;volume+=sum(a[k]*cross(b,c)[k] for k in range(3))/6
  for u,v in [(a,b),(b,c),(c,a)]:edges[tuple(sorted((u,v)))].append(i)
 assert all(len(v)==2 for v in edges.values()),path
 adjacency=collections.defaultdict(set)
 for a,b in edges.values():adjacency[a].add(b);adjacency[b].add(a)
 seen=set();components=0
 for i in range(n):
  if i in seen:continue
  components+=1;todo=[i]
  while todo:
   v=todo.pop()
   if v in seen:continue
   seen.add(v);todo.extend(adjacency[v]-seen)
 assert components==1 and volume>0,(path,components,volume)
 results.append({'file':path.name,'triangles':n,'connected_components':components,'closed_manifold':True,'positive_volume_mm3':round(volume,2)})
 meshes[path.stem]=tris
def inside(pt,poly):
 x,y=pt;yes=False
 for a,b in zip(poly,poly[1:]+poly[:1]):
  if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:yes=not yes
 return yes
def distseg(p,a,b):
 dx=b[0]-a[0];dy=b[1]-a[1];s=dx*dx+dy*dy
 t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/s))
 return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)
panels=json.loads((R/'cut'/'panels.json').read_text())
for name,p in panels.items():
 outer=p['polygons'][0]
 for x,y,r in p['circles']:
  assert inside((x,y),outer),(name,x,y)
  assert min(distseg((x,y),a,b) for a,b in zip(outer,outer[1:]+outer[:1]))>r-1e-6,(name,x,y,r)
 for cut in p['polygons'][1:]:assert all(inside(v,outer) for v in cut),name
 lines=(R/'cut'/f'{name}.dxf').read_text().splitlines()
 assert len(lines)%2==0 and lines[-2:]==['0','EOF']
 pairs=list(zip(lines[::2],lines[1::2]));assert ('9','$INSUNITS') in pairs
 assert sum(pair==('0','LWPOLYLINE') for pair in pairs)==len(p['polygons'])
 assert sum(pair==('0','CIRCLE') for pair in pairs)==len(p['circles'])
results.append({'check':'DXF entities and all holes within part outlines','panel_types':len(panels),'status':'PASS'})

# Actual sled geometry preview, back-face culled and shaded using mesh normals.
im=Image.new('RGB',(1600,1000),'#f3f6f9');draw=ImageDraw.Draw(im)
font=lambda s:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',s)
draw.text((55,30),'P01 / one-piece printable hot-swap sled',font=font(36),fill='#14364d')
draw.text((55,85),'Prototype: confirm drive screw locations and backplane mating alignment before printing eight.',font=font(22),fill='#855421')
triangles=meshes['P01_sled_FIT_CHECK'];faces=[]
project=lambda p:(810+4*(p[0]-.7*p[1]),770-4*(.3*p[0]+.45*p[1]+p[2]))
for t in triangles:
 a,b,c=t;n=cross(tuple(b[i]-a[i] for i in range(3)),tuple(c[i]-a[i] for i in range(3)));ln=math.sqrt(sum(v*v for v in n));n=[v/ln for v in n]
 if sum(n[i]*[-.3,-.45,1][i] for i in range(3))<=0:continue
 light=.65+.25*max(0,sum(n[i]*[-.2,-.4,.9][i] for i in range(3)))
 col=tuple(round(v*light) for v in [229,146,67]);faces.append((sum(p[0]+p[1]-.3*p[2] for p in t)/3,t,col))
for _,tri,col in sorted(faces,reverse=True):draw.polygon([project(p) for p in tri],fill=col)
labels=[('Four flush 6-32 side screws',(55,250),(0,142.1,8.35)),('Open rear / connector clearance',(55,340),(53,161,10)),('72 openings / 1.2 mm ribs',(1080,210),(53,0,17)),('Side pull; screw retention',(1180,310),(102,-6,17))]
for text,xy,p in labels:
 end=project(p);draw.line([xy[0]+5,xy[1]+32,*end],fill='#53748b',width=2);draw.text(xy,text,font=font(23),fill='#173e57')
draw.rounded_rectangle((55,865,1545,965),10,fill='#e2eaf0')
draw.text((80,885),'106.9 mm wide • 161 mm body • 34 mm fascia • 0.6 mm guide keels',font=font(25),fill='#173e57')
draw.text((80,925),'ASA / PC blend candidate; metal shelf, drive screws and captive retention nut remain required.',font=font(21),fill='#496579')
im.save(R/'drawings'/'sled.png')

# Rear arrangement drawing intentionally is not a waterjet pattern.
svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="480" viewBox="-25 -35 495 210">','<rect x="-25" y="-35" width="495" height="210" fill="#f3f6f9"/>','<text x="0" y="-15" font-size="13" font-family="sans-serif" fill="#173e57">REAR VIEW / arrangement only — exact apertures on HOLD</text>','<rect x="0" y="0" width="445" height="132" fill="#dbe5ec" stroke="#173e57"/>']
zones=[(8,6,73.5,40,'PSU 1'),(88,6,73.5,40,'PSU 2'),(166,33,69,16,'LP slot'),(166,10,72,17,'Ultra NIC'),(242,8,68,30,'Board I/O'),(314,8,124,17,'FH slot 1'),(314,29,124,17,'FH slot 2')]
for x,z,w,h,label in zones:
 y=132-z-h;svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#9bb4c6" stroke="#476276" stroke-dasharray="2 2"/><text x="{x+3}" y="{y+h/2+2}" font-size="6" font-family="sans-serif">{label}</text>')
svg+=['<text x="112" y="39" font-size="12" font-family="sans-serif">Perforated upper exhaust panel</text>','<text x="0" y="153" font-size="9" font-family="sans-serif" fill="#855421">Zones are illustrative; retain factory card orientation and measure every opening.</text>','<text x="0" y="168" font-size="9" font-family="sans-serif">445 mm body width • 132 mm body height • horizontal full-height cards</text>','</svg>']
(R/'drawings'/'rear_arrangement_NOT_CUT_TEMPLATE.svg').write_text(''.join(svg))
(R/'reports'/'export_validation.json').write_text(json.dumps(results,indent=2))
archive=R.parent/'X10DRU-XLL-3U-dual815-Noctua-revB-review.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
 for p in sorted(R.rglob('*')):
  if p.is_file() and '__pycache__' not in p.parts:z.write(p,Path(R.name)/p.relative_to(R))
with zipfile.ZipFile(archive) as z:assert z.testzip() is None
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'files':len(zipfile.ZipFile(archive).namelist()),'validation':results},indent=2))
