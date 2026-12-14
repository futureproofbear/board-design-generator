"""Routing tidiness audit: counts what a reviewer would flag, with coordinates on request.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/route_audit.py BOARD.kicad_pcb [options]

Counts, per category: zero-length and duplicate tracks, collinear splits (two tracks of one width meeting
in a straight line), acute and 90-degree corners, segments under 0.1 mm between two bends (grid stair
steps), segments off 45/90 degrees (more than 0.5 degree, longer than 0.05 mm), dangling ends (not on a
via, a pad, another track or a zone of the net), vias joining fewer than two copper layers, and signal runs
on the outer layers longer than --outer-max mm (a run is a connected piece of one net's track on one layer).
KiCad's DRC cannot express a per-layer length limit, which is why this lives here
(knowledge/routing_practice.md).

The dangling-end test here joins by overlap, like KiCad: a track end counts as joined when its round end (half the
track width around the end point) reaches a pad or another track of the net, not only its centre point. For
joints that hold only by overlapping copper (the stricter test), use tools/overlap_joints.py.

Options:
    --outer LAYERS      outer copper layers, KiCad names (default: F.Cu,B.Cu)
    --outer-max MM      longest allowed signal run on an outer layer (5)
    --power GLOBS       nets exempt from the outer-layer limit (power, ground, termination rails):
                        default "+*,GND*,VDD*,VCC*,*VTT*"
    --show CATEGORY     print the items of one category (the name as printed, for example "dangling end")
    --n N               how many items to print (40)
"""
import argparse
import collections
import fnmatch
import math

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("board")
ap.add_argument("--outer", default="F.Cu,B.Cu")
ap.add_argument("--outer-max", type=float, default=5.0)
ap.add_argument("--power", default="+*,GND*,VDD*,VCC*,*VTT*")
ap.add_argument("--show", default="")
ap.add_argument("--n", type=int, default=40)
A = ap.parse_args()

b = pcbnew.LoadBoard(A.board); M = pcbnew.ToMM; pcbnew.ZONE_FILLER(b).Fill(b.Zones())
sn = lambda o: str(o.GetNetname()).split("/")[-1]
K = lambda p: (round(M(p.x), 3), round(M(p.y), 3))
trk = [t for t in b.GetTracks() if t.GetClass() == "PCB_TRACK"]
via = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]
arcs = [t for t in b.GetTracks() if t.GetClass() == "PCB_ARC"]
print("tracks", len(trk), "arcs", len(arcs), "vias", len(via), "length m", round(sum(M(t.GetLength()) for t in trk) / 1000, 2))
print("by layer", dict(collections.Counter(str(b.GetLayerName(t.GetLayer())) for t in trk)))
issues = collections.defaultdict(list)
ends = collections.defaultdict(list)    # (net, layer, xy) -> tracks
for t in trk:
    a, c = K(t.GetStart()), K(t.GetEnd())
    if a == c: issues["zero-length"].append((sn(t), b.GetLayerName(t.GetLayer()), a)); continue
    ends[(sn(t), t.GetLayer(), a)].append(t); ends[(sn(t), t.GetLayer(), c)].append(t)
    L = M(t.GetLength())
    ang = math.degrees(math.atan2(c[1] - a[1], c[0] - a[0])) % 45
    off = min(ang, 45 - ang)
    if off > 0.5 and L > 0.05: issues["off-45 angle"].append((sn(t), b.GetLayerName(t.GetLayer()), a, c, round(off, 1), round(L, 3)))
# duplicates / overlaps
seen = collections.Counter((sn(t), t.GetLayer(), tuple(sorted([K(t.GetStart()), K(t.GetEnd())]))) for t in trk)
for k, n in seen.items():
    if n > 1: issues["duplicate"].append((k[0], b.GetLayerName(k[1]), k[2]))
# vertices: collinear splits, acute angles, right angles
for (net, L, xy), ts in ends.items():
    if len(ts) == 2:
        d = []
        for t in ts:
            a, c = K(t.GetStart()), K(t.GetEnd()); o = c if a == xy else a
            d.append((o[0] - xy[0], o[1] - xy[1]))
        ang = math.degrees(math.acos(max(-1, min(1, (d[0][0] * d[1][0] + d[0][1] * d[1][1]) / (math.hypot(*d[0]) * math.hypot(*d[1]))))))
        if ang > 179.5 and ts[0].GetWidth() == ts[1].GetWidth(): issues["collinear split"].append((net, b.GetLayerName(L), xy))
        elif ang < 89.5: issues["acute corner"].append((net, b.GetLayerName(L), xy, round(ang, 1)))
        elif ang < 134.5: issues["90 corner"].append((net, b.GetLayerName(L), xy))
# short segments between two bends
for t in trk:
    L = M(t.GetLength())
    if 0 < L < 0.1:
        a, c = K(t.GetStart()), K(t.GetEnd())
        if len(ends[(sn(t), t.GetLayer(), a)]) == 2 and len(ends[(sn(t), t.GetLayer(), c)]) == 2: issues["tiny segment <0.1"].append((sn(t), b.GetLayerName(t.GetLayer()), a, c, round(L, 3)))
