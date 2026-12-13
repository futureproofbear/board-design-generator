"""Give SMD pads on plane nets their via to the plane (KiCad's Python; shapely via --pylib, see _boardgeo.py):

    stitch_pads.py IN.kicad_pcb OUT.kicad_pcb REF.PAD,REF.PAD,... [--w 0.3] [--pad-cl 0.21] [--cu-cl 0.16]
                   [--hole-cl 0.35] [--hole-hole 0.55] [--layers F.Cu,In2.Cu,B.Cu] [--pylib DIR]

For each pad: a 0.6/0.3 mm via at the nearest clear spot 0.55-1.6 mm from the pad centre, along the pad's long axis
first (away from the part body), joined by a straight track of --w mm at 0/45/90 degrees. A spot must keep --pad-cl
from other nets' pads, --cu-cl from their tracks, vias and pours on the signal layers, --hole-cl from holes to
copper, --hole-hole hole to hole (the fab's rules plus a margin), and stay clear of mounting-hole keep-outs. The router counts a plane under a pad as connected, so it never
places these vias itself.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import pcbnew  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

T, F = pcbnew.ToMM, pcbnew.FromMM
a = sys.argv
b = pcbnew.LoadBoard(a[1])
opt = lambda n, d: float(a[a.index(n) + 1]) if n in a else d
W = opt("--w", 0.3)
PAD_CL, CU_CL, HOLE_CL, HOLE_HOLE = opt("--pad-cl", 0.21), opt("--cu-cl", 0.16), opt("--hole-cl", 0.35), opt("--hole-hole", 0.55)
want = [x.split(".") for x in a[3].split(",")]
SIG = bg.signal_layers(b, a[a.index("--layers") + 1] if "--layers" in a else "")


def poly(item, layer):
    ps = pcbnew.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(ps, layer, 0, F(0.005), pcbnew.ERROR_INSIDE)
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        pts = [(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]
        if len(pts) >= 3:
            out.append(Polygon(pts).buffer(0))
    return unary_union(out) if out else None


obs = {l: [] for l in SIG}
holes = []
for f in b.GetFootprints():
    for p in f.Pads():
        for l in SIG:
            if p.IsOnLayer(l):
                g = poly(p, l)
                if g is not None:
                    obs[l].append((p.GetNetname(), g.buffer(PAD_CL)))
        if p.GetDrillSize().x > 0:
            holes.append((p.GetNetname(), Point(T(p.GetPosition().x), T(p.GetPosition().y)), T(p.GetDrillSize().x) / 2))
for t in b.GetTracks():
    for l in SIG:
        if t.IsOnLayer(l):
            g = poly(t, l)
            if g is not None:
                obs[l].append((t.GetNetname(), g.buffer(CU_CL)))
    if t.Type() == pcbnew.PCB_VIA_T:
        holes.append((t.GetNetname(), Point(T(t.GetPosition().x), T(t.GetPosition().y)), T(t.Cast().GetDrillValue()) / 2))
keep = []
for z in b.Zones():
    if z.GetIsRuleArea() and z.GetDoNotAllowVias():
        o = z.Outline().Outline(0)
        keep.append(Polygon([(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]))
for z in b.Zones():
    if not z.GetIsRuleArea():
        for l in SIG:
            if z.IsOnLayer(l):
                fl = z.GetFilledPolysList(l)
                for i in range(fl.OutlineCount()):
                    o = fl.Outline(i)
                    obs[l].append((z.GetNetname(), Polygon([(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]).buffer(CU_CL)))

fps = {f.GetReference(): f for f in b.GetFootprints()}
added = []
for ref, num in want:
    p = [q for q in fps[ref].Pads() if q.GetNumber() == num][0]
    net = p.GetNetname(); c = (T(p.GetPosition().x), T(p.GetPosition().y))
    body = (T(fps[ref].GetPosition().x), T(fps[ref].GetPosition().y))
    away = math.atan2(c[1] - body[1], c[0] - body[0]) if math.dist(c, body) > 0.05 else 0.0
    best = None
    for k in range(8):
        ang = math.radians(round(math.degrees(away) / 45) * 45 + 45 * ((k + 1) // 2) * (1 if k % 2 else -1))
        for d in (0.55, 0.7, 0.85, 1.0, 1.2, 1.4, 1.6):
            v = (c[0] + d * math.cos(ang), c[1] + d * math.sin(ang))
            vc = Point(v).buffer(0.3); hc = Point(v).buffer(0.15)
            tr = LineString([c, v]).buffer(W / 2)
            if any(k_.intersects(vc) for k_ in keep):
                continue
            ok = all(not og.intersects(vc) for l in SIG for n_, og in obs[l] if n_ != net)
            ok = ok and all(not og.intersects(tr) for n_, og in obs[p.GetLayer() if p.GetLayer() in SIG else pcbnew.F_Cu] if n_ != net)
            ok = ok and all(hc.distance(hp.buffer(r)) >= (HOLE_HOLE if n_ != net else 0.3) for n_, hp, r in holes)
            if ok:
                best = v; break
        if best:
            break
    if not best:
        print("no spot for", ref, num); continue
    via = pcbnew.PCB_VIA(b); via.SetPosition(pcbnew.VECTOR2I(F(best[0]), F(best[1]))); via.SetWidth(F(0.6)); via.SetDrill(F(0.3))
    via.SetViaType(pcbnew.VIATYPE_THROUGH); via.SetNet(p.GetNet()); b.Add(via)
    t = pcbnew.PCB_TRACK(b); t.SetStart(p.GetPosition()); t.SetEnd(pcbnew.VECTOR2I(F(best[0]), F(best[1])))
    t.SetWidth(F(W)); t.SetLayer(p.GetLayer()); t.SetNet(p.GetNet()); b.Add(t)
    vc = Point(best).buffer(0.3)
    for l in SIG:
        obs[l].append((net, vc.buffer(CU_CL)))
    holes.append((net, Point(best), 0.15))
    added.append("%s.%s -> (%.2f, %.2f)" % (ref, num, best[0], best[1]))
bg.save(b, a[1], a[2])
print("stitched", len(added)); [print("  ", x) for x in added]
