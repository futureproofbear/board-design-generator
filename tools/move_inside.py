"""Move long signal runs off the outer layers onto inner stripline layers.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/move_inside.py IN.kicad_pcb OUT.kicad_pcb --layers In2.Cu,In4.Cu [options]

A run is a connected piece of one net's track on an outer layer (--outer). Runs longer than --min mm with
exactly two ends are taken, longest first. Each end is a via of the net (a through via reaches every layer,
so the inner route starts there), a through-hole pad (the same), or an SMD pad on the outer layer: then a
new through via (--via-d / --via-drill) is placed within --stub-r mm of the pad, clear on every layer, with
a stub on the outer layer. The inner route is a single-layer A* (--grid, 8 directions, a bend costs 0.1 mm)
on each layer of --layers; the shortest that fits within --len-factor x the old run + --len-add mm is
used, then the old run is removed. With --rip, a run with no single-layer route is lifted instead: its new
vias and stubs are placed and the run is recorded in OUT.lifted.json for a multi-layer router;
restore_runs.py puts back what that router does not close.

Obstacles: other nets' tracks on the layer, every via and hole, pads on the layer; --cl from copper
(--hs-cl to --hs nets, except inside the courtyard of --hs-free-ref, where the fan-out field allows no
such distance), --hole-cl from holes (--small-hole-cl from vias whose drill is under --small-drill), the
board edge inset by --edge. Skipped: --power nets, --skip nets (length-matched buses), pairs (a net with a
P/N partner) and runs with more than two ends. Prints one line per run.

Why (knowledge/routing_practice.md): an inner track between two planes is a stripline, with a contained
field and steady impedance; the outer layers are needed for parts, decoupling ties and rework, and outer
copper is exposed to handling and ESD. Check the result with KiCad's DRC and route_audit.py, then tidy
it with tidy_routes.py. The input board is never overwritten.
"""
import argparse
import collections
import fnmatch
import heapq
import json
import math
import re

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("inp")
ap.add_argument("out")
ap.add_argument("--layers", required=True, help="inner signal layers to try, KiCad names, comma-separated")
ap.add_argument("--outer", default="F.Cu,B.Cu")
ap.add_argument("--min", type=float, default=20.0, help="shortest run to move, mm")
ap.add_argument("--max-runs", type=int, default=1000)
ap.add_argument("--nets", default="*")
ap.add_argument("--skip", default="", help="net globs never moved (length-matched buses)")
ap.add_argument("--power", default="+*,GND*,VDD*,VCC*,*VTT*")
ap.add_argument("--hs", default="", help="high-speed net globs kept --hs-cl away")
ap.add_argument("--hs-cl", type=float, default=0.5)
ap.add_argument("--hs-free-ref", default="", help="part whose courtyard is exempt from --hs-cl")
ap.add_argument("--cl", type=float, default=0.12)
ap.add_argument("--hole-cl", type=float, default=0.25)
ap.add_argument("--small-hole-cl", type=float, default=0.19)
ap.add_argument("--small-drill", type=float, default=0.2)
ap.add_argument("--grid", type=float, default=0.05)
ap.add_argument("--via-d", type=float, default=0.45)
ap.add_argument("--via-drill", type=float, default=0.20)
ap.add_argument("--edge", type=float, default=0.5)
ap.add_argument("--stub-r", type=float, default=2.0)
ap.add_argument("--min-w", type=float, default=0.1)
ap.add_argument("--max-w", type=float, default=0.2)
ap.add_argument("--len-factor", type=float, default=1.5)
ap.add_argument("--len-add", type=float, default=2.0)
ap.add_argument("--rip", action="store_true")
A = ap.parse_args()