# dangling ends: not on a via, not in a pad, not on another track
padsby = collections.defaultdict(list)
for f in b.GetFootprints():
    for p in f.Pads(): padsby[sn(p)].append(p)
zby = collections.defaultdict(list)
for z in b.Zones():
    if not z.GetIsRuleArea(): zby[sn(z)].append(z)
viaby = collections.defaultdict(list)
for v in via: viaby[sn(v)].append(v)
trkby = collections.defaultdict(list)
for t in trk: trkby[(sn(t), t.GetLayer())].append(t)


def touches(net, L, xy, self):
    P = pcbnew.VECTOR2I(pcbnew.FromMM(xy[0]), pcbnew.FromMM(xy[1]))
    if len(ends[(net, L, xy)]) > 1: return True
    for v in viaby[net]:
        if math.dist(K(v.GetPosition()), xy) <= M(v.GetWidth(L)) / 2 + 1e-3: return True
    r = self.GetWidth() // 2              # the round end's copper, not its centre point: KiCad joins by shape
    for p in padsby[net]:
        if p.IsOnLayer(L) and p.HitTest(P, r): return True
    for t in trkby[(net, L)]:
        if t is not self and t.HitTest(P, r): return True
    for z in zby[net]:
        if z.IsOnLayer(L) and z.HitTestFilledArea(L, P): return True
    return False


for (net, L, xy), ts in ends.items():
    if len(ts) == 1 and not touches(net, L, xy, ts[0]): issues["dangling end"].append((net, b.GetLayerName(L), xy))
# vias: how many copper layers each actually joins
trkn = collections.defaultdict(list)
for t in trk: trkn[sn(t)].append(t)
for v in via:
    net = sn(v); p = K(v.GetPosition()); r = M(v.GetDrillValue()) / 2 + 0.001; layers = set()
    for t in trkn[net]:
        for e in (K(t.GetStart()), K(t.GetEnd())):
            if math.dist(e, p) <= max(r, M(v.GetWidth(t.GetLayer())) / 2): layers.add(t.GetLayer())
    for pd in padsby[net]:
        for L in range(pcbnew.PCB_LAYER_ID_COUNT):
            if pcbnew.IsCopperLayer(L) and pd.IsOnLayer(L) and pd.HitTest(pcbnew.VECTOR2I(v.GetPosition()), int(pcbnew.FromMM(0.1))) and v.IsOnLayer(L): layers.add(L)
    zl = {L for z in zby[net] for L in z.GetLayerSet().Seq() if z.HitTestFilledArea(L, v.GetPosition())}
    if len(layers | zl) < 2: issues["via joining <2 layers"].append((net, p, [b.GetLayerName(L) for L in layers], [b.GetLayerName(L) for L in zl]))
# outer-layer runs: per signal net and outer layer, connected pieces of track longer than --outer-max mm
PG = [g for g in A.power.split(",") if g]
power = lambda n: any(fnmatch.fnmatchcase(n, g) for g in PG)
outer = {b.GetLayerID(n) for n in A.outer.split(",") if n}
groups = collections.defaultdict(list)
for t in trk:
    if t.GetLayer() in outer and not power(sn(t)): groups[(sn(t), t.GetLayer())].append(t)
RUN = f"outer-layer run >{A.outer_max:g} mm"
for (net, L), ts in groups.items():
    par = {}

    def fnd(x):
        while par.setdefault(x, x) != x: par[x] = par[par[x]]; x = par[x]
        return x
    for i, t in enumerate(ts):
        a, c = K(t.GetStart()), K(t.GetEnd()); par[fnd(("t", i))] = fnd(a); par[fnd(c)] = fnd(a)
        for j, o in enumerate(ts[:i]):
            for e in (t.GetStart(), t.GetEnd()):
                if pcbnew.SEG(o.GetStart(), o.GetEnd()).Distance(e) <= (o.GetWidth() + t.GetWidth()) / 2: par[fnd(("t", i))] = fnd(("t", j))
            for e in (o.GetStart(), o.GetEnd()):
                if pcbnew.SEG(t.GetStart(), t.GetEnd()).Distance(e) <= (o.GetWidth() + t.GetWidth()) / 2: par[fnd(("t", i))] = fnd(("t", j))
    runs = collections.Counter()
    for i, t in enumerate(ts): runs[fnd(("t", i))] += M(t.GetLength())
    for r, ln in runs.items():
        if ln > A.outer_max:
            xy = next(K(t.GetStart()) for i, t in enumerate(ts) if fnd(("t", i)) == r)
            issues[RUN].append((net, b.GetLayerName(L), round(ln, 1), xy))
issues[RUN].sort(key=lambda x: -x[2])
for k, v in sorted(issues.items()): print(f"{k:24s} {len(v)}")
if A.show:
    for x in issues.get(A.show, [])[:A.n]: print("   ", x)
