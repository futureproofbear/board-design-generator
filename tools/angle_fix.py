"""Move unlocked vias and track joints a little so the chains around them run at 0/45/90 degrees (no jogs).

Run with KiCad's bundled Python (it has pcbnew; shapely from --pylib DIR or BDGEN_PYLIB, see tools/_boardgeo.py):

    "<KiCad>/bin/python.exe" -X utf8 tools/angle_fix.py IN.kicad_pcb OUT.kicad_pcb [--pylib DIR]
        [--cl 0.165] [--pad-cl 0.21] [--hole-cl 0.345] [--edge 0.33] [--hole-hole 0.51] [--via-track 0.26]

Five passes, every move checked against other nets' copper (--cl to tracks and vias, --pad-cl to pads), holes
(--hole-cl from a track, --hole-hole between holes of different nets, --via-track from a via's drill to another
net's track), keep-out rule areas and the board edge (--edge inside the outline's bounding box):

    1  vias      an unlocked via whose tracks run at an odd angle, or leave a jog, moves up to 0.35 mm
    2  joints    a joint of exactly two unlocked tracks moves up to 0.2 mm so both run at 0/45/90 with no corner
                 sharper than 134 degrees
    3  pad ends  a track end on a pad slides inside the pad so the track runs at 0/45/90
    4  mitres    an unmitred right-angle corner gets a 45-degree leg (0.25 down to 0.08 mm)
    5  jogs      a short (< 0.25 mm) track between two plain joints collapses into one joint

Locked tracks and vias are never moved. Set the clearances to the fabricator's rules plus about 0.01 mm (the
defaults are JLCPCB's 4- and 6-layer rules with that margin). Run DRC with unconnected items after every pass
(knowledge/routing_practice.md, "Tidy passes can open a near-T junction"). Typical use: tools/tidy_pipeline.sh.
"""
import argparse
import os
import sys
import math, itertools, collections  # noqa: E401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import pcbnew  # noqa: E402
from shapely.geometry import Point, LineString, Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402,F401
from shapely.strtree import STRtree  # noqa: E402,F401

ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
ap.add_argument("inp"); ap.add_argument("out")  # noqa: E702
ap.add_argument("--cl", type=float, default=0.165, help="track/via to other nets' tracks and vias (mm)")
ap.add_argument("--pad-cl", type=float, default=0.21, help="copper to other nets' pads (mm)")
ap.add_argument("--hole-cl", type=float, default=0.345, help="hole to another net's track (mm)")
ap.add_argument("--edge", type=float, default=0.33, help="copper inside the board outline's bounding box (mm)")
ap.add_argument("--hole-hole", type=float, default=0.51, help="hole to hole, different nets (mm)")
ap.add_argument("--via-track", type=float, default=0.26, help="via drill to another net's track; same-net hole gap (mm)")
A = ap.parse_args()
IN, OUT = A.inp, A.out
CL, HCL, PCL, EDGE, HH, VT = A.cl, A.hole_cl, A.pad_cl, A.edge, A.hole_hole, A.via_track
b = pcbnew.LoadBoard(IN); T = pcbnew.ToMM; F = pcbnew.FromMM
DEAD = []  # removals deferred: KiCad's Python loses the track list after b.Remove() mid-script
cu = [l for l in b.GetEnabledLayers().CuStack()]
def U(x): return x.m_Uuid.AsString()
def P(v): return (round(T(v.x), 4), round(T(v.y), 4))
tracks = [t for t in b.GetTracks() if t.GetClass() == 'PCB_TRACK']
vias = [t for t in b.GetTracks() if t.GetClass() == 'PCB_VIA']
pads = list(b.GetPads())
def padpoly(p, l):
    sp = p.GetEffectivePolygon(l, pcbnew.ERROR_INSIDE) if hasattr(p, 'GetEffectivePolygon') else None
    try:
        o = sp.Outline(0); return Polygon([(T(o.CPoint(i).x), T(o.CPoint(i).y)) for i in range(o.PointCount())])
    except Exception:
        s = p.GetBoundingBox(); return box(T(s.GetX()), T(s.GetY()), T(s.GetRight()), T(s.GetBottom()))
# obstacles per layer: (geom, netcode, kind)
obs = collections.defaultdict(list)
for t in tracks:
    obs[t.GetLayer()].append((LineString([P(t.GetStart()), P(t.GetEnd())]).buffer(T(t.GetWidth()) / 2), t.GetNetCode(), 'trk', U(t)))
for v in vias:
    for l in cu: obs[l].append((Point(P(v.GetPosition())).buffer(T(v.GetWidth(l)) / 2), v.GetNetCode(), 'via', U(v)))