gl = lambda s: [g for g in s.split(",") if g]
match = lambda n, gs: any(fnmatch.fnmatchcase(n, g) for g in gs)
MIN, MAXRUNS, NETS, LAYERS, RIP = A.min, A.max_runs, gl(A.nets), gl(A.layers), A.rip
b = pcbnew.LoadBoard(A.inp); M, F = pcbnew.ToMM, pcbnew.FromMM
sn = lambda o: str(o.GetNetname()).split("/")[-1]
P = lambda v: (M(v.x), M(v.y))
CL, G, W_VIA, D_VIA, HOLECL = A.cl, A.grid, A.via_d, A.via_drill, A.hole_cl
HS = gl(A.hs)
isx = lambda n: match(n, HS)
fullname = {}
for k in b.GetNetsByName().keys():                    # names as str first, objects by FindNet (kicad_python.md)
    fullname.setdefault(str(k).split("/")[-1], str(k))
allnets = set(fullname)


def partner(n):
    m = re.match(r"^(.*)([PN])(\d*)$", n)
    return bool(m) and (m.group(1) + ("N" if m.group(2) == "P" else "P") + m.group(3)) in allnets


power = lambda n: match(n, gl(A.power))
skip = lambda n: not n or power(n) or match(n, gl(A.skip)) or partner(n)
OUTER = [b.GetLayerID(n) for n in gl(A.outer)]
CU = [l for l in range(pcbnew.PCB_LAYER_ID_COUNT) if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l)]
if A.hs_free_ref:
    _fp = b.FindFootprintByReference(A.hs_free_ref)
    _cb = _fp.GetCourtyard(pcbnew.F_CrtYd if not _fp.IsFlipped() else pcbnew.B_CrtYd).BBox()
    in_free = lambda x, y: M(_cb.GetLeft()) <= x <= M(_cb.GetRight()) and M(_cb.GetTop()) <= y <= M(_cb.GetBottom())
else:
    in_free = lambda x, y: False
ebb = b.GetBoardEdgesBoundingBox()
EB = (M(ebb.GetLeft()) + A.edge, M(ebb.GetTop()) + A.edge, M(ebb.GetRight()) - A.edge, M(ebb.GetBottom()) - A.edge)


def runs():
    out = []
    by = collections.defaultdict(list)
    for t in b.GetTracks():
        if t.GetClass() == "PCB_TRACK" and t.GetLayer() in OUTER and not skip(sn(t)) and match(sn(t), NETS):
            by[(sn(t), t.GetLayer())].append(t)
    for (net, L), ts in by.items():
        par = list(range(len(ts)))

        def f(i):
            while par[i] != i: par[i] = par[par[i]]; i = par[i]
            return i
        for i, t in enumerate(ts):
            for j in range(i):
                o = ts[j]; w = (t.GetWidth() + o.GetWidth()) / 2
                if any(pcbnew.SEG(o.GetStart(), o.GetEnd()).Distance(e) <= w for e in (t.GetStart(), t.GetEnd())) or \
                   any(pcbnew.SEG(t.GetStart(), t.GetEnd()).Distance(e) <= w for e in (o.GetStart(), o.GetEnd())): par[f(i)] = f(j)
        comp = collections.defaultdict(list)
        for i, t in enumerate(ts): comp[f(i)].append(t)
        for c in comp.values():
            ln = sum(M(t.GetLength()) for t in c)
            if ln > MIN: out.append((ln, net, L, c))
    out.sort(key=lambda x: -x[0]); return out


