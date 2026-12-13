"""Re-draw what the tidy leaves (KiCad's Python with shapely on sys.path):

    python.exe redraw45.py IN.kicad_pcb OUT.kicad_pcb [--slack 1.5] [--reach 3] [--pad-cl 0.21] [--cu-cl 0.16]
                           [--hole-cl 0.35] [--edge 0.3] [--layers F.Cu,In2.Cu,B.Cu] [--pylib DIR]
    (one round per run: repeat until it re-draws 0; KiCad's Python loses the track list after edits in one run)

Works on unlocked track only, chain by chain (one net, layer and width between anchors: pads, vias, junctions of
three or more tracks, ends on locked copper). A chain is wrong where it has a segment not at a multiple of 45 degrees,
a piece shorter than 0.25 mm between two bends, or a turn sharper than 45 degrees (a 90-degree corner without a mitre,
or an acute one). Around each such place a window of the chain is re-drawn as one to three straight runs at 0/45/90
degrees, every run at least 0.3 mm (0.25 mm next to a pad or via), every turn 45 degrees, including the turns where
the window meets the rest of the chain. A window is accepted only if the new copper keeps the fab clearances from
other nets' copper on its layer (--pad-cl to pads, --cu-cl to tracks, vias and pours, --hole-cl from holes to the
track; set them to the fab's rules plus 0.01) and the board edge (--edge), and is at most --slack mm longer than what it replaces. Pads, vias and junctions
never move. Prints what it changed and what it could not.
"""
import argparse
import collections
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import pcbnew  # noqa: E402
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

ap = argparse.ArgumentParser()
ap.add_argument("inp"); ap.add_argument("out")
ap.add_argument("--slack", type=float, default=1.5)
ap.add_argument("--reach", type=int, default=3)   # window: up to this many vertices beyond the wrong place
ap.add_argument("--pad-cl", type=float, default=0.21)
ap.add_argument("--cu-cl", type=float, default=0.16)
ap.add_argument("--hole-cl", type=float, default=0.35)
ap.add_argument("--edge", type=float, default=0.30)
ap.add_argument("--min-leg", type=float, default=0.30)
ap.add_argument("--layers", default="")
A = ap.parse_args()

T, F = pcbnew.ToMM, pcbnew.FromMM
b = pcbnew.LoadBoard(A.inp)
CL_PAD, CL_CU, CL_HOLE, CL_EDGE = A.pad_cl, A.cu_cl, A.hole_cl, A.edge
MINLEG, MINLEG_END = A.min_leg, max(0.25, A.min_leg - 0.05)
D8 = [(math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)) for k in range(8)]
SIGL = bg.signal_layers(b, A.layers)


def kk(p):
    return (round(T(p.x), 4), round(T(p.y), 4))


def poly_of(item, layer):
    ps = pcbnew.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(ps, layer, 0, F(0.005), pcbnew.ERROR_INSIDE)
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        pts = [(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]
        if len(pts) >= 3:
            out.append(Polygon(pts).buffer(0))
    return unary_union(out) if out else None


# ---- static obstacles: pads, vias, zones, holes, edge (tracks are handled live per net)
static = {l: [] for l in SIGL}             # (netcode, geometry already grown by its clearance)
for f in b.GetFootprints():
    for p in f.Pads():
        for l in SIGL:
            if p.IsOnLayer(l):
                g = poly_of(p, l)
                if g is not None:
                    static[l].append((p.GetNetCode(), g.buffer(CL_PAD)))
        if p.GetDrillSize().x > 0:
            h = Point(T(p.GetPosition().x), T(p.GetPosition().y)).buffer(T(p.GetDrillSize().x) / 2 + CL_HOLE)
            for l in SIGL:
                static[l].append((p.GetNetCode(), h))
for v in b.GetTracks():
    if v.Type() == pcbnew.PCB_VIA_T:
        c = Point(T(v.GetPosition().x), T(v.GetPosition().y))
        g = unary_union([c.buffer(T(v.GetWidth(pcbnew.F_Cu)) / 2 + CL_CU), c.buffer(T(v.GetDrillValue()) / 2 + CL_HOLE)])
        for l in SIGL:
            static[l].append((v.GetNetCode(), g))
for z in b.Zones():
    for l in SIGL:
        if z.IsOnLayer(l):
            fl = z.GetFilledPolysList(l)
            for i in range(fl.OutlineCount()):
                o = fl.Outline(i)
                pg = Polygon([(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]).buffer(0)
                static[l].append((z.GetNetCode(), pg.buffer(CL_CU)))
eb = b.GetBoardEdgesBoundingBox()
edge_ok = Polygon([(T(eb.GetLeft()), T(eb.GetTop())), (T(eb.GetRight()), T(eb.GetTop())),
                   (T(eb.GetRight()), T(eb.GetBottom())), (T(eb.GetLeft()), T(eb.GetBottom()))]).buffer(-CL_EDGE)
stree = {l: STRtree([g for _, g in static[l]]) for l in SIGL}

anchor_pts = collections.defaultdict(list)  # (net, layer) -> pads of that net on that layer
for f in b.GetFootprints():
    for p in f.Pads():
        for l in SIGL:
            if p.IsOnLayer(l):
                anchor_pts[(p.GetNetCode(), l)].append(p)
via_pts = collections.defaultdict(list)
for v in b.GetTracks():
    if v.Type() == pcbnew.PCB_VIA_T:
        via_pts[v.GetNetCode()].append(v)


def on_anchor(net, layer, pt):
    v2 = pcbnew.VECTOR2I(F(pt[0]), F(pt[1]))
    if any(v.HitTest(v2) for v in via_pts[net]):
        return True
    return any(p.HitTest(v2) for p in anchor_pts[(net, layer)])


def tracks_layer(l):
    return [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and t.GetLayer() == l]


def clear(net, layer, w, pts, skip):
    """new polyline pts (width w) against static obstacles of other nets and other nets' tracks on the layer"""
    g = LineString(pts).buffer(w / 2, cap_style="round")
    if not edge_ok.contains(g):
        return False
    for i in stree[layer].query(g):
        n, og = static[layer][i]
        if n != net and og.intersects(g):
            return False
    for og in track_geo[layer]:
        if og[0] != net and og[1].intersects(g):
            return False
    return True


def angle_ok(dx, dy):
    a = math.degrees(math.atan2(dy, dx)) % 45
    return min(a, 45 - a) < 0.5


def unit(a, c):
    d = math.dist(a, c)
    return ((c[0] - a[0]) / d, (c[1] - a[1]) / d) if d > 1e-9 else None


def turn(u, v):
    """deflection angle in degrees between consecutive directions u then v"""
    return math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))))


