"""Read-only copper audit using KiCad's loaded board, not design.json.

Run with KiCad's Python environment. Actual copper polygons must overlap on
the same layer. Every saved filled-plane polygon, including its holes, is a
separate node. Via continuity assumes an installed and soldered copper rivet.
Native DRC remains required for shorts, clearances and manufacturing rules.
"""
import hashlib
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--board', type=Path, default=ROOT/'vga4.kicad_pcb')
parser.add_argument('--output', type=Path, default=ROOT/'reports/copper-audit.json')
args = parser.parse_args()
source = args.board
before = source.read_bytes()
b = k.LoadBoard(str(source))
c = b.GetConnectivity()
tracks = list(b.GetTracks())
pads = [p for f in b.GetFootprints() for p in f.Pads() if p.GetNetCode()]
items = tracks + pads
uid = lambda x: x.m_Uuid.AsString()
mm = lambda x: round(k.ToMM(x), 6)
xy = lambda p: [mm(p.x), mm(p.y)]
nodes = {uid(x): x for x in items}
graph = {i: set() for i in nodes}
plane_nodes = {}
plane_contacts = defaultdict(list)

def join(a, d):
    graph[a].add(d)
    graph[d].add(a)

# Build copper polygons from the saved board. Pairwise contact requires real
# area overlap on the same layer; shared net names are only a search filter.
geometry = {}
layer_contacts = defaultdict(set)
for item in items:
    for layer in (k.F_Cu,k.B_Cu):
        if not item.IsOnLayer(layer):continue
        shape=k.SHAPE_POLY_SET()
        item.TransformShapeToPolygon(shape,layer,0,k.FromMM(.001),k.ERROR_INSIDE)
        if isinstance(item,k.PCB_VIA):
            hole=k.SHAPE_POLY_SET();hole.NewOutline()
            center=item.GetPosition();radius=item.GetDrillValue()/2
            for j in range(96):
                a=j*math.tau/96
                hole.Append(round(center.x+radius*math.cos(a)),round(center.y+radius*math.sin(a)))
            shape.BooleanSubtract(hole)
        geometry[(uid(item),layer)]=shape

def overlap(a,d):
    if not a.BBox().Intersects(d.BBox()):return False
    common=k.SHAPE_POLY_SET(a)
    common.BooleanIntersection(d)
    return common.Area()>1

for layer in (k.F_Cu,k.B_Cu):
    groups=defaultdict(list)
    for item in items:
        if (uid(item),layer) in geometry:groups[item.GetNetCode()].append(item)
    for group in groups.values():
        for i,item in enumerate(group):
            for other in group[i+1:]:
                if overlap(geometry[(uid(item),layer)],geometry[(uid(other),layer)]):
                    join(uid(item),uid(other))
                    layer_contacts[(uid(item),uid(other))].add(layer)
                    layer_contacts[(uid(other),uid(item))].add(layer)

# Every disconnected filled polygon is an independent node, including its holes.
for zone in b.Zones():
    if zone.GetIsRuleArea():continue
    for layer in zone.GetLayerSet().Seq():
        poly=zone.GetFilledPolysList(layer)
        for index in range(poly.OutlineCount()):
            key=f'{uid(zone)}:{layer}:{index}'
            graph[key]=set();plane_nodes[key]=zone.GetNetname()
            island=poly.UnitSet(index)
            for item in items:
                if item.GetNetCode()!=zone.GetNetCode() or (uid(item),layer) not in geometry:continue
                if overlap(island,geometry[(uid(item),layer)]):
                    join(uid(item),key)
                    plane_contacts[uid(item)].append(b.GetLayerName(layer))

def distance(point, start, end):
    dx, dy = end.x - start.x, end.y - start.y
    length2 = dx * dx + dy * dy
    t = max(0, min(1, ((point.x-start.x)*dx+(point.y-start.y)*dy)/length2)) if length2 else 0
    return math.hypot(point.x-start.x-t*dx, point.y-start.y-t*dy)