def terminals(net, L, ts):
    """the run's ends: ('via', xy, via) or ('pad', xy, pad); anything touching the run counts"""
    ends = []
    for v in b.GetTracks():
        if v.GetClass() != "PCB_VIA" or sn(v) != net: continue
        vp = v.GetPosition(); r = v.GetWidth(L) / 2
        if any(pcbnew.SEG(t.GetStart(), t.GetEnd()).Distance(vp) <= r + t.GetWidth() / 2 for t in ts): ends.append(("via", P(vp), v))
    for fp in b.GetFootprints():
        for p in fp.Pads():
            if sn(p) != net or not p.IsOnLayer(L): continue
            sh = p.GetEffectiveShape(L)
            if any(sh.Collide(pcbnew.SEG(t.GetStart(), t.GetEnd()), t.GetWidth() // 2) for t in ts):
                ends.append(("pad", P(p.GetPosition()), p))
    return ends


def build_blocked(net, L, box, hw):
    bx0, by0, bx1, by1 = box; nx, ny = int((bx1 - bx0) / G) + 1, int((by1 - by0) / G) + 1
    blk = bytearray(nx * ny)
    obs = []
    for t in b.GetTracks():
        if sn(t) == net: continue
        if t.GetClass() == "PCB_VIA":
            obs.append((t.GetEffectiveShape(L), sn(t), "cu"))
            obs.append((t.GetEffectiveHoleShape(), sn(t), A.small_hole_cl if M(t.GetDrillValue()) < A.small_drill else HOLECL))
        elif t.GetLayer() == L: obs.append((t.GetEffectiveShape(L), sn(t), "cu"))
    for fp in b.GetFootprints():
        for p in fp.Pads():
            if sn(p) == net and sn(p): continue
            if p.IsOnLayer(L): obs.append((p.GetEffectiveShape(L), sn(p), "cu"))
            if p.GetDrillSize().x: obs.append((p.GetEffectiveHoleShape(), sn(p), HOLECL))
    for shp, onet, kind in obs:
        bb = shp.BBox(); x0, y0, x1, y1 = M(bb.GetLeft()), M(bb.GetTop()), M(bb.GetRight()), M(bb.GetBottom())
        cmax = (A.hs_cl if isx(onet) else max(CL, HOLECL)) + 0.05
        if x1 + cmax < bx0 or x0 - cmax > bx1 or y1 + cmax < by0 or y0 - cmax > by1: continue
        i0, i1 = max(0, int((x0 - cmax - bx0) / G)), min(nx - 1, int((x1 + cmax - bx0) / G) + 1)
        j0, j1 = max(0, int((y0 - cmax - by0) / G)), min(ny - 1, int((y1 + cmax - by0) / G) + 1)
        for i in range(i0, i1 + 1):
            x = bx0 + i * G
            for j in range(j0, j1 + 1):
                k = j * nx + i
                if blk[k]: continue
                y = by0 + j * G
                cl = (A.hs_cl if (isx(onet) and not in_free(x, y)) else CL) if kind == "cu" else kind
                if shp.Collide(pcbnew.VECTOR2I(F(x), F(y)), F(cl + hw + G / 2)): blk[k] = 1
    for j in range(ny):                       # board edge
        for i in range(nx):
            x, y = bx0 + i * G, by0 + j * G
            if not (EB[0] <= x <= EB[2] and EB[1] <= y <= EB[3]): blk[j * nx + i] = 1
    return blk, nx, ny


def astar(blk, nx, ny, box, S, E):
    bx0, by0 = box[0], box[1]
    cell = lambda p: (int(round((p[0] - bx0) / G)), int(round((p[1] - by0) / G)))
    s, e = cell(S), cell(E)
    for c in (s, e):                          # the start and end cells sit in their own via: clear a disc there
        for di in range(-5, 6):
            for dj in range(-5, 6):
                i, j = c[0] + di, c[1] + dj
                if 0 <= i < nx and 0 <= j < ny and math.hypot(di, dj) * G <= 0.23: blk[j * nx + i] = 0
    D8 = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]
    h = lambda c: G * (max(abs(c[0] - e[0]), abs(c[1] - e[1])) + 0.4142 * min(abs(c[0] - e[0]), abs(c[1] - e[1])))
    dist = {(s, -1): 0.0}; prev = {}; pq = [(h(s), 0.0, s, -1)]; goal = None
    while pq:
        fcost, g, c, d = heapq.heappop(pq)
        if g > dist.get((c, d), 1e18): continue
        if c == e: goal = (c, d); break
        for k, (di, dj) in enumerate(D8):
            q = (c[0] + di, c[1] + dj)
            if not (0 <= q[0] < nx and 0 <= q[1] < ny) or blk[q[1] * nx + q[0]]: continue
            ng = g + G * (1.4142 if di and dj else 1) + (0.1 if d not in (-1, k) else 0)
            if ng < dist.get((q, k), 1e18): dist[(q, k)] = ng; prev[(q, k)] = (c, d); heapq.heappush(pq, (ng + h(q), ng, q, k))
    if goal is None: return None
    path = []; st = goal
    while st != (s, -1): path.append(st[0]); st = prev[st]
    path.append(s); path = path[::-1]
    pts = [(bx0 + i * G, by0 + j * G) for i, j in path]; pts[0], pts[-1] = S, E
    out = [pts[0]]
    for p in pts[1:]:
        if len(out) >= 2:
            a, c = out[-2], out[-1]
            if abs((c[0] - a[0]) * (p[1] - c[1]) - (c[1] - a[1]) * (p[0] - c[0])) < 1e-9: out[-1] = p; continue
        out.append(p)
    return out


def local(net, c, r=3.5):
    """other nets' copper near c: (kind, object)"""
    near = lambda bb: M(bb.GetRight()) > c[0] - r and M(bb.GetLeft()) < c[0] + r and M(bb.GetBottom()) > c[1] - r and M(bb.GetTop()) < c[1] + r
    out = [("v" if t.GetClass() == "PCB_VIA" else "t", t) for t in b.GetTracks() if sn(t) != net and near(t.GetBoundingBox())]
    out += [("p", p) for fp in b.GetFootprints() for p in fp.Pads() if sn(p) != net and near(p.GetBoundingBox())]
    return out


def via_ok(x, y, net, loc):
    """a new through via at (x, y): --cl copper clearance on every layer, --hole-cl hole to hole, inside the board"""
    if not (EB[0] + 0.3 <= x <= EB[2] - 0.3 and EB[1] + 0.3 <= y <= EB[3] - 0.3): return False
    V = pcbnew.VECTOR2I(F(x), F(y))
    for kind, o in loc:
        if kind == "v":
            d = math.dist(P(o.GetPosition()), (x, y))
            if d < W_VIA / 2 + M(o.GetWidth(CU[0])) / 2 + CL or d < D_VIA / 2 + M(o.GetDrillValue()) / 2 + HOLECL: return False
        elif kind == "t":
            if o.GetEffectiveShape(o.GetLayer()).Collide(V, F(W_VIA / 2 + (A.hs_cl if isx(sn(o)) else CL))): return False
        else:
            if any(o.IsOnLayer(l) and o.GetEffectiveShape(l).Collide(V, F(W_VIA / 2 + CL)) for l in CU): return False
            if o.GetDrillSize().x and o.GetEffectiveHoleShape().Collide(V, F(D_VIA / 2 + HOLECL)): return False
    return True


def seg_clear(net, L, a, c, w, loc):
    seg = pcbnew.SEG(pcbnew.VECTOR2I(F(a[0]), F(a[1])), pcbnew.VECTOR2I(F(c[0]), F(c[1])))
    for kind, o in loc:
        if kind == "v":
            if o.GetEffectiveShape(L).Collide(seg, F(CL + w / 2)): return False
        elif kind == "t":
            if o.GetLayer() == L and o.GetEffectiveShape(L).Collide(seg, F((A.hs_cl if isx(sn(o)) else CL) + w / 2)): return False
        elif o.IsOnLayer(L) and o.GetEffectiveShape(L).Collide(seg, F(CL + w / 2)): return False
    return True


def pad_via(net, L, pad, toward, w):
    """a via site within --stub-r of the pad (clear on all layers) with a clear outer-layer stub; nearest to
    the pad, ties broken toward the other end"""
    c = P(pad.GetPosition()); best = []; loc = local(net, c, max(3.5, A.stub_r + 1.5))
    n = int(round(A.stub_r / G))
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            x, y = round(c[0] + i * G, 3), round(c[1] + j * G, 3); d = math.dist((x, y), c)
            if d < W_VIA or d > A.stub_r: continue
            best.append((d + 0.1 * math.dist((x, y), toward) / 10, x, y))
    best.sort()
    for _, x, y in best[:400]:
        if via_ok(x, y, net, loc) and seg_clear(net, L, c, (x, y), w, loc): return (x, y)
    return None


netobj = lambda n: b.FindNet(fullname[n])


def add_track(net, L, a, c, w):
    t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I(F(a[0]), F(a[1]))); t.SetEnd(pcbnew.VECTOR2I(F(c[0]), F(c[1])))
    t.SetWidth(F(w)); t.SetLayer(L); t.SetNet(netobj(net)); b.Add(t)