def candidates(p, q):
    """1-3 run 45/90 polylines p -> q, every turn 45 degrees; yields interior point lists [.., q]"""
    dx, dy = q[0] - p[0], q[1] - p[1]
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return
    if angle_ok(dx, dy):
        yield [q]
    # two runs: an axis or diagonal run, then the other kind (one 45-degree turn)
    for u in D8:
        for v in D8:
            if abs(turn(u, v) - 45) > 0.5:
                continue
            det = u[0] * v[1] - u[1] * v[0]
            if abs(det) < 1e-9:
                continue
            l1 = (dx * v[1] - dy * v[0]) / det
            l2 = (u[0] * dy - u[1] * dx) / det
            if l1 > 0 and l2 > 0:
                yield [(p[0] + l1 * u[0], p[1] + l1 * u[1]), q]
    # three runs u, v, w with 45-degree turns, middle run of chosen length
    for u in D8:
        for v in D8:
            if abs(turn(u, v) - 45) > 0.5:
                continue
            for w in D8:
                if abs(turn(v, w) - 45) > 0.5:
                    continue
                det = u[0] * w[1] - u[1] * w[0]
                if abs(det) < 1e-9:
                    continue
                for s in (0.3, 0.45, 0.6, 0.8, 1.0, 1.4, 2.0):
                    rx, ry = dx - s * v[0], dy - s * v[1]
                    l1 = (rx * w[1] - ry * w[0]) / det
                    l3 = (u[0] * ry - u[1] * rx) / det
                    if l1 > 0 and l3 > 0:
                        a = (p[0] + l1 * u[0], p[1] + l1 * u[1])
                        yield [a, (a[0] + s * v[0], a[1] + s * v[1]), q]


def chains():
    """unlocked chains: lists of (net, layer, width, [points], [tracks])"""
    tr = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
    deg = collections.Counter()
    locked_at = set()
    for t in tr:
        for p in (kk(t.GetStart()), kk(t.GetEnd())):
            deg[(t.GetNetCode(), t.GetLayer(), p)] += 1
            if t.IsLocked():
                locked_at.add((t.GetNetCode(), t.GetLayer(), p))
    adj = collections.defaultdict(list)
    for t in tr:
        if t.IsLocked():
            continue
        s, e = kk(t.GetStart()), kk(t.GetEnd())
        adj[(t.GetNetCode(), t.GetLayer(), s)].append((t, e))
        adj[(t.GetNetCode(), t.GetLayer(), e)].append((t, s))

    def is_anchor(net, l, p, w):
        key = (net, l, p)
        if deg[key] != 2 or key in locked_at:
            return True
        ws = {round(T(t.GetWidth()), 3) for t, _ in adj[key]}
        return len(ws) > 1 or on_anchor(net, l, p)

    seen = set()
    out = []
    for t in tr:
        if t.IsLocked() or id(t) in seen:
            continue
        net, l, w = t.GetNetCode(), t.GetLayer(), T(t.GetWidth())
        # walk to one end
        seq_t, seq_p = [t], [kk(t.GetStart()), kk(t.GetEnd())]
        seen.add(id(t))
        for forward in (True, False):
            while True:
                end = seq_p[-1] if forward else seq_p[0]
                if is_anchor(net, l, end, w):
                    break
                nxt = [(x, o) for x, o in adj[(net, l, end)] if id(x) not in seen and round(T(x.GetWidth()), 3) == round(w, 3)]
                if len(nxt) != 1:
                    break
                x, o = nxt[0]
                seen.add(id(x))
                if forward:
                    seq_t.append(x); seq_p.append(o)
                else:
                    seq_t.insert(0, x); seq_p.insert(0, o)
        out.append((net, l, w, seq_p, seq_t))
    return out


