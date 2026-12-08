"""Read-only copper audit using KiCad's loaded board, not design.json.

Run with KiCad's Python environment. Direct track/pad contacts come from the
native connectivity engine. Each saved filled-plane polygon is a separate node;
sampled copper overlap joins plated pads/vias to those polygons. Native DRC is
still required for shorts, clearances, and any geometry this sampling misses.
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
parser.add_argument('--board', type=Path, default=ROOT/'vga3.kicad_pcb')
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

for item in items:
    for other in list(c.GetConnectedTracks(item)) + list(c.GetConnectedPads(item)):
        if uid(other) in graph and uid(other) != uid(item):
            join(uid(item), uid(other))

# Do not collapse disconnected polygons merely because they share a net name.
for zone in b.Zones():
    for layer in zone.GetLayerSet().Seq():
        poly = zone.GetFilledPolysList(layer)
        for index in range(poly.OutlineCount()):
            key = f'{uid(zone)}:{layer}:{index}'
            graph[key] = set()
            plane_nodes[key] = zone.GetNetname()
        for item in items:
            if item.GetNetCode() != zone.GetNetCode() or not item.IsOnLayer(layer):
                continue
            if not isinstance(item, (k.PCB_VIA, k.PAD)):
                continue  # This board routes traces on the outer layers only.
            pos = item.GetPosition()
            if isinstance(item, k.PCB_VIA):
                rx = ry = item.GetWidth(layer) / 2
                drill = item.GetDrillValue() / 2
            else:
                rx, ry = item.GetSize().x / 2, item.GetSize().y / 2
                drill = max(item.GetDrillSize().x, item.GetDrillSize().y) / 2
            points = []
            for fraction in (.6, .8, .95):
                for step in range(64):
                    theta = step * math.tau / 64
                    dx, dy = rx * fraction * math.cos(theta), ry * fraction * math.sin(theta)
                    if math.hypot(dx, dy) <= drill:
                        continue
                    point = k.VECTOR2I(round(pos.x + dx), round(pos.y + dy))
                    if isinstance(item, k.PAD) and not item.HitTest(point, 0, layer):
                        continue
                    points.append(point)
            for index in range(poly.OutlineCount()):
                if any(poly.Contains(p, index) for p in points):
                    key = f'{uid(zone)}:{layer}:{index}'
                    join(uid(item), key)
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
    layers = sorted({b.GetLayerName(x.GetLayer()) for x in c.GetConnectedTracks(via) if not isinstance(x,k.PCB_VIA)})
    via_report.append(dict(net=via.GetNetname(), at_mm=xy(via.GetPosition()), drill_mm=mm(via.GetDrillValue()), trace_layers=layers, plane_layers=sorted(set(plane_contacts[uid(via)]))))
incomplete_vias = [v for v in via_report if not (set(v['trace_layers']) == {'F.Cu','B.Cu'} or (v['plane_layers'] and v['trace_layers']))]
result = 'PASS' if not (dangling or split_nets or orphans or incomplete_vias) else 'REVIEW'
report = dict(result=result, board_sha256=hashlib.sha256(before).hexdigest(),
    traces=sum(not isinstance(x,k.PCB_VIA) for x in tracks), vias=len(via_report),
    active_net_count=len(net_components), active_connected_components=len(active),
    endpoint_contacts=dict(sorted(endpoint_types.items())), dangling_endpoints=dangling,
    split_nets=split_nets, copper_without_pads=orphans, incomplete_vias=incomplete_vias,
    components=sorted(components,key=lambda x:x['nets']), via_connections=via_report,
    method='Native physical track/pad adjacency, separate filled-polygon nodes with sampled annular copper overlap; no edges created from net names alone. Complements native DRC; not an independent CAD kernel or electrical simulation.')
args.output.write_text(json.dumps(report,indent=2)+'\n')
assert source.read_bytes() == before, 'Audit must not modify the PCB'
print(json.dumps({key: report[key] for key in ('result','traces','vias','active_net_count','active_connected_components','endpoint_contacts','dangling_endpoints','split_nets','copper_without_pads','incomplete_vias')},indent=2))
if result != 'PASS': raise SystemExit(1)
