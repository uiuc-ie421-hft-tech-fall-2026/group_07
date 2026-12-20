"""Dimension-driven exterior and support audit views. Pillow only; no generated imagery."""
from pathlib import Path
import json
from PIL import Image, ImageDraw, ImageFont
R=Path(__file__).resolve().parent
P=json.loads((R/'design.json').read_text())
W,D,H=445,730,132
font=lambda s:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',s)
im=Image.new('RGB',(1700,1150),'#f4f7fa');d=ImageDraw.Draw(im)
d.text((55,30),'Revision B review / enclosed chassis',font=font(36),fill='#15384b')
d.text((55,80),'Both steel sides and removable lid fitted; front grille is actual updated sled geometry.',font=font(22),fill='#45616f')
def p(x,y,z):return (750+1.1*(x-.62*y),800-1.1*(.22*x+.44*y+z))
def face(pts,fill):d.polygon([p(*q) for q in pts],fill=fill,outline='#314e60',width=2)
face([(0,0,0),(0,D,0),(0,D,H),(0,0,H)],'#849cae')
face([(0,0,H),(W,0,H),(W,D,H),(0,D,H)],'#b8c8d3')
face([(0,0,0),(W,0,0),(W,0,H),(0,0,H)],'#728c9e')
for z in P['cage']['shelf_z']:
 for c in range(4):
  x=7.125+c*107.95
  base=z+2*P['body']['sheet']
  face([(x,-.2,base),(x+106.9,-.2,base),(x+106.9,-.2,base+34),(x,-.2,base+34)],'#c77b37')
  for col in range(18):
   for row in range(4):
    xx=x+6+col*4.8;zz=base+5+row*4.8
    face([(xx,-.3,zz),(xx+3.6,-.3,zz),(xx+3.6,-.3,zz+3.6),(xx,-.3,zz+3.6)],'#233846')
  face([(x+100,-10,base+5),(x+104,-10,base+5),(x+104,-10,base+29),(x+100,-10,base+29)],'#e4a464')
  xx=x+106.9/2;zz=base+31.5
  u,v=p(xx,-.4,zz);d.ellipse((u-2,v-2,u+2,v+2),fill='#d6e1e8')
for x in [10,118.75,227.5,336.25,435]:
 for y in [10,720]:
  u,v=p(x,y,H+.1);d.ellipse((u-3,v-2,u+3,v+2),fill='#476576')
d.text((60,880),'0.397 mm steel skins / 19.05 mm aluminum angle frame / 445 x 730 x 132 mm',font=font(24),fill='#15384b')
d.text((60,930),'72 square openings per sled: 3.6 mm clear aperture, 1.2 mm ribs, side pull grip.',font=font(24),fill='#15384b')
d.text((60,980),'Screw-retained prototype; no factory cam latch or LED lightpipes are claimed.',font=font(23),fill='#855222')
d.text((60,1030),'Enclosure geometry shown. PSU/riser mounting and rear apertures remain unresolved.',font=font(23),fill='#855222')
im.save(R/'drawings'/'enclosed_review.png')

# Actual plan envelopes from scene.json, with a conspicuous unresolved-support label.
scene=json.loads((R/'cad'/'scene.json').read_text())
im=Image.new('RGB',(1500,1000),'#f4f7fa');d=ImageDraw.Draw(im)
d.text((50,25),'Rear support audit / lid removed / TOP VIEW',font=font(32),fill='#15384b')
d.text((50,75),'Existing modeled parts shown; red plates are blanks, not finished mounting brackets.',font=font(21),fill='#855222')
def plan(b):
 x,y,z,X,Y,Z=b
 return (70+x*1.9,150+(y-480)*2.6,70+X*1.9,150+(Y-480)*2.6)
d.rectangle((70,150,70+445*1.9,150+250*2.6),outline='#15384b',width=3)
for o in scene:
 if o['name']=='PWS-751P-1R':d.rectangle(plan(o['box']),fill='#d6ceb1',outline='#645e41',width=2)
for o in scene:
 if 'PSU guide angle' in o['name'] or 'adapter FIT' in o['name']:
  if o['box'][1]<480:continue
  d.rectangle(plan(o['box']),fill=o['color'],outline='#354c5a',width=2)
for o in scene:
 if any(s in o['name'] for s in ['PCIe envelope','low-profile card','Ultra NIC approximate','internal SAS approximate']):
  b=list(o['box']);b[1]=max(480,b[1]);d.rectangle(plan(b),outline='#71629b',width=3)
for text,yy in [('PSU guide angles exist',190),('Missing: upper restraint',245),('Missing: latch / hard stop',285),('Riser plates are flat blanks',410),('Missing: vertical brackets',465),('Missing: card-tail clamps',505),('Connector positions unmeasured',630)]:
 d.text((950,yy),text,font=font(23),fill='#855222' if 'Missing' in text else '#15384b')
d.text((70,825),'REAR / extraction direction toward bottom of drawing',font=font(23),fill='#15384b')
d.text((70,895),'This is an audit of unfinished geometry, not a proposed load-rated support system.',font=font(24),fill='#855222')
im.save(R/'drawings'/'support_audit.png')

# Regression checks for requested grille and enclosure visibility.
sc=(R/'print'/'P01_sled_FIT_CHECK.scad').read_text()
assert sc.count('3.6, 7.2, 3.6')==72
assembly=(R/'cad'/'assembly_REVIEW.scad').read_text()
assert 'show_lid=true; show_side=true; show_front=true;' in assembly
assert 'for(x=[0,444.603125])' in assembly
(R/'reports'/'revision_b_checks.json').write_text(json.dumps({
 'grille_openings':72,'aperture_mm':3.6,'rib_mm':1.2,
 'open_area_within_lattice_pitch_percent':56.25,
 'both_side_skins_and_lid_default_visible':True,
 'support_design_complete':False,'fabrication_release':False},indent=2))
print('Exterior views and grille/enclosure checks passed.')