for p in pads:
    for l in cu:
        if p.IsOnLayer(l): obs[l].append((padpoly(p, l), p.GetNetCode(), 'pad', U(p)))
holes = []   # (centre, r, net)
for v in vias: holes.append((P(v.GetPosition()), T(v.GetDrillValue()) / 2 - 0.085, v.GetNetCode(), U(v)))
for p in pads:
    if p.GetDrillSize().x > 0: holes.append((P(p.GetPosition()), T(p.GetDrillSize().x) / 2, p.GetNetCode(), U(p)))
keep = []    # rule areas: (poly, layers, no_tracks, no_vias)
for z in b.Zones():
    if z.GetIsRuleArea():
        o = z.Outline().Outline(0); poly = Polygon([(T(o.CPoint(i).x), T(o.CPoint(i).y)) for i in range(o.PointCount())])
        keep.append((poly, set(z.GetLayerSet().CuStack()), z.GetDoNotAllowTracks(), z.GetDoNotAllowVias()))
eo = b.GetBoardEdgesBoundingBox(); edge = box(T(eo.GetX()) + EDGE, T(eo.GetY()) + EDGE, T(eo.GetRight()) - EDGE, T(eo.GetBottom()) - EDGE)
def seg_ok(a, c, w, l, net, skip):
    g = LineString([a, c]).buffer(w / 2)
    if not edge.contains(g): return False
    for (o, n, k, it) in obs[l]:
        if n == net or it in skip: continue
        if g.distance(o) < (PCL if k == 'pad' else CL): return False
    for (pc, r, n, it) in holes:
        if n == net or it in skip: continue
        if LineString([a, c]).distance(Point(pc)) < r + w / 2 + HCL: return False
    for poly, ls, nt, nv in keep:
        if nt and l in ls and g.intersects(poly): return False
    return True
def via_ok(c, v, skip):
    net = v.GetNetCode(); pt = Point(c)
    for l in cu:
        g = pt.buffer(T(v.GetWidth(l)) / 2)
        for (o, n, k, it) in obs[l]:
            if n == net or it == U(v) or it in skip: continue
            if g.distance(o) < (PCL if k == 'pad' else CL): return False
    for (pc, r, n, it) in holes:
        if it == U(v): continue
        d = math.dist(c, pc)
        if n != net and d < r + 0.085 * (1 if r < 0.2 else 0) + T(v.GetDrillValue()) / 2 + HH: return False
        if n == net and d < r + T(v.GetDrillValue()) / 2 + VT: return False
    for (o, n, k, it) in itertools.chain.from_iterable(obs[l] for l in cu):
        if k == 'trk' and n != net and it not in skip and o.distance(pt) < T(v.GetDrillValue()) / 2 + VT: return False
    for poly, ls, nt, nv in keep:
        if nv and poly.contains(pt): return False
    return True
def ang_ok(a, c):
    dx, dy = c[0] - a[0], c[1] - a[1]
    if math.hypot(dx, dy) < 1e-4: return True
    an = math.degrees(math.atan2(dy, dx)) % 45
    return min(an, 45 - an) < 0.3
ends = collections.defaultdict(list)
for t in tracks:
    if t.IsLocked(): continue
    ends[(t.GetLayer(), t.GetNetCode(), P(t.GetStart()))].append((t, 'S'))
    ends[(t.GetLayer(), t.GetNetCode(), P(t.GetEnd()))].append((t, 'E'))
def other(t, w): return P(t.GetEnd()) if w == 'S' else P(t.GetStart())
def anchored(pt, net, l):
    for p in pads:
        if p.GetNetCode() == net and p.IsOnLayer(l) and p.HitTest(pcbnew.VECTOR2I(F(pt[0]), F(pt[1]))): return True
    return any(v.GetNetCode() == net and math.dist(P(v.GetPosition()), pt) < 0.05 for v in vias)
def setpt(t, w, c):
    v = pcbnew.VECTOR2I(F(c[0]), F(c[1]))
    t.SetStart(v) if w == 'S' else t.SetEnd(v)
def short_bad(a, c, net, l):
    L = math.dist(a, c)
    return 1e-4 < L < 0.25 and not (anchored(a, net, l) or anchored(c, net, l))
fixed = 0
def bad_track(t):
    a, c = P(t.GetStart()), P(t.GetEnd())
    return (not ang_ok(a, c) and math.dist(a, c) > 0.05) or short_bad(a, c, t.GetNetCode(), t.GetLayer())
