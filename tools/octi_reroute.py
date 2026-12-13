"""Re-route bad chains as octilinear paths (0/45/90, 45-degree turns only, legs >= --min-leg) between their anchors.

Run with KiCad's bundled Python (it has pcbnew; shapely and numpy from --pylib DIR or BDGEN_PYLIB, tools/_boardgeo.py):

    "<KiCad>/bin/python.exe" -X utf8 tools/octi_reroute.py IN.kicad_pcb OUT.kicad_pcb [--pylib DIR]
        [--cl 0.165] [--pad-cl 0.21] [--via-hole-cl 0.26] [--pad-hole-cl 0.345] [--edge 0.33]
        [--min-leg 0.25] [--grid 0.025] [--slack 2.0]

A chain is the track of one net, layer and width between anchors (pads, vias, T-junctions, width changes, locked
track). A chain with an odd-angle segment, an interior leg shorter than --min-leg or a corner sharper than 134 degrees
is re-routed by A* on a --grid mm lattice in a window round its two anchors, with 45-degree turns only, legs of at
least --min-leg and at most --slack mm longer than the old chain. When the whole chain does not fit, short windows
round each bad spot are re-routed instead and kept if the chain's count of bad features drops. Chains holding a
locked track are skipped. Obstacles: other nets' tracks (--cl), vias (--cl, or --via-hole-cl from the drill), pads
(--pad-cl) and plated holes (--pad-hole-cl), keep-out rule areas, the board edge (--edge). The net's own copper is
not an obstacle, so check DRC (with unconnected items) after the pass. Typical use: tools/tidy_pipeline.sh.
"""
import argparse
import os
import sys
import math, heapq, collections  # noqa: E401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import numpy as np  # noqa: E402
import pcbnew  # noqa: E402
from shapely.geometry import Point, LineString, Polygon, box  # noqa: E402
from shapely import prepared  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
ap.add_argument("inp"); ap.add_argument("out")  # noqa: E702
ap.add_argument("--cl", type=float, default=0.165, help="track to other nets' tracks and vias (mm)")
ap.add_argument("--pad-cl", type=float, default=0.21, help="track to other nets' pads (mm)")
ap.add_argument("--via-hole-cl", type=float, default=0.26, help="track to another net's via drill (mm)")
ap.add_argument("--pad-hole-cl", type=float, default=0.345, help="track to another net's plated pad hole (mm)")
ap.add_argument("--edge", type=float, default=0.33, help="copper inside the board outline's bounding box (mm)")
ap.add_argument("--min-leg", type=float, default=0.25, help="shortest interior leg (mm)")
ap.add_argument("--grid", type=float, default=0.025, help="search lattice (mm)")
ap.add_argument("--slack", type=float, default=2.0, help="longest allowed growth of a chain (mm)")
A = ap.parse_args()
IN, OUT = A.inp, A.out
G, CL, HCL_V, HCL_P, MINLEG, PCL, EDGE, SLACK = A.grid, A.cl, A.via_hole_cl, A.pad_hole_cl, A.min_leg, A.pad_cl, A.edge, A.slack
b = pcbnew.LoadBoard(IN); T = pcbnew.ToMM; F = pcbnew.FromMM
U = lambda x: x.m_Uuid.AsString()
P = lambda v: (round(T(v.x), 4), round(T(v.y), 4))
cu = list(b.GetEnabledLayers().CuStack())
tracks = [t for t in b.GetTracks() if t.GetClass() == 'PCB_TRACK']
vias = [t for t in b.GetTracks() if t.GetClass() == 'PCB_VIA']
pads = list(b.GetPads())
def padpoly(p, l):
    try:
        o = p.GetEffectivePolygon(l, pcbnew.ERROR_INSIDE).Outline(0)
        return Polygon([(T(o.CPoint(i).x), T(o.CPoint(i).y)) for i in range(o.PointCount())])
    except Exception:
        s = p.GetBoundingBox(); return box(T(s.GetX()), T(s.GetY()), T(s.GetRight()), T(s.GetBottom()))
keep = []
for z in b.Zones():
    if z.GetIsRuleArea():
        o = z.Outline().Outline(0); keep.append((Polygon([(T(o.CPoint(i).x), T(o.CPoint(i).y)) for i in range(o.PointCount())]), set(z.GetLayerSet().CuStack()), z.GetDoNotAllowTracks()))
