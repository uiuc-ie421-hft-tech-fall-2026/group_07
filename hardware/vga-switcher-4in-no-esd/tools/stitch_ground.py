"""Place accessible 0.6 mm-ID rivets to connect isolated ground copper.

Candidate geometry is checked before placement; native refill/DRC and the
independent copper audit remain mandatory afterward. Does not route signals.
"""
import json,math,sys
from pathlib import Path
import pcbnew as k
ROOT=Path(__file__).resolve().parents[1]
b=k.LoadBoard(str(ROOT/'vga4.kicad_pcb'))
design=json.loads((ROOT/'design.json').read_text())
width,height=design['board']['width'],design['board']['height']
mm=k.FromMM
ground=b.FindNet('/GND')
items=list(b.GetTracks())+[p for f in b.GetFootprints() for p in f.Pads()]
def poly(item,layer,clearance=0):
    out=k.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(out,layer,mm(clearance),mm(.001),k.ERROR_OUTSIDE)
    return out
def overlap(a,d):
    if not a.BBox().Intersects(d.BBox()):return 0
    intersection=k.SHAPE_POLY_SET(a);intersection.BooleanIntersection(d)
    return intersection.Area()/1e12
def circle(x,y,r=.7):
    shape=k.SHAPE_POLY_SET();shape.NewOutline()
    for j in range(64):
        theta=j*math.tau/64
        shape.Append(mm(x+r*math.cos(theta)),mm(y+r*math.sin(theta)))
    return shape
zones={z.GetLayer():z for z in b.Zones() if not z.GetIsRuleArea()}
front=zones[k.F_Cu].GetFilledPolysList(k.F_Cu)
back=zones[k.B_Cu].GetFilledPolysList(k.B_Cu)
assert back.OutlineCount()>0,'No bottom ground copper'
# Route crossings can enclose empty islands. Stitch only to the dominant
# bottom region; never assume two disjoint polygons are electrically joined.
regions=[back.UnitSet(i) for i in range(back.OutlineCount())]
back=max(regions,key=lambda r:r.Area())
assert back.Area()/sum(r.Area() for r in regions)>.95,'Review fragmented bottom ground'
obstacles=[]
drill_obstacles=[]
for item in items:
    for layer in (k.F_Cu,k.B_Cu):
        if item.IsOnLayer(layer) and item.GetNetCode()!=ground.GetNetCode():
            obstacles.append(poly(item,layer,.305))
    if isinstance(item,k.PAD):drill_obstacles.append(poly(item,k.F_Cu,.15))
for z in b.Zones():
    if z.GetIsRuleArea():obstacles.append(z.Outline())
gpads=[(p,poly(p,k.F_Cu)) for p in items if isinstance(p,k.PAD) and p.GetNetCode()==ground.GetNetCode()]
gvia=[circle(k.ToMM(v.GetPosition().x),k.ToMM(v.GetPosition().y)) for v in items if isinstance(v,k.PCB_VIA) and v.GetNetCode()==ground.GetNetCode()]
added=[];failed=[]
jobs=[]
if '--local-returns' in sys.argv:
    for refpin in ('C1.2','C5.2','J3.6','J5.6'):
        p,shape=next((p,s) for p,s in gpads if p.GetParentFootprint().GetReference()+'.'+p.GetNumber()==refpin)
        island=next(front.UnitSet(i) for i in range(front.OutlineCount()) if overlap(shape,front.UnitSet(i))>1e-8)
        jobs.append((refpin,island,[p]))
else:
    for index in range(front.OutlineCount()):
        island=front.UnitSet(index)
        pads=[p for p,shape in gpads if overlap(shape,island)>1e-8]
        if pads and not any(overlap(shape,island)>.01 for shape in gvia):jobs.append((index,island,pads))
for index,island,pads in jobs:
    candidates=set()
    for p in pads:
        px,py=k.ToMM(p.GetPosition().x),k.ToMM(p.GetPosition().y)
        for dx in range(-24,25):
            for dy in range(-24,25):
                x,y=round(px*4)/4+dx*.25,round(py*4)/4+dy*.25
                if 1.5<x<width-1.5 and 1.5<y<height-1.5:candidates.add((x,y))
    def rank(point):
        return min((point[0]-k.ToMM(p.GetPosition().x))**2+(point[1]-k.ToMM(p.GetPosition().y))**2 for p in pads)
    choice=None
    for x,y in sorted(candidates,key=lambda pt:(rank(pt),pt)):
        shape=circle(x,y)
        if overlap(shape,island)<.1 or overlap(shape,back)<.1:continue
        if any(overlap(shape,o)>1e-8 for o in obstacles):continue
        if any(overlap(circle(x,y,.45),o)>1e-8 for o in drill_obstacles):continue
        if any(overlap(circle(x,y,1.01),o)>1e-8 for o in gvia):continue
        choice=(x,y,shape);break
    labels=[p.GetParentFootprint().GetReference()+'.'+p.GetNumber() for p in pads]
    if choice is None:
        failed.append(dict(island=index,pads=labels));continue
    x,y,shape=choice
    assert sum(isinstance(t,k.PCB_VIA) for t in b.GetTracks())<50,'Rivet budget exhausted'
    v=k.PCB_VIA(b);v.SetPosition(k.VECTOR2I(mm(x),mm(y)));v.SetWidth(mm(1.4));v.SetDrill(mm(.9));v.SetLayerPair(k.F_Cu,k.B_Cu);v.SetNet(ground);b.Add(v)
    gvia.append(shape)
    added.append(dict(x=x,y=y,pads=labels))
b.BuildConnectivity();k.ZONE_FILLER(b).Fill(b.Zones())
k.SaveBoard(str(ROOT/'vga4.kicad_pcb'),b)
(ROOT/'reports/ground-stitch-placement.json').write_text(json.dumps(dict(added=added,unresolved=failed),indent=2)+'\n')
print(json.dumps(dict(added=added,unresolved=failed),indent=2))