cands = [d / 1000 for d in range(-350, 351, 10)]
# 1) vias
for v in vias:
    if v.IsLocked(): continue
    c0 = P(v.GetPosition()); net = v.GetNetCode()
    att = [(t, w) for l in cu for (t, w) in ends.get((l, net, c0), [])]
    if not att or not any(bad_track(t) for t, w in att): continue
    best = None
    for dx in cands:
        for dy in cands:
            c = (round(c0[0] + dx, 4), round(c0[1] + dy, 4))
            if math.hypot(dx, dy) > 0.35: continue
            if not all(ang_ok(c, other(t, w)) and not short_bad(c, other(t, w), net, t.GetLayer()) for t, w in att): continue
            sk = set(U(t) for t, w in att)
            if not via_ok(c, v, sk): continue
            if not all(seg_ok(c, other(t, w), T(t.GetWidth()), t.GetLayer(), net, sk | {U(v)}) for t, w in att): continue
            d = math.hypot(dx, dy)
            if best is None or d < best[0]: best = (d, c)
    if best:
        c = best[1]; v.SetPosition(pcbnew.VECTOR2I(F(c[0]), F(c[1])))
        for t, w in att: setpt(t, w, c)
        fixed += 1; print('via', b.GetNetInfo().GetNetItem(net).GetNetname(), c0, '->', c)
# 2) joints of exactly two unlocked tracks (not anchored)
for key, lst in list(ends.items()):
    l, net, c0 = key
    if len(lst) != 2 or anchored(c0, net, l): continue
    (t1, w1), (t2, w2) = lst
    if P(t1.GetStart() if w1 == 'S' else t1.GetEnd()) != c0: continue
    if not (bad_track(t1) or bad_track(t2)): continue
    a1, a2 = other(t1, w1), other(t2, w2); best = None
    for dx in cands:
        for dy in cands:
            c = (round(c0[0] + dx, 4), round(c0[1] + dy, 4))
            if math.hypot(dx, dy) > 0.2: continue
            if not (ang_ok(a1, c) and ang_ok(c, a2)): continue
            if short_bad(a1, c, net, l) or short_bad(c, a2, net, l): continue
            # no acute or right corner at c
            v1 = (a1[0] - c[0], a1[1] - c[1]); v2 = (a2[0] - c[0], a2[1] - c[1]); n1, n2 = math.hypot(*v1), math.hypot(*v2)
            if n1 > 1e-4 and n2 > 1e-4:
                an = math.degrees(math.acos(max(-1, min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))))
                if an < 134: continue
            sk = {U(t1), U(t2)}
            if not (seg_ok(a1, c, T(t1.GetWidth()), l, net, sk) and seg_ok(c, a2, T(t2.GetWidth()), l, net, sk)): continue
            d = math.hypot(dx, dy)
            if best is None or d < best[0]: best = (d, c)
    if best:
        setpt(t1, w1, best[1]); setpt(t2, w2, best[1]); fixed += 1
        print('joint', b.GetNetInfo().GetNetItem(net).GetNetname(), b.GetLayerName(l), c0, '->', best[1])
# 3) a track end on a pad (not a via) slides inside the pad so the track runs at 0/45/90
padof = {}
for t in tracks:
    if t.IsLocked() or not bad_track(t): continue
    net, l = t.GetNetCode(), t.GetLayer()
    for w in ('S', 'E'):
        a = P(t.GetStart()) if w == 'S' else P(t.GetEnd()); c = other(t, w)
        if any(v.GetNetCode() == net and math.dist(P(v.GetPosition()), a) < 0.05 for v in vias): continue
        pp = [p for p in pads if p.GetNetCode() == net and p.IsOnLayer(l) and p.HitTest(pcbnew.VECTOR2I(F(a[0]), F(a[1])))]
        if not pp: continue
        if len(ends.get((l, net, a), [])) != 1: continue
        poly = padpoly(pp[0], l).buffer(-T(t.GetWidth()) / 2 + 0.01)
        best = None
        for dx in [d / 1000 for d in range(-600, 601, 10)]:
            for dy in [d / 1000 for d in range(-600, 601, 10)]:
                a2 = (round(a[0] + dx, 4), round(a[1] + dy, 4))
                if not poly.contains(Point(a2)) or not ang_ok(a2, c): continue
                if short_bad(a2, c, net, l): continue
                if not seg_ok(a2, c, T(t.GetWidth()), l, net, {U(t)}): continue
                d = math.hypot(dx, dy)
                if best is None or d < best[0]: best = (d, a2)
        if best:
            setpt(t, w, best[1]); fixed += 1; print('padend', b.GetNetInfo().GetNetItem(net).GetNetname(), a, '->', best[1]); break
