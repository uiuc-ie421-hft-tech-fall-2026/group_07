"""C2 manufacturing schedule, dimension-driven bay diagrams and clearance checks.
Run before check_and_draw.py, which packages the complete module.
"""
from pathlib import Path
import csv,json,math,re
from PIL import Image,ImageDraw,ImageFont
R=Path(__file__).resolve().parent
for f in ['cut','drawings','reports']:(R/f).mkdir(exist_ok=True)
src=(R/'cad/drive_module.scad').read_text()
def param(name):return float(re.search(r'\b'+name+r'=([\d.]+);',src)[1])
pitch=param('pitch');rp=param('row_pitch');t=param('bar_t');bw=param('bar_w');ch=param('cage_h');sy=param('sled_z');by=param('bp_y');W=4*pitch
checks={
 'rail_contact_gap_mm':sy-2.5,
 'spacer_to_carrier_side_clearance_mm':pitch-1.5-(1.8+104.35),
 'spacer_bore_radial_clearance_mm':(3.4-3)/2,
 'upper_foot_to_lower_cassette_gap_mm':rp-t-3-ch,
 'upper_foot_to_lower_keeper_gap_mm':rp-t-3-(sy+43),
 'roof_to_optical_cap_mm':(ch-2.1)-(sy+39.2),
 'cassette_end_to_backplane_at_min_adjustment_mm':169-param('cage_length'),
 'carrier_end_to_lower_BP_seat_at_min_adjustment_mm':169-1.4-166,
 'M2_nut_top_below_upper_carrier_mm':sy-1.6,
 'rail_M3_heads':'must be flush; countersinks added to cassette floor',
 'bank_width_mm':W+6,'bank_depth_at_default_mm':by+8+30+12,
 'bank_height_including_base_angle_mm':rp+ch+2+t+bw,
 'spacer_cut_length_mm':rp-t,
 'vent_count':24,'vent_dimensions_mm':[10,4],'vent_area_mm2':960,
 'reference_drive_connector_alignment':'unvalidated; generic connector envelopes are not mating datums',
 'full_solid_collision_test':False,'structural_load_test':False,'fabrication_release':False}
assert abs(checks['rail_contact_gap_mm'])<1e-9
for k in ['spacer_to_carrier_side_clearance_mm','upper_foot_to_lower_cassette_gap_mm','upper_foot_to_lower_keeper_gap_mm','roof_to_optical_cap_mm','cassette_end_to_backplane_at_min_adjustment_mm','carrier_end_to_lower_BP_seat_at_min_adjustment_mm','M2_nut_top_below_upper_carrier_mm']:assert checks[k]>0,(k,checks[k])
assert checks['bank_width_mm']<445-2*.396875
assert checks['bank_height_including_base_angle_mm']<132-2*.396875
(R/'reports/bay_checks.json').write_text(json.dumps(checks,indent=2))
bp_source=R.parent/'rear-module/reports/backplane_estimates.json'
if bp_source.exists():(R/'reports/backplane_source_estimates.json').write_text(bp_source.read_text())

bom=[
 ('cassette',8,'print','107.95 x 168 x 45.5','individual guide with front/rear bridges; countersunk rail fasteners'),
 ('sled',8,'print','104.35 x 166; front 42 high','open carrier with optical troughs'),
 ('handle',8,'print','source geometry','24 horizontal 10 x 4 vents; metal pivot and reaction pin'),
 ('latch',8,'print','source geometry','replaceable flexure'),('keeper',8,'print','source geometry','cam reaction bracket; captive metal pin'),
 ('optical_cap',8,'print','12 x 163 x 1','opaque cover; optical pickups still pending'),
 ('side_left',1,'print','13 x 204 x 106.675 bounding box','side guard and upper/backplane support feet'),
 ('side_right',1,'print','mirrored side_left','nut pockets on upper feet'),
 ('bp_support',6,'print','20 x 39.4 x 44 bounding box','slotted base, two lower PCB edge lips'),
 ('bp_clip',6,'print','20 x 15.4 x 10.4 bounding box','adjustable upper edge cap; insulating pad required'),
 ('guide_crossbar',4,'metal flat stock','431.8 x 19.05 x 3.175','same drill pattern; two per row'),
 ('backplane_crossbar',2,'metal flat stock','431.8 x 19.05 x 3.175','six bracket holes plus two end holes'),
 ('base_angle',2,'metal angle','431.8 long; 19.05 x 19.05 x 3.175 section','flange directly supports lower guide crossbar; web below bay'),
 ('spacer_tube',6,'metal','3 OD / 2.2 ID; 49.825 long','between guide rows at shared lane boundaries'),
 ('M2_tie_rod',6,'metal','nominal 70 long; trim after nut/washer selection','passes through base angle, lower bar, tube and upper bar; upper nut recessed'),
 ('M2_tie_nut',12,'hardware','select to fit 5.2 diameter pockets','six at base, six beneath upper rail surface'),
 ('M3_flat_head_cassette_screw',32,'hardware','length by stack: nominal 12-16','heads MUST be flush with guide surface'),
 ('M3_BP_base_screw',12,'hardware','nominal 12 plus nut/washer','two per adjustable support'),
 ('M3_BP_cap_screw',12,'hardware','nominal 10 plus nut/washer','two per cap'),
 ('M3_BP_bar_end_screw',4,'hardware','nominal 12 plus nut/washer','rear crossbars to side feet'),
 ('M4_chassis_mount',4,'hardware','selected with chassis support stack','base-angle web mounting holes; surrounding chassis brackets not modeled'),
 ('PCB_edge_pad',12,'insulating material','trim to actual component-free edge lands','six lower and six upper seats; validate temperature and creep'),
 ('drive_screws',32,'hardware','6-32, depth per selected drive','four side screws per drive'),
 ('M3_handle_pivot',8,'metal pin','42 bearing span','retention hardware to be detailed'),
 ('3mm_cam_pin',8,'metal pin','10 modeled length','retention hardware to be detailed'),
 ('M2_keeper_latch_screw',32,'hardware','length after print fit','two keeper and two catch screws per carrier')]
