"""R1: reproduce the SC119UTS rear arrangement using calibrated OEM references.
Millimetres; rear viewer's x increases right, z increases up. No CAD packages needed.
"""
from pathlib import Path
import math, json, csv, hashlib, zipfile
from PIL import Image, ImageDraw, ImageFont
import numpy as np

R=Path(__file__).resolve().parent
for folder in ['cut','cad','drawings','reports']:(R/folder).mkdir(exist_ok=True)
W,H=445.,132.
S=437/2020
X0,Z0=4.,4.  # New chassis offset; preserve OEM scale, do not stretch to 3U.
def pos(u,v):return [X0+(u-134)*S,Z0+(246-v)*S]
def rnd(v):return round(float(v),3)
features=[]
def rect(name,x,z,w,h,basis,uncertainty=1.):
    features.append(dict(id=name,shape='rect',x=rnd(x),z=rnd(z),w=rnd(w),h=rnd(h),basis=basis,position_uncertainty_mm=uncertainty))
def circle(name,x,z,d,basis,uncertainty=1.):
    features.append(dict(id=name,shape='circle',x=rnd(x),z=rnd(z),d=rnd(d),basis=basis,position_uncertainty_mm=uncertainty))
def traced_rect(name,bounds,pad=.25):
    u,v,U,V=bounds;x,z=pos(u,V)
    rect(name,x-pad,z-pad,(U-u)*S+2*pad,(V-v)*S+2*pad,'QRG-1702 rear line drawing + clearance')
    features[-1]['source_pixel_bounds']=bounds

# Published PSU envelope, position from QRG. Whole modules pass through these holes.
for i,u in enumerate([323.5,677.]):
    x,z=pos(u,150.5)
    rect(f'PSU_{i+1}',x-74.5/2,z-41/2,74.5,41,'PWS-751P-1R: 73.5 x 40 body + 0.5 clearance per side')
    features[-1]['source_pixel_center']=[u,150.5]

# QRG shows a two-port NIC variant. Use the actual LL1 photograph for the FOUR ports.
# Photo source is 960 x 720; chassis rear-plane edges u=162..796, bottom v=430.
photo_scale=437/634
for row,v in enumerate([384.5,410.]):
    for col,u in enumerate([404.5,426.5]):
        x=X0+(u-162)*photo_scale;z=Z0+(430-v)*photo_scale
        rect(f'LAN_{row*2+col+1}',x-6.75,z-7.65,13.5,15.3,'LL1 rear photo; rotated RJ45 apertures + clearance',1.5)
        features[-1]['source_photo_center']=[u,v]

for n,b in [('USB_upper',[1034,146,1092,172]),('USB_lower',[1034,184,1092,211]),('IPMI',[1106,181,1186,230]),
            ('PCIe_LP',[1234,68,1550,142]),('PCIe_FH_upper',[1635,68,2090,140]),('PCIe_FH_lower',[1635,162,2090,234])]:
    traced_rect(n,b)

# D-shaped openings. Connector position is scaled, screw pitch is standardized.
for name,u in [('COM',1270.),('VGA',1457.)]:
    x,z=pos(u,199.)
    # 20.6 x 11.5 clearance outline; 10-degree tapered sides, chamfered corners.
    pts=[[-9.2,5.75],[9.2,5.75],[10.3,4.65],[8.65,-4.65],[7.55,-5.75],[-7.55,-5.75],[-8.65,-4.65],[-10.3,4.65]]
    features.append(dict(id=name,shape='poly',points=[[rnd(x+a),rnd(z+b)] for a,b in pts],basis='QRG center; designed D-shell clearance',position_uncertainty_mm=1.))
    for side in [-1,1]:circle(f'{name}_jackscrew_{side:+}',x+side*24.99/2,z,3.5,'24.99 mm DE-shell screw pitch; 3.5 mm clearance')
x,z=pos(1364,213);circle('UID',x,z,4.5,'QRG center; designed button clearance')

# Bolt-on clamp strips replace factory stamped/tool-less retainers.
# Their holes are new design coordinates, not a claim of OEM bracket-hole locations.
for x,zs,label in [(233.5,[23,48],'LP'),(323,[5,48],'FH_left'),(434,[5,48],'FH_right')]:
    for z in zs:circle(f'clamp_{label}_{z}',x,z,3.4,'new M3 clamp-strip fastening',0.)
for x in [4,110,222.5,335,441]:circle(f'seam_{x}',x,50,3.4,'new fastening to backing strip at panel seam',0.)

lower=features.copy()
for row,z in enumerate([64,76,88,100,112]):
    for col,x in enumerate(range(18,419,20)):rect(f'vent_{row}_{col}',x,z,14,8,'new upper exhaust perforation',0.)