eo = b.GetBoardEdgesBoundingBox(); edge = box(T(eo.GetX()) + EDGE, T(eo.GetY()) + EDGE, T(eo.GetRight()) - EDGE, T(eo.GetBottom()) - EDGE)
def ang_ok(a, c):
    dx, dy = c[0] - a[0], c[1] - a[1]
    if math.hypot(dx, dy) < 1e-4: return True
    an = math.degrees(math.atan2(dy, dx)) % 45; return min(an, 45 - an) < 0.3
ends = collections.defaultdict(list)
for t in tracks:
    ends[(t.GetLayer(), t.GetNetCode(), P(t.GetStart()))].append(t); ends[(t.GetLayer(), t.GetNetCode(), P(t.GetEnd()))].append(t)
def is_anchor(pt, net, l):
    if len(ends[(l, net, pt)]) != 2: return True
    if any(x.IsLocked() for x in ends[(l, net, pt)]): return True
    if any(v.GetNetCode() == net and math.dist(P(v.GetPosition()), pt) < 0.05 for v in vias): return True
    if any(p.GetNetCode() == net and p.IsOnLayer(l) and p.HitTest(pcbnew.VECTOR2I(F(pt[0]), F(pt[1]))) for p in pads): return True
    w = {x.GetWidth() for x in ends[(l, net, pt)]}; return len(w) > 1
def chain_of(t):
    l, net = t.GetLayer(), t.GetNetCode(); seq = [t]; seen = {U(t)}
    def walk(pt):
        out = []
        while not is_anchor(pt, net, l):
            nx = [x for x in ends[(l, net, pt)] if U(x) not in seen]
            if not nx: break
            x = nx[0]; seen.add(U(x)); out.append(x)
            pt = P(x.GetEnd()) if P(x.GetStart()) == pt else P(x.GetStart())
        return out, pt
    a_list, A = walk(P(t.GetStart())); b_list, B = walk(P(t.GetEnd()))
    return a_list[::-1] + seq + b_list, A, B
def bad(t):
    a, c = P(t.GetStart()), P(t.GetEnd()); L = math.dist(a, c)
    if L > 0.05 and not ang_ok(a, c): return True
    return False
