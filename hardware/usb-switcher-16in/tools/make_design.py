"""Explicit electrical source for a separate USB16 prototype. No fabricated performance claim."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
parts=[]
def pad(n,x,y,w,h,kind='smd',drill=0,shape='rect'):
    return dict(num=str(n),x=x,y=y,w=w,h=h,kind=kind,drill=drill,shape=shape)
def part(ref,value,mpn,fp,group,x,y,pins,pads,body,sheet,rotation=0,url=''):
    p=dict(ref=ref,value=value,mpn=mpn,footprint='USB_Switch16:'+fp,group=group,x=x,y=y,
           rotation=rotation,pins={str(k):dict(name=v[0],net=v[1],type=v[2] if len(v)>2 else 'passive') for k,v in pins.items()},
           pads=pads,body=body,schematic_sheet=sheet,datasheet=url)
    parts.append(p);return p
def two(ref,value,mpn,nets,x,y,sheet,group='control',rotation=0):
    return part(ref,value,mpn,'0805','capacitor' if ref.startswith('C') else group,x,y,
                {1:('1',nets[0]),2:('2',nets[1])},[pad(1,-1,0,1.2,1.45),pad(2,1,0,1.2,1.45)],[-1,-.625,1,.625],sheet,rotation)
def res(ref,value,nets,x,y,sheet):
    mpn={'100k':'RC0805FR-07100KL','1M':'RC0805FR-071ML','10k':'RC0805FR-0710KL','1k':'RC0805FR-071KL','100R':'RC0805FR-07100RL','4.7k':'RC0805FR-074K7L'}[value]
    return two(ref,value+' 1%',mpn,nets,x,y,sheet)
def cap(n,net,x,y,sheet,value='100nF'):
    return two('C'+str(n),value+' 16V X7R','GRM21BR71C104KA01L' if value=='100nF' else 'GRM21BR71C105KA01L',(net,'GND'),x,y,sheet,'power')
def soic(n,wide=False):
    cx=4.65 if wide else 2.7
    return [pad(i,-cx if i<=n//2 else cx,((i-1) if i<=n//2 else (n-i))*1.27-(n//2-1)*.635,1.8 if wide else 1.55,.6) for i in range(1,n+1)]
def fet(ref,gate,drain,x,y,sheet):
    return part(ref,'DMN2056U','DMN2056U-7','SOT23_G1S2D3','host_sense' if int(ref[1:])<=16 else 'control',x,y,
        {1:('G',gate,'input'),2:('S','GND'),3:('D',drain)},
        [pad(1,-1.1,-.95,1,.6),pad(2,-1.1,.95,1,.6),pad(3,1.1,0,1,.6)],[-.8,-1.45,.8,1.45],sheet,
        url='https://www.diodes.com/assets/Datasheets/DMN2056U.pdf')
def lands(ref,value,names,x,y,sheet):
    return part(ref,value,'WIRE-SOLDER-PADS','WirePads_'+str(len(names)),'harness',x,y,
        {i+1:(name,net) for i,(name,net) in enumerate(names)},
        [pad(i+1,(i-(len(names)-1)/2)*2.5,0,1.5,3) for i in range(len(names))],
        [-len(names)*1.25,-1.5,len(names)*1.25,1.5],sheet)

# Sixteen independent USB-A server leads. VBUS reaches only a MOSFET gate divider.
for i in range(1,17):
    sheet=f'Hosts_{1+4*((i-1)//4):02d}_{4+4*((i-1)//4):02d}'
    x=12+((i-1)%8)*19; y=12 if i<=8 else 48
    lands(f'J{i}',f'HOST {i:02d} USB-A LEAD', [('VBUS',f'H{i:02d}_VBUS'),('D-',f'H{i:02d}_DM'),('D+',f'H{i:02d}_DP'),('GND','GND'),('SHIELD','GND')],x,y,sheet)
    fet(f'Q{i}',f'H{i:02d}_GATE',f'H{i:02d}_ABSENT',x,y+8,sheet)
    res('R'+str(100+i),'100k',(f'H{i:02d}_VBUS',f'H{i:02d}_GATE'),x-4,y+5,sheet)
    res('R'+str(200+i),'1M',(f'H{i:02d}_GATE','GND'),x-4,y+10,sheet)
    res('R'+str(300+i),'10k',('3V3',f'H{i:02d}_ABSENT'),x+4,y+9,sheet)

# Heap numbering: U1 root selects S3; U8..15 leaves select S0.
USB_URL='https://toshiba.semicon-storage.com/info/TC7USB40FT_datasheet_en_20230516.pdf?did=14052&prodName=TC7USB40FT'
for i in range(1,16):
    level=i.bit_length()-1; bit=3-level
    out='PI' if i==1 else f'N{i}'
    left=f'H{2*(i-8)+1:02d}' if i>=8 else f'N{2*i}'
    right=f'H{2*(i-8)+2:02d}' if i>=8 else f'N{2*i+1}'
    pins={n:('NC',None) for n in (1,7,8,14)}
    pins.update({2:('S',f'S{bit}','input'),3:('1D+',left+'_DP'),4:('2D+',right+'_DP'),5:('D+',out+'_DP'),
        6:('GND','GND','power_in'),9:('D-',out+'_DM'),10:('2D-',right+'_DM'),11:('1D-',left+'_DM'),
        12:('OE_N','USB_OE_N','input'),13:('VCC','3V3','power_in')})
    x=80+(i-1.5*2**level+.5)*19*(2**(3-level));y=108-level*12
    pads=[pad(n,-2.86 if n<=7 else 2.86,((n-1) if n<=7 else (14-n))*.65-1.95,1.2,.35) for n in range(1,15)]
    p=part(f'U{i}','TC7USB40FT','TC7USB40FT(EL)','TSSOP14_P065_PAD035','usb_mux',x,y,pins,pads,[-2.2,-2.5,2.2,2.5],'USB_tree',url=USB_URL)
    p.update(select_bit=bit,input_prefixes=[left,right],output_prefix=out)
    cap(i,'3V3',x+5,y-3,'USB_tree')

SHEET='Sense_and_control'
# Sense mux sees ONLY local drain pullups, never any host VBUS directly.
pins={1:('COM','SELECTED_ABSENT'),10:('S0','S0','input'),11:('S1','S1','input'),12:('GND','GND','power_in'),
      13:('S3','S3','input'),14:('S2','S2','input'),15:('EN','GND','input'),24:('VCC','3V3','power_in')}
for channel,pin in enumerate([9,8,7,6,5,4,3,2,23,22,21,20,19,18,17,16]):pins[pin]=(f'I{channel}',f'H{channel+1:02d}_ABSENT')
part('U16','CD74HC4067M','CD74HC4067M96','SOIC24_WIDE','sense_mux',30,113,pins,soic(24,True),[-3.75,-7.7,3.75,7.7],SHEET,url='https://www.ti.com/lit/ds/symlink/cd74hc4067.pdf')
res('R1','10k',('3V3','SELECTED_ABSENT'),39,116,SHEET)
pins={7:('GND','GND','power_in'),14:('VCC','3V3','power_in')}
for a,b in [(1,2),(3,4),(5,6),(9,8),(11,10),(13,12)]:
    pins[a]=(f'A{a}','SELECTED_ABSENT' if a==1 else 'ALLOW' if a==3 else 'GND','input')
    pins[b]=(f'Y{b}','HOST_PRESENT' if a==1 else 'OE_LOGIC' if a==3 else None,'output')
part('U17','SN74HC14','SN74HC14DR','SOIC14','logic',49,114,pins,soic(14),[-1.95,-4.325,1.95,4.325],SHEET,url='https://www.ti.com/lit/ds/symlink/sn74hc14.pdf')
pins={7:('GND','GND','power_in'),14:('VCC','3V3','power_in')}
for a,b,o in [(1,2,3),(4,5,6),(9,10,8),(12,13,11)]:
    pins[a]=(f'A{a}','REQUEST' if a==1 else 'GND','input');pins[b]=(f'B{b}','HOST_PRESENT' if a==1 else 'GND','input')
    pins[o]=(f'Y{o}','ALLOW' if a==1 else None,'output')
part('U18','SN74HC08','SN74HC08DR','SOIC14','logic',61,128,pins,soic(14),[-1.95,-4.325,1.95,4.325],SHEET,url='https://www.ti.com/lit/ds/symlink/sn74hc08.pdf')
# A spare Schmitt inverter and LVC244 channel actively drive OE in both directions.
# A passive 6.67k effective pull-up alone is too slow for fifteen OE input loads.
# Distributed pull-ups: one on every USB mux avoids a floating OE if one control trace opens.
for i in range(1,16):
    u=next(p for p in parts if p['ref']==f'U{i}')
    res(f'R{400+i}','100k',('3V3','USB_OE_N'),u['x']+5,u['y']+3,'USB_tree')

# LVC input buffer has Ioff; host/Pi GPIO cannot parasitically power the switched board.
pins={1:('OE1_N','GND','input'),19:('OE2_N','GND','input'),10:('GND','GND','power_in'),20:('VCC','3V3','power_in')}
io=[(2,18),(4,16),(6,14),(8,12),(11,9),(13,7),(15,5),(17,3)]
for index,(a,o) in enumerate(io):
    name=f'S{index}' if index<4 else 'REQUEST' if index==4 else 'USB_OE_N' if index==5 else None
    pins[a]=(f'A{index+1}','OE_LOGIC' if index==5 else name+'_IN' if name else 'GND','input')
    pins[o]=(f'Y{index+1}',name,'output')
part('U20','SN74LVC244A','SN74LVC244ADWR','SOIC20_WIDE','logic',108,128,pins,soic(20,True),[-3.75,-6.425,3.75,6.425],SHEET,url='https://www.ti.com/lit/ds/symlink/sn74lvc244a.pdf')
for index,name in enumerate(['S0','S1','S2','S3','REQUEST']):
    res(f'R{10+index}','1k',(f'GPIO_{name}',name+'_IN'),91+index*9,139,SHEET)
    res(f'R{20+index}','100k',(name+'_IN','GND'),91+index*9,143,SHEET)
# Status is open drain with a Pi-domain pullup, not a push-pull cross-domain output.
fet('Q18','HOST_PRESENT','PI_HOST_ABSENT',138,128,SHEET)
res('R4','10k',('PI_3V3','PI_HOST_ABSENT'),146,125,SHEET)
lands('J18','PI CONTROL',[('GND','GND'),('S0','GPIO_S0'),('S1','GPIO_S1'),('S2','GPIO_S2'),('S3','GPIO_S3'),
    ('REQUEST','GPIO_REQUEST'),('ABSENT_OD','PI_HOST_ABSENT'),('PI_3V3','PI_3V3'),('GND','GND')],118,155,SHEET)

# Board supply only, from the PoE-powered Pi header. This board does not power the Pi.
lands('J19','BOARD LOCAL 5V',[('5V','5V_IN'),('GND','GND')],15,137,SHEET)
part('F1','PTC 0.5A','MF-MSMF050-2','Fuse1812','power',24,137,{1:('1','5V_IN'),2:('2','5V_FUSED')},
     [pad(1,-2.2,0,1.8,3.6),pad(2,2.2,0,1.8,3.6)],[-2.3,-1.6,2.3,1.6],SHEET)
part('U19','AP2112K-3.3','AP2112K-3.3TRG1','SOT23_5','power',35,137,
     {1:('VIN','5V_FUSED','power_in'),2:('GND','GND','power_in'),3:('EN','5V_FUSED','input'),4:('NC',None),5:('VOUT','3V3','power_out')},
     [pad(1,-1.1,-.95,1,.6),pad(2,-1.1,0,1,.6),pad(3,-1.1,.95,1,.6),pad(4,1.1,.95,1,.6),pad(5,1.1,-.95,1,.6)],[-.8,-1.45,.8,1.45],SHEET,
     url='https://www.diodes.com/assets/Datasheets/AP2112.pdf')
cap(19,'5V_FUSED',29,143,SHEET,'1uF');cap(21,'3V3',40,143,SHEET,'1uF')
for i in (16,17,18,20):
    u=next(p for p in parts if p['ref']==f'U{i}');cap(i,'3V3',u['x']+7,u['y']-7,SHEET)
lands('J17','PI USB DATA ONLY',[('D-','PI_DM'),('D+','PI_DP'),('GND','GND'),('SHIELD','GND')],80,116,'USB_tree')
for i,(x,y) in enumerate([(5,5),(165,5),(5,155),(165,155)],1):
    part(f'H{i}','M3 NPTH','MECHANICAL','MountingHole_3.2','mechanical',x,y,{},[pad('',0,0,3.2,3.2,'np_thru_hole',3.2,'circle')],[-3,-3,3,3],'')
# Reserve real pad/body envelopes for this preliminary placement. This does not
# solve differential routing or choose an impedance stackup.
def envelope(p,x,y):
    x0,y0,x1,y1=p['body']
    for a in p['pads']:
        x0=min(x0,a['x']-a['w']/2);x1=max(x1,a['x']+a['w']/2)
        y0=min(y0,a['y']-a['h']/2);y1=max(y1,a['y']+a['h']/2)
    return x+x0-.55,y+y0-.55,x+x1+.55,y+y1+.55
placed=[]
priority={'H':0,'J':1,'U':2,'Q':3,'C':4,'F':5,'R':6}
offsets=sorted([(dx*.5,dy*.5) for dx in range(-60,61) for dy in range(-60,61)],key=lambda v:(v[0]**2+v[1]**2,abs(v[1]),v[0]))
for p in sorted(parts,key=lambda p:(priority[p['ref'][0]],int(p['ref'][1:]))):
    for dx,dy in offsets:
        box=envelope(p,p['x']+dx,p['y']+dy)
        if box[0]<.6 or box[1]<.6 or box[2]>169.4 or box[3]>159.4:continue
        if any(not(box[2]<=b[0] or b[2]<=box[0] or box[3]<=b[1] or b[3]<=box[1]) for b in placed):continue
        p['x']+=dx;p['y']+=dy;placed.append(box);break
    else:raise ValueError('No preliminary placement space for '+p['ref'])
design=dict(title='USB 16-host selector — separate prototype board',revision='U1 CIRCUIT DRAFT',
    power_flag_nets=['GND','5V_FUSED'],
    status='SCHEMATIC DESIGN / PCB PLACEMENT; NOT FABRICATION RELEASED',
    board=dict(width=170,height=160,layers=2,thickness=1.6,thickness_confirmed=False,min_track_width=.3,min_clearance=.3,
        solder_mask=False,silkscreen=False,plated_component_holes=False,max_rivets=50),
    architecture=dict(host_count=16,usb_switches=15,selected_switch_depth=4,selected_channel='1+S0+2*S1+4*S2+8*S3',
        enable='REQUEST and HOST_PRESENT',vbus='16 independent MOSFET gate sense loads; no host-to-local power connection',
        status='PI_HOST_ABSENT is low when selected host VBUS is sensed present',
        watchdog=False,usb_speed='480 Mbps qualification target; not verified'),parts=parts)
(ROOT/'design.json').write_text(json.dumps(design,indent=2)+'\n',encoding='utf-8')
print(f'Wrote {len(parts)} footprints / {len(parts)-4} electrical components')

if __name__=='__main__':pass