for x in [4,110,222.5,335,441]:
    for z in [56,128]:circle(f'upper_mount_{x}_{z}',x,z,3.4,'new upper panel fastening',0.)

calibration={'units':'mm','revision':'R1','view':'outside rear; x right, z up; origin bottom left of 445 x 132 panel',
 'published_oem_width_mm':437,'qrg_render_width_px':12000,'qrg_crop_origin_px':[6880,4820],
 'qrg_chassis_body_px':{'left':134,'right':2154,'bottom':246,'top':45},'qrg_mm_per_px':S,
 'oem_band_offset_mm':[X0,Z0],'qrg_scaled_height_mm':201*S,
 'crosschecks':{'COM_jackscrew_picked_x_px':[1211,1327],'COM_jackscrew_scaled_mm':116*S,'DE_shell_reference_mm':24.99,
 'FH_slot_centres_y_px':[104,198],'FH_slot_pitch_scaled_mm':94*S,
 'PSU_body_picked_px':[159,499,59,244],'PSU_width_scaled_mm':340*S,'PSU_height_scaled_mm':185*S,
 'PSU_published_width_height_mm':[73.5,40]},
 'photo_mm_per_px':photo_scale,'photo_chassis_edges_px':[162,796],'photo_bottom_px':430,
 'uncertainty_note':'Engineering estimates, not statistical confidence bounds. Allow about +/-1 mm on QRG placements and +/-1.5 mm on photo-only NIC placements. No factory tolerances are available.',
 'reference_urls':{'QRG':'https://www.supermicro.com/QuickRefs/superserver/1U/QRG-1702.pdf',
 'photo':'https://www.supermicro.com/a_images/products/views/1028UX-CR-LL1_rear.jpg',
 'system':'https://www.supermicro.com/en/products/system/1u/1028/SYS-1028UX-CR-LL1.php?parts=SHOW',
 'PSU':'https://store.supermicro.com/media/wysiwyg/productspecs/PWS-751P-1R/PWS-751P-1R_quick_spec.pdf',
 'DE_shell':'https://www.harting.com/sites/default/files/2022-09/Device_Connectivity_D-sub.pdf'},
 'features':features,'fabrication_release':False}
(R/'rear_dimensions.json').write_text(json.dumps(calibration,indent=2))

# Estimate the backplane using *mating-contact* pitch, not an arbitrary package width.
# Seven red contact lines in J8: source page 7 rendered with long edge 6000 px.
sata_pixels=[336,343,350,356,363,370,377]
px_per_contact=float(np.polyfit(np.arange(7),sata_pixels,1)[0])
front_scale=1.27/px_per_contact
board_width=(2269-11)*front_scale
back_scale=board_width/(2337-20)
bp={'status':'scaled manufacturer illustration; approximate, not a supplier mechanical drawing',
 'view':'looking at drive-mating face, x right and z up, origin at lower-left PCB envelope',
 'source':'https://www.supermicro.com/manuals/other/BPN-SAS-815TQ.pdf',
 'pitch_reference':'https://www.te.com/en/product-1735284-1.html',
 'front_page_1based':7,'rear_page_1based':12,'render_long_edge_px':6000,
 'front_crop_origin_px':[1190,1900],'rear_crop_origin_px':[1100,1220],
 'SATA_contact_picked_x_px':sata_pixels,'SATA_contact_pitch_mm':1.27,
 'front_mm_per_px':front_scale,'rear_mm_per_px':back_scale,
 'front_pcb_bounds_px':[11,7,2269,163],'rear_pcb_bounds_px':[20,17,2337,177],
 'PCB_envelope_mm':[rnd(board_width),rnd(160*back_scale)],
 'outline_uncertainty_mm':5.,'lane_pitch_uncertainty_mm':1.5,
 'local_LED_to_connector_uncertainty_mm':1.,
 'lane_pitch_mm':rnd((2150.5-374)/3*back_scale),
 'design_lane_pitch_retained_mm':107.95,
 'connector_housing_centres':[], 'leds':[],
 'note':'The manual is a component-placement illustration. Raster scale can carry drawing simplification. Connector housing centres below are NOT the pin-1 or drive edge datum. Do not identify solder-pad pitch with contact pitch.',
 'board_mount_holes':'not inferred from connector pads; only clearly identified PCB fixing holes may become mounts',
 'optics_action':'LEDs are a vertical pair at a common x. Existing above-drive channels need offset rear pickups; straight rods are not aligned to these targets.'}
