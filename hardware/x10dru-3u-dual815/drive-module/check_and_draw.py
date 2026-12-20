from pathlib import Path
import json, math, csv, zipfile
from PIL import Image,ImageDraw,ImageFont
R=Path(__file__).resolve().parent
font=lambda s:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',s)
rad=math.radians
def travel(a):return 4*(1-math.cos(rad(a)))/(1-math.cos(rad(60)))
def q(a):
 c,s=math.cos(rad(a)),math.sin(rad(a));y=2+travel(a)
 return (6*c-y*s,6*s+y*c)
error=0
for i in range(601):
 a=i/10;x,y=q(a);c,s=math.cos(rad(a)),math.sin(rad(a))
 # Rotate the cam back to world axes, then move the carrier outward.
 error=max(error,abs(x*c+y*s-6),abs(-x*s+y*c-travel(a)-2))
checks={'cam_centerline_reconstruction_max_error_mm':error,'nominal_ejection_stroke_mm':travel(60),
 'rail_side_clearance_mm':(107.95-3-104.35)/2,
 'disk_total_width_clearance_mm':104.35-2-101.85,
 'optical_housing_to_disk_top_mm':33-(4+26.11),
 'cam_to_upper_pivot_ear_mm':38.5-38,
 'cam_to_keeper_underside_mm':39-38,
 'ventilation_holes':24,'backplane_coordinates_verified':False,
 'CAD_engine_rendered':False,'full_collision_test':False,'fabrication_release':False}