def chain_bad(ch, A, B):
    pts = [A]; cur = A
    for x in ch:
        cur = P(x.GetEnd()) if P(x.GetStart()) == cur else P(x.GetStart()); pts.append(cur)
    for i in range(len(pts) - 1):
        if math.dist(pts[i], pts[i + 1]) > 0.05 and not ang_ok(pts[i], pts[i + 1]): return True
        if 1e-4 < math.dist(pts[i], pts[i + 1]) < MINLEG and 0 < i < len(pts) - 2: return True
    for i in range(1, len(pts) - 1):
        v1 = (pts[i - 1][0] - pts[i][0], pts[i - 1][1] - pts[i][1]); v2 = (pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 < 1e-4 or n2 < 1e-4: continue
        an = math.degrees(math.acos(max(-1, min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))))
        if an < 134: return True
    return False
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
def route(ch, A, B):
    t0 = ch[0]; l, net, w = t0.GetLayer(), t0.GetNetCode(), T(t0.GetWidth())
    oldlen = sum(T(x.GetLength()) for x in ch)
    x0, y0 = min(A[0], B[0]) - 1.5, min(A[1], B[1]) - 1.5
    x0 = A[0] - math.ceil((A[0] - x0) / G) * G; y0 = A[1] - math.ceil((A[1] - y0) / G) * G
    x1, y1 = max(A[0], B[0]) + 1.5, max(A[1], B[1]) + 1.5
    nx, ny = int((x1 - x0) / G) + 1, int((y1 - y0) / G) + 1
    win = box(x0, y0, x1, y1)
    obst = []
    skip = {U(x) for x in ch}
    for t in tracks:
        if U(t) in skip or t.GetLayer() != l: continue
        g = LineString([P(t.GetStart()), P(t.GetEnd())])
        if not g.intersects(win.buffer(1)): continue
        if t.GetNetCode() == net: continue
        obst.append(g.buffer(T(t.GetWidth()) / 2 + CL + w / 2))
    for v in vias:
        c = Point(P(v.GetPosition()))
        if not c.intersects(win.buffer(1)): continue
        if v.GetNetCode() != net: obst.append(c.buffer(max(T(v.GetWidth(l)) / 2 + CL, T(v.GetDrillValue()) / 2 + HCL_V) + w / 2))
    for p in pads:
        if not Point(P(p.GetPosition())).intersects(win.buffer(3)): continue
        if p.GetNetCode() != net and p.IsOnLayer(l): obst.append(padpoly(p, l).buffer(PCL + w / 2))
        if p.GetDrillSize().x > 0 and p.GetNetCode() != net: obst.append(Point(P(p.GetPosition())).buffer(T(p.GetDrillSize().x) / 2 + HCL_P + w / 2))
    for poly, ls, nt in keep:
        if nt and l in ls: obst.append(poly.buffer(w / 2))
    from shapely.ops import unary_union
    O = prepared.prep(unary_union(obst)) if obst else None
    E = prepared.prep(edge.buffer(-w / 2))
    free = np.zeros((nx, ny), bool)
    for i in range(nx):
        for j in range(ny):
            pt = Point(x0 + i * G, y0 + j * G)
            free[i, j] = E.contains(pt) and not (O and O.contains(pt))
    def cell(p): return (int(round((p[0] - x0) / G)), int(round((p[1] - y0) / G)))
    def xy(c): return (round(x0 + c[0] * G, 4), round(y0 + c[1] * G, 4))
    sA, sB = cell(A), cell(B)
    # A and B may be off-grid: require xy(sA) == A within 1e-3, else allow off-grid first/last legs via direct snap check
    OBU = unary_union(obst) if obst else None
    for c in (sA, sB):
        free[c] = True
    nleg = int(math.ceil(MINLEG / G))
    # state: (cell, dir, run) run capped at nleg; turn allowed only by +-1 dir when run >= nleg (or at start)
    start = []
    pq = []; best = {}
    for d in range(8):
        st = (sA, d, nleg); best[st] = 0; heapq.heappush(pq, (math.dist(A, B), 0, st, None))
    par = {}
    goal = None
    TURN = 0.3
    while pq:
        f, g, st, pr = heapq.heappop(pq)
        if best.get(st, 1e9) < g - 1e-9: continue
        c, d, run = st
        if c == sB and (run >= nleg or True):
            goal = st; break
        for nd in (d, (d + 1) % 8, (d - 1) % 8):
            if nd != d and run < nleg: continue
            dx, dy = DIRS[nd]; n = (c[0] + dx, c[1] + dy)
            if not (0 <= n[0] < nx and 0 <= n[1] < ny) or not free[n]: continue
            step = G * (1.4142 if dx and dy else 1)
            nrun = min(nleg, 1 if nd != d else run + 1)
            ng = g + step + (TURN if nd != d else 0)
            ns = (n, nd, nrun)
            if ng < best.get(ns, 1e9):
                best[ns] = ng; par[ns] = st
                heapq.heappush(pq, (ng + math.dist(xy(n), B), ng, ns, st))
        if len(best) > 400000: break
    if goal is None: return None
    path = [goal]
    while path[-1] in par: path.append(par[path[-1]])
    path = path[::-1]
    pts = [xy(s[0]) for s in path]
    # compress collinear
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, c, e = out[-1], pts[i], pts[i + 1]
        if abs((c[0] - a[0]) * (e[1] - c[1]) - (c[1] - a[1]) * (e[0] - c[0])) > 1e-9: out.append(c)
    out.append(pts[-1])
    if math.dist(out[-1], B) > 1e-4:
        if len(out) < 3: return None
        p2, p1, pe = out[-3], out[-2], out[-1]
        d1 = (p1[0] - p2[0], p1[1] - p2[1]); d2 = (pe[0] - p1[0], pe[1] - p1[1])
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-12: return None
        tt = ((B[0] - p2[0]) * d2[1] - (B[1] - p2[1]) * d2[0]) / den
        q = (round(p2[0] + tt * d1[0], 4), round(p2[1] + tt * d1[1], 4))
        out[-2] = q; out[-1] = B
        for a_, c_ in ((p2, q), (q, B)):
            g_ = LineString([a_, c_]).buffer(w / 2)
            if OBU is not None and LineString([a_, c_]).intersects(OBU): return None
            if not edge.contains(g_): return None
    newlen = sum(math.dist(out[i], out[i + 1]) for i in range(len(out) - 1))
    if newlen > oldlen + SLACK: return None
    for i in range(1, len(out) - 2):
        if math.dist(out[i], out[i + 1]) < MINLEG - 1e-6: return None
    return out