for i,(u,ledx) in enumerate(zip([374,966,1558.5,2150.5],[548,1140,1733,2325])):
    bp['connector_housing_centres'].append({'drive':i,'x':rnd((u-20)*back_scale),'z':rnd((177-152.5)*back_scale)})
    for label,v in [(f'D{12+i}',71),(f'D{5+i}',101)]:
        bp['leds'].append({'drive':i,'label':label,'x':rnd((ledx-20)*back_scale),'z':rnd((177-v)*back_scale)})
(R/'reports/backplane_estimates.json').write_text(json.dumps(bp,indent=2))

def polygon(f):
    if f['shape']=='rect':
        x,z,w,h=[f[k] for k in ['x','z','w','h']];return [(x,z),(x+w,z),(x+w,z+h),(x,z+h)]
    return f['points']
def shifted(f,dz):
    g=f.copy()
    if g['shape']=='poly':g['points']=[[x,z+dz] for x,z in g['points']]
    else:g['z']+=dz
    return g
def dxf(path,width,height,fs):
    a=['0','SECTION','2','HEADER','9','$ACADVER','1','AC1015','9','$INSUNITS','70','4','9','$MEASUREMENT','70','1','0','ENDSEC',
       '0','SECTION','2','TABLES','0','TABLE','2','LAYER','70','1','0','LAYER','100','AcDbSymbolTableRecord','100','AcDbLayerTableRecord','2','CUT','70','0','62','7','6','CONTINUOUS','0','ENDTAB','0','ENDSEC',
       '0','SECTION','2','ENTITIES']
    def loop(points):
        a.extend(['0','LWPOLYLINE','100','AcDbEntity','8','CUT','100','AcDbPolyline','90',str(len(points)),'70','1'])
        for x,z in points:a.extend(['10',f'{x:.5f}','20',f'{z:.5f}'])
    loop([(0,0),(width,0),(width,height),(0,height)])
    for f in fs:
        if f['shape']=='circle':a.extend(['0','CIRCLE','100','AcDbEntity','8','CUT','100','AcDbCircle','10',str(f['x']),'20',str(f['z']),'30','0','40',str(f['d']/2)])
        else:loop(polygon(f))
    a.extend(['0','ENDSEC','0','EOF']);path.write_text('\n'.join(a)+'\n')
def svg(path,width,height,fs):
    a=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}">',f'<g transform="translate(0,{height}) scale(1,-1)" fill="none" stroke="black" stroke-width="0.1">',f'<rect x="0" y="0" width="{width}" height="{height}"/>']
    for f in fs:
        if f['shape']=='circle':a.append(f'<circle cx="{f["x"]}" cy="{f["z"]}" r="{f["d"]/2}"/>')
        else:a.append('<polygon points="'+' '.join(f'{x},{z}' for x,z in polygon(f))+'"/>')
    path.write_text(''.join(a)+ '</g></svg>')

upper=[shifted(f,-52) for f in features[len(lower):]]
for name,width,height,fs in [('R1_rear_full_FIT_PATTERN',445,132,features),('R1_rear_lower_FIT_PATTERN',445,52,lower),('R1_rear_upper',445,80,upper)]:
    dxf(R/'cut'/f'{name}.dxf',width,height,fs);svg(R/'cut'/f'{name}.svg',width,height,fs)
# These straight strips attach the card bracket ends by compression; no complex bends.
for name,span in [('R1_FH_clamp_strip',43),('R1_LP_clamp_strip',25)]:
    fs=[dict(shape='circle',x=4,z=4,d=3.4),dict(shape='circle',x=4,z=4+span,d=3.4)]
    dxf(R/'cut'/f'{name}.dxf',8,span+8,fs);svg(R/'cut'/f'{name}.svg',8,span+8,fs)

scad=['// R1 fitted-pattern rear. x right viewed from rear, y = sheet thickness, z up.',
      '// Lower panel: two 0.396875 mm sheets; upper: one. Exact bracket load capacity untested.',
      '$fn=40; part="assembly"; // assembly, lower, upper',
      'module lower(){rotate([90,0,0])linear_extrude(0.79375)difference(){square([445,52]);']
def scad_cut(f):
    if f['shape']=='circle':return f'translate([{f["x"]},{f["z"]}])circle(d={f["d"]});'
    return 'polygon('+json.dumps(polygon(f))+');'
scad+=list(map(scad_cut,lower))+['}}','module upper(){rotate([90,0,0])linear_extrude(0.396875)difference(){square([445,80]);']+list(map(scad_cut,upper))+['}}',
 'if(part=="lower") lower();','if(part=="upper") upper();','if(part=="assembly"){color("silver")lower();translate([0,0,52])color("#a6b2bd")upper();}']