assert error<1e-10
assert abs(checks['rail_side_clearance_mm']-.3)<1e-8
assert checks['disk_total_width_clearance_mm']>.4
assert checks['optical_housing_to_disk_top_mm']>2
(R/'reports'/'checks.json').write_text(json.dumps(checks,indent=2))
with (R/'reports'/'cam_track.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['handle_angle_deg','carrier_ejection_mm','cam_slot_local_x_mm','cam_slot_local_y_mm'])
 for a in range(66):w.writerow([a,travel(a),*q(a)])

im=Image.new('RGB',(1700,1400),'#f3f6f9');d=ImageDraw.Draw(im)
d.text((55,30),'Drive module C2 / cam-lock carrier',font=font(38),fill='#18394e')
d.text((55,85),'Separate prototype: printed cage + ventilated pivot handle + two optical channels',font=font(23),fill='#486474')
# Front elevation: geometry projection, blue cage / orange carrier / red catch.
ox,oy,sc=65,480,7.2
def frontbox(x,z,w,h,color):d.rectangle((ox+x*sc,oy-(z+h)*sc,ox+(x+w)*sc,oy-z*sc),fill=color)
frontbox(0,0,104.35,42,'#d5a269')
frontbox(18,5,76,27,'#273f4e')
frontbox(14,5,80,29,'#dc8e43')
for c in range(6):
 for r in range(4):frontbox(20+c*11.7,8+r*5.5,10,4,'#223b49')
frontbox(98,20,4,5,'#b6444e')
for x,col in [(95.35,'#5ad693'),(100.35,'#ed666d')]:
 cx,cy=ox+x*sc,oy-35.2*sc;d.ellipse((cx-8,cy-8,cx+8,cy+8),fill=col,outline='#1f3948',width=2)
d.text((65,510),'Closed front / 24 horizontal openings across the moving handle',font=font(23),fill='#18394e')
d.text((65,550),'Press catch right; swing handle out to eject; close to seat and lock.',font=font(22),fill='#486474')
d.text((910,160),'CAGE',font=font(25),fill='#18394e')
for i,s in enumerate(['8 identical printed guide modules','4 per row; 2 rows at 53 mm pitch','Mount to metal angle crossmembers','3 adjustable backplane supports / row']):d.text((910,205+i*40),s,font=font(21),fill='#486474')
d.text((910,405),'Lane pitch ~108 mm from the scaled OEM drawing.',font=font(19),fill='#855126')
# Plan of carrier and rods (mechanism illustration, no implied solid rendering).
x0,y0,k=75,800,2.5
def plan(x,y,w,h,fill):d.rectangle((x0+x*k,y0+y*k,x0+(x+w)*k,y0+(y+h)*k),fill=fill)
plan(0,0,104.35,166,'#d5a269');plan(1,4,102.35,162,'#e5edf2')
plan(1.25,16,101.85,147,'#a0aeb9')
plan(92.35,4,12,163,'#284955')
for x,col in [(95.35,'#5ad693'),(100.35,'#ed666d')]:plan(x-1,0,2,167,col)
plan(14,-10,80,3,'#dc8e43')
hx,hy=14,-7;a=rad(60)
points=[]
for x,y in [(0,-3),(80,-3),(80,0),(0,0)]:points.append((x0+(hx+x*math.cos(a)+y*math.sin(a))*k,y0+(hy-x*math.sin(a)+y*math.cos(a))*k))
d.polygon(points,fill='#e5ac6b',outline='#8c5728',width=2)
d.text((395,835),'Two independent 2 mm light pipes',font=font(24),fill='#18394e')
d.text((395,875),'Opaque divided slots + removable cover',font=font(22),fill='#486474')
d.text((395,915),'Rear LED targets: a vertical pair, ~5.5 mm apart;',font=font(22),fill='#486474')
d.text((395,950),'offset pickups still need to connect to these channels.',font=font(22),fill='#855126')
d.text((75,1250),'TOP VIEW: open handle is overlaid to show its swing; this is not an exploded solid render.',font=font(22),fill='#486474')
d.text((55,1320),'OEM operating principle; newly calculated cam, prototype latch, no claimed factory interchangeability.',font=font(23),fill='#855126')
im.save(R/'drawings'/'drive_module.png')

im=Image.new('RGB',(1600,1050),'#f3f6f9');d=ImageDraw.Draw(im)
d.text((50,25),'Cam mechanism / horizontal section through top of handle',font=font(32),fill='#18394e')
d.text((50,75),'A fixed metal cage pin runs in a slot in the rotating handle; the carrier translates.',font=font(22),fill='#486474')
for idx,a in enumerate([0,30,60]):
 cx,cy=275+idx*520,400;k=12
 def pt(x,y):return (cx+x*k,cy-y*k)
 d.ellipse((cx-13*k,cy-13*k,cx+13*k,cy+13*k),fill='#df9f60',outline='#875b33',width=2)
 # Slot at current world orientation; pin position relative to moving pivot.
 pts=[]
 for j in range(66):
  x,y=q(j);c,s=math.cos(rad(a)),math.sin(rad(a));pts.append(pt(x*c+y*s,-x*s+y*c))
 d.line(pts,fill='#f3f6f9',width=42,joint='curve')
 for px,py in pts:d.ellipse((px-21,py-21,px+21,py+21),fill='#f3f6f9')
 x,y=pts[-1];d.line([pts[-2],(cx+(x-cx)*1.6,cy+(y-cy)*1.6)],fill='#f3f6f9',width=42)
 d.ellipse((cx-1.6*k,cy-1.6*k,cx+1.6*k,cy+1.6*k),fill='#537488')
 px,py=pt(6,2+travel(a));d.ellipse((px-1.5*k,py-1.5*k,px+1.5*k,py+1.5*k),fill='#dce6ee',outline='#18394e',width=3)
 d.text((cx-145,620),f'{a} degrees / {travel(a):.2f} mm travel',font=font(23),fill='#18394e')
d.text((60,730),'Blue: moving pivot    Silver: fixed cage pin    White: captured cam slot',font=font(25),fill='#18394e')
d.text((60,795),'Nominal stroke: 4 mm at 60 degrees; slot exits at about 65 degrees.',font=font(24),fill='#486474')
d.text((60,845),'Centerline kinematics checked. Contact forces, clearances, latch and real connector stroke untested.',font=font(22),fill='#855126')
d.text((60,910),'Prototype one empty carrier before engaging any powered backplane.',font=font(24),fill='#855126')
im.save(R/'drawings'/'cam_motion.png')
archive=R.parent.parent/'X10DRU-drive-module-C2.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
 for p in sorted(R.rglob('*')):
  if p.is_file() and '__pycache__' not in p.parts:z.write(p,Path('drive-module')/p.relative_to(R))
with zipfile.ZipFile(archive) as z:assert z.testzip() is None
print(json.dumps({'checks':checks,'archive':str(archive)},indent=2))