# 4) unmitred right-angle corners: cut a mitre (legs 0.25 down to 0.08 mm)
def corner_angle(a1, c, a2):
    v1 = (a1[0] - c[0], a1[1] - c[1]); v2 = (a2[0] - c[0], a2[1] - c[1]); n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 1e-4 or n2 < 1e-4: return 180
    return math.degrees(math.acos(max(-1, min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))))
ends = collections.defaultdict(list)
for t in b.GetTracks():
    if t.GetClass() != 'PCB_TRACK' or t.IsLocked(): continue
    ends[(t.GetLayer(), t.GetNetCode(), P(t.GetStart()))].append((t, 'S')); ends[(t.GetLayer(), t.GetNetCode(), P(t.GetEnd()))].append((t, 'E'))
for key, lst in list(ends.items()):
    l, net, c0 = key
    if len(lst) != 2: continue
    (t1, w1), (t2, w2) = lst
    a1, a2 = other(t1, w1), other(t2, w2)
    an = corner_angle(a1, c0, a2)
    if not (89 < an < 91): continue
    for leg in (0.25, 0.2, 0.15, 0.12, 0.1, 0.08):
        if leg >= math.dist(a1, c0) - 0.01 or leg >= math.dist(a2, c0) - 0.01: continue
        u1 = ((a1[0] - c0[0]) / math.dist(a1, c0), (a1[1] - c0[1]) / math.dist(a1, c0)); u2 = ((a2[0] - c0[0]) / math.dist(a2, c0), (a2[1] - c0[1]) / math.dist(a2, c0))
        p1 = (round(c0[0] + leg * u1[0], 4), round(c0[1] + leg * u1[1], 4)); p2 = (round(c0[0] + leg * u2[0], 4), round(c0[1] + leg * u2[1], 4))
        if short_bad(a1, p1, net, l) or short_bad(p2, a2, net, l): continue
        if not seg_ok(p1, p2, T(t1.GetWidth()), l, net, {U(t1), U(t2)}): continue
        setpt(t1, w1, p1); setpt(t2, w2, p2)
        n = pcbnew.PCB_TRACK(b); n.SetStart(pcbnew.VECTOR2I(F(p1[0]), F(p1[1]))); n.SetEnd(pcbnew.VECTOR2I(F(p2[0]), F(p2[1])))
        n.SetLayer(l); n.SetNetCode(net); n.SetWidth(t1.GetWidth()); b.Add(n); fixed += 1
        print('mitre', b.GetNetInfo().GetNetItem(net).GetNetname(), c0, leg); break
# 5) jogs: a short track between two plain joints collapses into one joint
for t in [x for x in b.GetTracks() if x.GetClass() == 'PCB_TRACK' and not x.IsLocked()]:
    a, c = P(t.GetStart()), P(t.GetEnd()); net, l = t.GetNetCode(), t.GetLayer()
    if not short_bad(a, c, net, l): continue
    la = [x for x in ends.get((l, net, a), []) if U(x[0]) != U(t)]; lc = [x for x in ends.get((l, net, c), []) if U(x[0]) != U(t)]
    if len(la) != 1 or len(lc) != 1: continue
    if {U(t), U(la[0][0]), U(lc[0][0])} & {U(x) for x in DEAD}: continue
    (ta, wa), (tc, wc) = la[0], lc[0]; fa, fc = other(ta, wa), other(tc, wc)
    best = None
    mid = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
    for dx in [d / 1000 for d in range(-300, 301, 5)]:
        for dy in [d / 1000 for d in range(-300, 301, 5)]:
            q = (round(mid[0] + dx, 4), round(mid[1] + dy, 4))
            if not (ang_ok(fa, q) and ang_ok(q, fc)): continue
            if short_bad(fa, q, net, l) or short_bad(q, fc, net, l): continue
            if corner_angle(fa, q, fc) < 134: continue
            sk = {U(t), U(ta), U(tc)}
            if not (seg_ok(fa, q, T(ta.GetWidth()), l, net, sk) and seg_ok(q, fc, T(tc.GetWidth()), l, net, sk)): continue
            d = math.hypot(dx, dy)
            if best is None or d < best[0]: best = (d, q)
    if best:
        setpt(ta, wa, best[1]); setpt(tc, wc, best[1]); DEAD.append(t); fixed += 1
        print('jog', b.GetNetInfo().GetNetItem(net).GetNetname(), a, c, '->', best[1])
# remove zero-length tracks
ALL = list(b.GetTracks())
dead = {U(t) for t in DEAD}
for t in ALL:
    if U(t) in dead or (t.GetClass() == 'PCB_TRACK' and not t.IsLocked() and P(t.GetStart()) == P(t.GetEnd())): b.Remove(t)
print("fixed", fixed); bg.save(b, IN, OUT)