with (R/'parts_C2.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['part','qty','process','nominal_mm','notes']);w.writerows(bom)

def cut(name,height,holes):
 # R2000 DXF, simple closed boundary and circular drill locations.
 a=['0','SECTION','2','HEADER','9','$ACADVER','1','AC1015','9','$INSUNITS','70','4','0','ENDSEC','0','SECTION','2','ENTITIES',
    '0','LWPOLYLINE','100','AcDbEntity','8','0','100','AcDbPolyline','90','4','70','1']
 for x,y in [(0,0),(W,0),(W,height),(0,height)]:a+=['10',str(x),'20',str(y)]
 for x,y,d in holes:a+=['0','CIRCLE','100','AcDbEntity','8','0','100','AcDbCircle','10',str(x),'20',str(y),'30','0','40',str(d/2)]
 a+=['0','ENDSEC','0','EOF'];(R/'cut'/f'{name}.dxf').write_text('\n'.join(a)+'\n')
 svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{height}mm" viewBox="0 0 {W} {height}"><g fill="none" stroke="black" stroke-width="0.1">',f'<rect x="0" y="0" width="{W}" height="{height}"/>']
 for x,y,d in holes:svg.append(f'<circle cx="{x}" cy="{height-y}" r="{d/2}"/>')
 (R/'cut'/f'{name}.svg').write_text(''.join(svg)+'</g></svg>')
guide_holes=[(c*pitch+x,8,3.4) for c in range(4) for x in [4,pitch-4]]+[(c*pitch,8,2.4) for c in [1,2,3]]
cut('C2_guide_crossbar_QTY4',bw,guide_holes)
cut('C2_BP_crossbar_QTY2',bw,[(x+dx,9,3.4) for x in [18,210,418] for dx in [-5,5]]+[(x,9,3.4) for x in [4,W-4]])
cut('C2_base_angle_FLANGE_DRILL_QTY2',bw,guide_holes)
cut('C2_base_angle_WEB_DRILL_QTY2',bw,[(25,t+bw-14,4.5),(W-25,t+bw-14,4.5)])

# Box-based axonometric engineering illustration. Tiny bores and optical transitions omitted.
# The CAD source is authoritative; this is not represented as a CAD-engine render.
boxes=[]
def box(x,y,z,dx,dy,dz,color):boxes.append((x,y,z,x+dx,y+dy,z+dz,color))
for row in range(2):
 z=row*rp
 for y in [8,138,184]:box(0,y,z-t,W,bw,t,'#a6b3bd')
 for col in range(4):
  x=col*pitch
  for xx in [x,x+pitch-8]:box(xx,0,z,8,168,2.5,'#7894a7')
  for yy in [12,142]:box(x,yy,z,pitch,8,2.5,'#7894a7')
  # Upper side strips and rear connections; large open guide sides.
  for xx in [x,x+pitch-1.5]:
   box(xx,0,z+40,1.5,168,ch-40,'#7894a7')
   box(xx,156,z+2.5,1.5,12,37.5,'#7894a7')
   for yy in [0,58,98,138]:box(xx,yy,z+17.5,1.5,12,22.5,'#7894a7')
  for yy in [30,160]:box(x,yy,z+ch-2.1,pitch,12,2.1,'#90a8b8')
  box(x+19.8,-7,z+sy+39,6,25,4,'#506f83')
 box(4.5985,by,z+6,422.603,1.6,29.183,'#318b70')
 for xc in [64.567,172.543,280.61,388.586]:box(4.5985+xc-21.8,by-8,z+6.4,43.6,8,8,'#323c44')
 for xc in [18,210,418]:
  box(xc-10,by+8,z,20,30,3,'#536f84');box(xc-10,by+8,z+3,20,3,41,'#536f84')
  box(xc-3,by-1.4,z+35.583,6,12.4,3,'#afbdc7')
for y in [8,138]:
 box(0,y,-2*t,W,bw,t,'#647c8d');box(0,y,-t-bw,W,t,bw,'#647c8d')
for c in [1,2,3]:
 for y in [16,146]:box(c*pitch-1.5,y-1.5,0,3,3,rp-t,'#d1d8dd')
# Windowed side cheeks as frames, for an unobstructed view of the guide structure.
for x in [-3,W]:
 for z in [-6.175,37,89]:box(x,8,z,3,204,10.5,'#416174')
 for y in [8,70,125,180]:box(x,y,-6.175,3,10,rp+ch+8.175,'#416174')

im=Image.new('RGB',(1900,1510),'#f3f6f9');d=ImageDraw.Draw(im)
font=lambda n:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',n)
d.text((55,28),'Drive bay C2 / supported two-row assembly',font=font(38),fill='#17394f')
d.text((55,82),'Four carriers per row; horizontal rectangular grille; removable backplanes on their own supports',font=font(23),fill='#526d7d')
def proj(p):
 x,y,z=p;return (95+2.35*x+1.05*y,630-.8*y-2.25*z)
faces=[]
for x,y,z,X,Y,Z,c in boxes:
 for pts,shade in [([(x,y,z),(X,y,z),(X,y,Z),(x,y,Z)],.84),([(X,y,z),(X,Y,z),(X,Y,Z),(X,y,Z)],.72),([(x,y,Z),(X,y,Z),(X,Y,Z),(x,Y,Z)],1.)]:
  dep=sum(3.15*p[0]-5.04*p[1]+1.92*p[2] for p in pts)/4
  rgb=tuple(int(int(c[i:i+2],16)*shade) for i in [1,3,5]);faces.append((dep,pts,rgb))
for _,pts,c in sorted(faces,key=lambda a:a[0]):d.polygon([proj(p) for p in pts],fill=c,outline='#304f63',width=1)
for text,at,target in [
 ('Six adjustable PCB supports',(1410,175),(418,by+8,rp+40)),
 ('Two backplanes',(1410,220),(340,by,rp+27)),
 ('Metal spacer columns',(1410,300),(3*pitch,16,25)),
 ('Guide crossmembers',(1410,360),(W,138,rp-2)),
 ('Metal base angles',(1410,440),(W,8,-15))]:
 end=proj(target);d.line([at[0]-12,at[1]+12,end[0],end[1]],fill='#8298a7',width=2)
 d.text(at,text,font=font(22),fill='#17394f')
d.text((55,715),'Empty-bay illustration: guides, frame, keepers and backplane supports. Small holes / fasteners omitted.',font=font(22),fill='#526d7d')
d.text((55,760),'FRONT / eight carriers installed',font=font(27),fill='#17394f')
ox,oy,s=95,1230,3.6
def front(x,z,w,h,c):d.rectangle((ox+x*s,oy-(z+h)*s,ox+(x+w)*s,oy-z*s),fill=c)
for row in range(2):
 z=row*rp
 front(-3,z-3.175,W+6,3.175,'#70899c')
 for col in range(4):
  x=col*pitch+1.8
  front(x,z+sy,104.35,42,'#cda16f');front(x+14,z+sy+5,80,29,'#d98e48')
  for c in range(6):
   for rr in range(4):front(x+20+c*11.7,z+sy+8+rr*5.5,10,4,'#223e50')
  front(x+98,z+sy+20,4,5,'#b6444e')
  for xx,cc in [(95.35,'#55cc94'),(100.35,'#ed7279')]:
   cx,cy=ox+(x+xx)*s,oy-(z+sy+35.2)*s;d.ellipse((cx-4,cy-4,cx+4,cy+4),fill=cc)
front(-3,-22.225,3,rp+ch+24.225,'#416174');front(W,-22.225,3,rp+ch+24.225,'#416174')
d.text((55,1335),'24 slots per handle: 10 x 4 mm  |  Row pitch: 53 mm  |  Bay envelope: about 438 W x 224 D x 123 H mm',font=font(23),fill='#17394f')
d.text((55,1380),'Backplane depth and optical pickups remain fit items. Supports and clamp pads need component-clearance verification.',font=font(21),fill='#855126')
d.text((55,1435),'Dimension-driven illustration; CAD source and drill patterns included. Hardware fit and loaded strength are not yet tested.',font=font(21),fill='#526d7d')
im.save(R/'drawings/drive_bay_C2.png')
print(json.dumps(checks,indent=2))