def add_via(net, xy):
    v = pcbnew.PCB_VIA(b); v.SetPosition(pcbnew.VECTOR2I(F(xy[0]), F(xy[1]))); v.SetWidth(F(W_VIA)); v.SetDrill(F(D_VIA))
    v.SetNet(netobj(net)); v.SetViaType(pcbnew.VIATYPE_THROUGH); b.Add(v)


done = 0; stats = collections.Counter(); RIPPED = []
for ln, net, L, ts in runs():
    if done >= MAXRUNS: break
    Ln = b.GetLayerName(L); w = max(A.min_w, min(A.max_w, M(ts[0].GetWidth())))
    ends = terminals(net, L, ts)
    if len(ends) != 2: print(f"{net:22s} {Ln} {ln:5.1f} mm: {len(ends)} ends, left"); stats["left: not two ends"] += 1; continue
    starts = []; newvias = []; stubs = []
    for k, (kind, xy, obj) in enumerate(ends):
        if kind == "via" or (kind == "pad" and obj.GetAttribute() == pcbnew.PAD_ATTRIB_PTH): starts.append(xy); continue
        other = ends[1 - k][1]; site = pad_via(net, L, obj, other, w)
        if site is None: break
        starts.append(site); newvias.append(site); stubs.append((xy, site))
    if len(starts) != 2: print(f"{net:22s} {Ln} {ln:5.1f} mm: no via site by a pad, left"); stats["left: no via site"] += 1; continue
    S, E = starts
    box = (min(S[0], E[0]) - 6, min(S[1], E[1]) - 6, max(S[0], E[0]) + 6, max(S[1], E[1]) + 6)
    best = None
    for LN in LAYERS:
        IL = b.GetLayerID(LN)
        blk, nx, ny = build_blocked(net, IL, box, w / 2)
        path = astar(blk, nx, ny, box, S, E)
        if path is None: continue
        pl = sum(math.dist(a, c) for a, c in zip(path, path[1:]))
        if pl <= A.len_factor * ln + A.len_add and (best is None or pl < best[0]): best = (pl, LN, IL, path)
    if best is None and RIP:
        RIPPED.append({"net": net, "layer": Ln, "length": round(ln, 2), "width": M(ts[0].GetWidth()),
                       "tracks": [[*P(t.GetStart()), *P(t.GetEnd()), M(t.GetWidth())] for t in ts],
                       "vias": newvias, "stubs": [[*a, *c] for a, c in stubs], "stub_width": w})
        for t in ts: b.Remove(t)
        for xy in newvias: add_via(net, xy)
        for a, c in stubs: add_track(net, L, a, c, w)
        print(f"{net:22s} {Ln} {ln:5.1f} mm: lifted for a multi-layer router, {len(newvias)} new vias"); stats["lifted"] += 1; continue
    if best is None: print(f"{net:22s} {Ln} {ln:5.1f} mm: no inner route, left"); stats["left: no inner route"] += 1; continue
    pl, LN, IL, path = best
    for t in ts: b.Remove(t)
    for xy in newvias: add_via(net, xy)
    for a, c in stubs: add_track(net, L, a, c, w)
    for a, c in zip(path, path[1:]): add_track(net, IL, a, c, w)
    done += 1; stats["moved"] += 1
    print(f"{net:22s} {Ln} {ln:5.1f} mm -> {LN} {pl:5.1f} mm, {len(newvias)} new vias")
b.Save(A.out)
if RIP:
    json.dump(RIPPED, open(A.out + ".lifted.json", "w"), indent=0)
for k, v in sorted(stats.items()): print(k, v)