def chain_pts(ch, A):
    pts = [A]; cur = A
    for x in ch:
        cur = P(x.GetEnd()) if P(x.GetStart()) == cur else P(x.GetStart()); pts.append(cur)
    return pts
def score(pts):
    """bad features of a point list: odd angles, interior legs < MINLEG, corners < 134 deg"""
    n = 0
    for i in range(len(pts) - 1):
        if math.dist(pts[i], pts[i + 1]) > 0.05 and not ang_ok(pts[i], pts[i + 1]): n += 1
        if 1e-4 < math.dist(pts[i], pts[i + 1]) < MINLEG and 0 < i < len(pts) - 2: n += 1
    for i in range(1, len(pts) - 1):
        v1 = (pts[i - 1][0] - pts[i][0], pts[i - 1][1] - pts[i][1]); v2 = (pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 < 1e-4 or n2 < 1e-4: continue
        if math.degrees(math.acos(max(-1, min(1, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2))))) < 134: n += 1
    return n
def place(ch, r, proto):
    l, net, wd = proto.GetLayer(), proto.GetNetCode(), proto.GetWidth()
    for x in ch:
        b.Remove(x)
        if x in tracks: tracks.remove(x)
    for i in range(len(r) - 1):
        s = pcbnew.PCB_TRACK(b); s.SetStart(pcbnew.VECTOR2I(F(r[i][0]), F(r[i][1]))); s.SetEnd(pcbnew.VECTOR2I(F(r[i + 1][0]), F(r[i + 1][1])))
        s.SetLayer(l); s.SetNetCode(net); s.SetWidth(wd); b.Add(s); tracks.append(s)
def window_fix(ch, A, B):
    """full-chain route failed: re-route short windows of the chain around each bad spot, keep a window if the
    chain's bad-feature score drops"""
    fixed = 0
    for _ in range(6):
        pts = chain_pts(ch, A); base = score(pts)
        if base == 0: break
        done_one = False
        for k in (1, 2, 3, 4, 6):
            for i in range(1, len(pts) - 1):
                s0, e0 = max(0, i - k), min(len(pts) - 1, i + k)
                if score(pts[max(0, s0 - 1):e0 + 2]) == 0: continue
                sub = ch[s0:e0]
                r = route(sub, pts[s0], pts[e0])
                if not r: continue
                newpts = pts[:s0] + r + pts[e0 + 1:]
                if score(newpts) >= base: continue
                proto = sub[0]; place(sub, r, proto)
                newtr = tracks[-(len(r) - 1):]
                ch = ch[:s0] + newtr + ch[e0:]
                fixed += 1; done_one = True; break
            if done_one: break
        if not done_one: break
    return fixed, score(chain_pts(ch, A))
done = set(); n_ok = 0; n_fail = 0; n_win = 0
for t in list(tracks):
    if t.IsLocked() or U(t) in done or t not in tracks: continue
    ch, A, B = chain_of(t)
    for x in ch: done.add(U(x))
    if any(x.IsLocked() for x in ch) or not chain_bad(ch, A, B): continue
    r = route(ch, A, B)
    nm = t.GetNetname()
    if not r:
        fx, left = window_fix(ch, A, B)
        if fx: n_win += fx; print('WIN', nm, b.GetLayerName(t.GetLayer()), A, B, fx, 'windows, left', left)
        if left: n_fail += 1; print('FAIL', nm, b.GetLayerName(t.GetLayer()), A, B)
        continue
    place(ch, r, t)
    n_ok += 1; print('OK', nm, b.GetLayerName(t.GetLayer()), A, B, len(r) - 1, 'segs')
print('rerouted', n_ok, 'windows', n_win, 'failed', n_fail); bg.save(b, IN, OUT)
