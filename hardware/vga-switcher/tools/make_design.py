"""Single source of component, pin, footprint and placement information."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parts = []
def pad(n,x,y,w,h,kind='smd',drill=0,shape='rect'):
    return dict(num=str(n),x=x,y=y,w=w,h=h,kind=kind,drill=drill,shape=shape)
def part(ref,value,mpn,fp,group,x,y,pins,pads,body,rotation=0):
    p=dict(ref=ref,value=value,mpn=mpn,footprint='VGA_Switch:'+fp,group=group,x=x,y=y,rotation=rotation,
           pins={str(k):dict(name=v[0],net=v[1],type=v[2] if len(v)>2 else 'passive') for k,v in pins.items()},pads=pads,body=body)
    parts.append(p)
    return p
def two(ref,value,mpn,fp,group,x,y,nets,spacing=1.9,w=1.2,h=1.4,rotation=0):
    return part(ref,value,mpn,fp,group,x,y,{1:('1',nets[0]),2:('2',nets[1])},
                [pad(1,-spacing/2,0,w,h),pad(2,spacing/2,0,w,h)],[-spacing/2-0.8,-1,spacing/2+0.8,1],rotation)

signal_pins={1:'R',2:'G',3:'B',12:'SDA',13:'HS',14:'VS',15:'SCL'}
for idx,(x,y) in enumerate([(28,30),(28,68),(28,106),(126,68)],1):
    pref=f'I{idx}' if idx<4 else 'OUT'
    pins={i:(signal_pins.get(i,{4:'RESERVED',5:'GND',6:'R_RTN',7:'G_RTN',8:'B_RTN',9:'+5V',10:'SYNC_RTN',11:'RESERVED'}.get(i,'')),
          f'{pref}_{signal_pins[i]}' if i in signal_pins else ('GND' if i in [5,6,7,8,10,16] else ('5V_FUSED' if idx==4 and i==9 else None))) for i in range(1,17)}
    pins[16]=('SHELL','GND')
    pads=[]
    # Component top view. Female mating-face numbering is mirrored from this view.
    for i in range(1,16):
        row=(i-1)//5; col=(i-1)%5
        px=-2.29*col+(1.145 if row==1 else 0)+4.315
        py=1.98*row-1.98
        pads.append(pad(i,px,py,1.6,1.6,'thru_hole',1.10,'rect' if i==1 else 'circle'))
    pads.extend([pad(16,-12.5,0,4.3,4.3,'thru_hole',3.25,'circle'),pad(16,12.5,0,4.3,4.3,'thru_hole',3.25,'circle')])
    part(f'J{idx}',f'VGA {"IN "+str(idx) if idx<4 else "OUT"}','180-015-213R001','HD15_NorComp_180_015_213R001','inputs' if idx<4 else 'output',x,y,pins,pads,[-15.5,-6.3,15.5,6.3])
    # Low-capacitance shunt ESD protection, placed immediately inward of connectors.
    for j,s in enumerate(['R','G','B','HS','VS','SCL','SDA']):
        dp=two(f'D{(idx-1)*7+j+1}', 'PESD5V0F1BL-Q', 'PESD5V0F1BL-QYL','SOD882','esd',x-9+j*3,y+9,(f'{pref}_{s}','GND'),0.8,0.5,0.65,90)
        dp['body']=[-.5,-.3,.5,.3]

sw_names={1:'SEL',2:'S1A',3:'S2A',4:'DA',5:'S1B',6:'S2B',7:'DB',8:'GND',9:'DC',10:'S2C',11:'S1C',12:'DD',13:'S2D',14:'S1D',15:'~{EN}',16:'VCC'}
for u,(x,y,a,b,out,sel,signals) in enumerate([
    (61,47,'I1','I2','MID','SEL_A',['R','G','B','HS']),
    (61,83,'I1','I2','MID','SEL_A',['VS','SCL','SDA',None]),
    (94,47,'MID','I3','OUT','SEL_B',['R','G','B','HS']),
    (94,83,'MID','I3','OUT','SEL_B',['VS','SCL','SDA',None])],1):
    nets={1:sel,8:'GND',15:'OE_N',16:'3V3'}
    for sig,(p1,p2,po) in zip(signals,[(2,3,4),(5,6,7),(11,10,9),(14,13,12)]):
        for p,prefix in [(p1,a),(p2,b),(po,out)]: nets[p]=f'{prefix}_{sig}' if sig else None
    pins={p:(sw_names[p],nets[p], 'input' if p in [1,15] else 'power_in' if p in [8,16] else 'passive') for p in range(1,17)}
    pads=[pad(p,-2.7,-4.445+1.27*(p-1),1.55,0.6) if p<=8 else pad(p,2.7,-4.445+1.27*(16-p),1.55,0.6) for p in range(1,17)]
    part(f'U{u}','TS3V340D','TS3V340DR','SOIC16_3.9x9.9_P1.27','mux',x,y,pins,pads,[-1.95,-4.95,1.95,4.95])
    two(f'C{u}','100nF 16V X7R','GRM21BR71C104KA01L','C0805','power',x+6.5,y-4.5,('3V3','GND'),rotation=90)

part('U5','AP2112K-3.3','AP2112K-3.3TRG1','SOT23_5','power',65,110,
     {1:('VIN','5V_FUSED','power_in'),2:('GND','GND','power_in'),3:('EN','5V_FUSED','input'),4:('NC',None),5:('VOUT','3V3','power_out')},
     [pad(1,-1.1,-.95,1.0,.6),pad(2,-1.1,0,1.0,.6),pad(3,-1.1,.95,1.0,.6),pad(4,1.1,.95,1.0,.6),pad(5,1.1,-.95,1.0,.6)],[-.8,-1.45,.8,1.45])
two('C5','1uF 16V X7R','GRM21BR71C105KA01L','C0805','power',59,110,('5V_FUSED','GND'),rotation=90)
two('C6','1uF 16V X7R','GRM21BR71C105KA01L','C0805','power',71,110,('3V3','GND'),rotation=90)
two('C7','10uF 16V X5R','GRM21BR61C106KE15L','C0805','power',54,110,('5V_FUSED','GND'),rotation=90)
two('F1','PTC 0.5A','MF-MSMF050-2','Fuse1812','power',49,120,('5V_IN','5V_FUSED'),4.4,1.8,3.6)
part('J5','5V INPUT','B2B-XH-A(LF)(SN)','JST_XH_1x02','power',35,120,{1:('5V_IN','5V_IN'),2:('GND','GND')},
     [pad(1,-1.25,0,1.7,1.7,'thru_hole',1,'rect'),pad(2,1.25,0,1.7,1.7,'thru_hole',1,'circle')],[-3.7,-3.4,3.7,2.4])
part('J6','PI CONTROL','B6B-XH-A(LF)(SN)','JST_XH_1x06','control',106,113,
     {1:('GND','GND'),2:('SEL_A','GPIO_A'),3:('SEL_B','GPIO_B'),4:('ENABLE','GPIO_EN'),5:('GND','GND'),6:('NC',None)},
     [pad(i,-6.25+(i-1)*2.5,0,1.7,1.7,'thru_hole',1,'rect' if i==1 else 'circle') for i in range(1,7)],[-8.7,-3.4,8.7,2.4])
for n,(name,net,x) in enumerate([('GPIO_A','SEL_A',90),('GPIO_B','SEL_B',97),('GPIO_EN','EN_GATE',104)],1):
    two(f'R{n}','100R 1%' if n==3 else '1k 1%','RC0805FR-07100RL' if n==3 else 'RC0805FR-071KL','R0805','control',x,103,(name,net),rotation=90)
    two(f'R{n+3}','4.7k 1%' if n==3 else '100k 1%','RC0805FR-074K7L' if n==3 else 'RC0805FR-07100KL','R0805','control',x+3,103,(net,'GND'),rotation=90)
two('R7','10k 1%','RC0805FR-0710KL','R0805','control',113,97,('3V3','OE_N'),rotation=90)
part('Q1','AO3400A','AO3400A','SOT23','control',108,97,
     {1:('G','EN_GATE','input'),2:('S','GND'),3:('D','OE_N')},
     [pad(1,-1.1,-.95,1,.6),pad(2,-1.1,.95,1,.6),pad(3,1.1,0,1,.6)],[-.8,-1.45,.8,1.45])
for i,(x,y) in enumerate([(7,12),(143,12),(7,123),(143,123)],1):
    part(f'H{i}','M3 mounting','MECHANICAL','MountingHole_3.2','mechanical',x,y,{},[pad('',0,0,3.2,3.2,'np_thru_hole',3.2,'circle')],[-3,-3,3,3])

design=dict(title='VGA 3:1 switcher',revision='A prototype',board=dict(width=150,height=132,layers=4,thickness=1.6),parts=parts)
(ROOT/'design.json').write_text(json.dumps(design,indent=2)+'\n')
print(f'{len(parts)} parts; wrote design.json')