dangling = []
endpoint_types = defaultdict(int)
for track in tracks:
    if isinstance(track, k.PCB_VIA):
        continue
    for point in (track.GetStart(), track.GetEnd()):
        contacts = []
        for zone in b.Zones():
            if zone.GetNetCode()==track.GetNetCode() and zone.IsOnLayer(track.GetLayer()):
                if zone.GetFilledPolysList(track.GetLayer()).Contains(point):
                    contacts.append('plane')
        for other_id in graph[uid(track)]:
            other = nodes.get(other_id)
            if other is None or not other.IsOnLayer(track.GetLayer()):
                continue
            if isinstance(other, k.PAD):
                hit = other.HitTest(point, track.GetWidth() // 2, track.GetLayer())
                kind = 'pad'
            elif isinstance(other, k.PCB_VIA):
                hit = distance(point, other.GetPosition(), other.GetPosition()) <= (track.GetWidth()+other.GetWidth(track.GetLayer()))/2 + 1
                kind = 'via'
            else:
                hit = distance(point, other.GetStart(), other.GetEnd()) <= (track.GetWidth()+other.GetWidth())/2 + 1
                kind = 'trace'
            if hit:
                contacts.append(kind)
        if not contacts:
            dangling.append(dict(net=track.GetNetname(), layer=b.GetLayerName(track.GetLayer()), at_mm=xy(point), uuid=uid(track)))
        else:
            endpoint_types['+'.join(sorted(set(contacts)))] += 1

components = []
unseen = set(graph)
while unseen:
    seed = next(iter(unseen)); reached = {seed}; todo = [seed]
    while todo:
        for adjacent in graph[todo.pop()] - reached:
            reached.add(adjacent); todo.append(adjacent)
    unseen -= reached
    physical = [nodes[i] for i in reached if i in nodes]
    if not physical:
        continue
    components.append(dict(
        nets=sorted({x.GetNetname() for x in physical}),
        pads=sorted(f'{p.GetParentFootprint().GetReference()}.{p.GetNumber()}' for p in physical if isinstance(p,k.PAD)),
        traces=sum(isinstance(x,k.PCB_TRACK) and not isinstance(x,k.PCB_VIA) for x in physical),
        vias=sum(isinstance(x,k.PCB_VIA) for x in physical),
        plane_polygons=sum(i in plane_nodes for i in reached)))

active = [x for x in components if not all(n.startswith('unconnected-') for n in x['nets'])]
net_components = defaultdict(int)
for component in active:
    for net in component['nets']: net_components[net] += 1
split_nets = {n: count for n,count in net_components.items() if count != 1}
orphans = [x for x in components if (x['traces'] or x['vias']) and not x['pads']]
via_report = []
for via in (x for x in tracks if isinstance(x,k.PCB_VIA)):
    layers = sorted({b.GetLayerName(layer) for other in graph[uid(via)] for layer in layer_contacts[(uid(via),other)]})
    via_report.append(dict(net=via.GetNetname(), at_mm=xy(via.GetPosition()), drill_mm=mm(via.GetDrillValue()), trace_layers=layers, plane_layers=sorted(set(plane_contacts[uid(via)]))))
incomplete_vias = [v for v in via_report if not {'F.Cu','B.Cu'} <= set(v['trace_layers']+v['plane_layers'])]
result = 'PASS' if not (dangling or split_nets or orphans or incomplete_vias) else 'REVIEW'
report = dict(result=result, board_sha256=hashlib.sha256(before).hexdigest(),
    traces=sum(not isinstance(x,k.PCB_VIA) for x in tracks), vias=len(via_report),
    active_net_count=len(net_components), active_connected_components=len(active),
    endpoint_contacts=dict(sorted(endpoint_types.items())), dangling_endpoints=dangling,
    split_nets=split_nets, copper_without_pads=orphans, incomplete_vias=incomplete_vias,
    components=sorted(components,key=lambda x:x['nets']), via_connections=via_report,
    method='Physical copper polygon intersections at 1 micrometre curve tolerance, separate filled-polygon nodes including holes, and drilled annuli. No edges from net names alone. Via continuity assumes installed and soldered conductive rivets. Complements native DRC; not an independent CAD kernel or electrical simulation.')
args.output.write_text(json.dumps(report,indent=2)+'\n')
assert source.read_bytes() == before, 'Audit must not modify the PCB'
print(json.dumps({key: report[key] for key in ('result','traces','vias','active_net_count','active_connected_components','endpoint_contacts','dangling_endpoints','split_nets','copper_without_pads','incomplete_vias')},indent=2))
if result != 'PASS': raise SystemExit(1)