def bad_at(pts, net, l):
    """indices i of points whose neighbourhood is wrong: odd segment pts[i]-pts[i+1], short inner piece, sharp turn"""
    bad = set()
    n = len(pts) - 1
    for i in range(n):
        a, c = pts[i], pts[i + 1]
        if math.dist(a, c) > 0.05 and not angle_ok(c[0] - a[0], c[1] - a[1]):
            bad.update((i, i + 1))
        if 0 < i and i + 1 < n and math.dist(a, c) < 0.25:
            bad.update((i, i + 1))
    for i in range(1, n):
        u, v = unit(pts[i - 1], pts[i]), unit(pts[i], pts[i + 1])
        if u and v and turn(u, v) > 46:
            bad.add(i)
    return bad


def legs_ok(path, first_anchor, last_anchor):
    for i, (a, c) in enumerate(zip(path, path[1:])):
        L = math.dist(a, c)
        lim = MINLEG_END if (i == 0 and first_anchor) or (i == len(path) - 2 and last_anchor) else MINLEG
        if L < lim - 1e-6:
            return False
    return True


# one round per run: KiCad's Python loses the board's track list once tracks are added and removed, so the caller
# runs this again on its own output until it re-draws nothing.
track_geo = {l: [(t.GetNetCode(), LineString([kk(t.GetStart()), kk(t.GetEnd())]).buffer(T(t.GetWidth()) / 2 + CL_CU))
                 for t in tracks_layer(l)] for l in SIGL}
CH = chains()
changed = 0
for net, l, w, pts, seq in CH:
    if l not in SIGL:
        continue
    bad = bad_at(pts, net, l)
    if not bad:
        continue
    n = len(pts) - 1
    best = None
    lo, hi = min(bad), max(bad)
    for i in range(max(0, lo - A.reach), lo + 1):
        for j in range(min(n, hi + A.reach), hi - 1, -1):
            if j - i < 1 or j - i > 3 * A.reach + 8:
                continue
            p, q = pts[i], pts[j]
            old = sum(math.dist(a, c) for a, c in zip(pts[i:j + 1], pts[i + 1:j + 2]))
            u_in = unit(pts[i - 1], pts[i]) if i > 0 else None
            u_out = unit(pts[j], pts[j + 1]) if j < n else None
            for cand in candidates(p, q):
                path = [p] + cand
                new = sum(math.dist(a, c) for a, c in zip(path, path[1:]))
                if new > old + A.slack:
                    continue
                if not legs_ok(path, i == 0, j == n):
                    continue
                if u_in and turn(u_in, unit(path[0], path[1])) > 46:
                    continue
                if u_out and turn(unit(path[-2], path[-1]), u_out) > 46:
                    continue
                newpts = pts[:i] + path + pts[j + 1:]
                if bad_at(newpts, net, l) & set(range(i, i + len(path))):
                    continue
                if not clear(net, l, w, path, seq):
                    continue
                score = (len(bad_at(newpts, net, l)), new - old)
                if best is None or score < best[0]:
                    best = (score, i, j, path)
            if best and best[0][0] == 0:
                break
        if best and best[0][0] == 0:
            break
    if best is None:
        continue
    _, i, j, path = best
    for t in seq[i:j]:
        b.Remove(t)
    ni = b.GetNetInfo().GetNetItem(net)
    for a, c in zip(path, path[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pcbnew.VECTOR2I(F(a[0]), F(a[1]))); t.SetEnd(pcbnew.VECTOR2I(F(c[0]), F(c[1])))
        t.SetWidth(F(w)); t.SetLayer(l); t.SetNet(ni)
        b.Add(t)
    changed += 1
    track_geo[l].append((net, LineString(path).buffer(w / 2 + CL_CU)))   # same net: only marks the new copper
print("re-drew %d windows" % changed)
bg.save(b, A.inp, A.out)
b = pcbnew.LoadBoard(A.out)
left = [(b.GetNetInfo().GetNetItem(net).GetNetname(), b.GetLayerName(l), pts[min(bad_at(pts, net, l))])
        for net, l, w, pts, seq in chains() if l in SIGL and bad_at(pts, net, l)]
print("chains still wrong", len(left))
for x in left:
    print("  ", x)