(R/'cad/rear_panel.scad').write_text('\n'.join(scad))
with (R/'reports/apertures.csv').open('w',newline='') as f:
    w=csv.writer(f);w.writerow(['id','shape','x_mm','z_mm','width_mm','height_mm','diameter_mm','basis','position_estimate_mm'])
    for a in features:w.writerow([a['id'],a['shape'],a.get('x',''),a.get('z',''),a.get('w',''),a.get('h',''),a.get('d',''),a['basis'],a['position_uncertainty_mm']])

# Check topology at drawing scale: bounds, hole separation, and all DXF entities closed.
def bbox(f):
    if f['shape']=='circle':return [f['x']-f['d']/2,f['z']-f['d']/2,f['x']+f['d']/2,f['z']+f['d']/2]
    ps=polygon(f);return [min(x for x,z in ps),min(z for x,z in ps),max(x for x,z in ps),max(z for x,z in ps)]
overlaps=[];edge=1e9
for i,f in enumerate(features):
    x,z,X,Z=bbox(f);assert x>=0 and z>=0 and X<=W and Z<=H,f
    edge=min(edge,x,z,W-X,H-Z)
    for g in features[:i]:
        a,b,A,B=bbox(g)
        if min(X,A)>max(x,a) and min(Z,B)>max(z,b):overlaps.append([f['id'],g['id']])
assert not overlaps,overlaps
checks={'features':len(features),'lower_features':len(lower),'all_apertures_inside_panel':True,'overlapping_aperture_bounding_boxes':overlaps,'minimum_edge_margin_mm':rnd(edge),'CAD_solid_engine_tested':False,'hardware_fit_tested':False,'backplane_pitch_estimate_mm':bp['lane_pitch_mm'],'grille_open_area_mm2':44*25,'grille_previous_open_area_mm2':75*3.6**2}
(R/'reports/checks.json').write_text(json.dumps(checks,indent=2))

# Exact-coordinate drawing, not a synthetic product image.
font=lambda n:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',n)
im=Image.new('RGB',(1900,1160),'#f3f6f9');d=ImageDraw.Draw(im)
d.text((60,30),'Rear panel R1 / CSE-119UTS layout carried into 3U',font=font(34),fill='#17394f')
d.text((60,82),'445 x 132 mm body | factory lower layout at original scale | larger exhaust area above',font=font(22),fill='#526d7d')
scale=4;ox,oy=60,690
def screen(x,z):return (ox+x*scale,oy-z*scale)
d.rectangle([screen(0,H),screen(W,0)],fill='#cdd8e0',outline='#17394f',width=3)
for f in features:
    if f['shape']=='circle':
        x,z=f['x'],f['z'];rr=f['d']/2;d.ellipse([screen(x-rr,z+rr),screen(x+rr,z-rr)],fill='#f3f6f9',outline='#3b6178')
    else:d.polygon([screen(x,z) for x,z in polygon(f)],fill='#f3f6f9',outline='#3b6178',width=1)
d.line([screen(0,52),screen(W,52)],fill='#7e98a9',width=2)
for text,x,z in [('PSU 1',45,24.7),('PSU 2',121.5,24.7),('LP',276,34.5),('FH 1',378,14.5),('FH 2',378,34.8)]:
    p=screen(x,z);d.text(p,text,font=font(20),anchor='mm',fill='#17394f')
d.text((60,730),'LEFT TO RIGHT: dual PSUs | four LAN ports | USB + IPMI | COM / UID / VGA | two full-height slots',font=font(23),fill='#17394f')
d.text((60,772),'The low-profile slot sits above COM / VGA. Orange reference notes below describe what was scaled.',font=font(21),fill='#526d7d')
for i,t in enumerate(['Published references: 437 mm OEM body width; 73.5 x 40 mm PSU cross-section; 24.99 mm DE-shell screw pitch.',
 'Scaled cross-checks: PSU 73.55 x 40.02 mm; COM screw spacing 25.10 mm; full-height slot spacing 20.34 mm.',
 'Port positions are estimates (~1 mm; NIC ~1.5 mm). New cut clearances and clamp-strip holes are design choices.',
 'Make a 1:1 fit pattern first. Rear sheet locates interfaces; separate PSU guides and riser supports carry the loads.']):
    d.text((60,840+i*48),t,font=font(22),fill='#855126' if i>1 else '#526d7d')
d.text((60,1085),'DXF / SVG files are in millimetres. Existing full-chassis Rev B remains separate from this module.',font=font(22),fill='#526d7d')
im.save(R/'drawings/rear_panel.png')

# Capture source provenance without bundling copyrighted manuals or large rasters.
manifest={}
for name in ['QRG-1702.pdf','BPN-SAS-815TQ.pdf','oem_rear.jpg']:
    p=R/'reference'/name
    if p.exists():manifest[name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size}
(R/'reference/manifest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(checks,indent=2))
