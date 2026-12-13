"""Tidy routed copper: keep every pad, via and junction where it is and redraw only the track between them.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/tidy_routes.py IN.kicad_pcb OUT.kicad_pcb [options]

Passes (--passes, comma-separated, default snap,pull,chamfer):

    snap     zero-length and duplicate tracks removed; a track end that only overlaps copper of its net is moved
             onto it: onto the centre of a pad it overlaps, else a via centre or another track's end within
             reach, else the centre line of a track it overlaps (a proper T). Moves are checked at --snapcl.
             Writes OUT.open.json (ends with no copper of their net within reach).
    trim     (with snap) tracks with an end that touches nothing of its net are removed, up to 20 rounds.
             Writes OUT.dead.json. Prefer rm_dangling.py on KiCad's own DRC report (knowledge/routing_practice.md).
    pull     each chain of track (one net, layer and width, between anchors: pads, vias, junctions, width
             changes) is string-pulled: from each vertex the furthest later vertex reachable by one straight
             run, a 45/90-degree two-segment run or a three-segment run (turns of 45 or 90 degrees, legs of
             0.1 mm or more) that clears everything is taken, never more than --slack mm longer than the run it
             replaces. A single segment at an odd angle becomes a two-segment 45/90-degree run where that
             clears (at most 10 % or 0.1 mm longer).
    chamfer  remaining 90-degree corners mitred (legs up to 0.25 mm).

A collinear merge (exact, no length change) runs at the end on every chain.

Locked copper is never moved or removed by any pass: locked tracks are left out of snap and trim, a junction with a
locked track is an anchor, and a chain holding a locked track is not redrawn. (Before this, snap moved and removed
locked tracks: 8 locked segments of a copied flight cell on a private prototype, 2026-12-12.)

Before any pass, every unlocked track is split where another track of its net and layer ends on its middle (a T
that a router left there). Without the split the T is no junction to the pull pass, which can straighten the host
track away from it and open the net (measured: 2 nets opened on a private board, 2026-12-12).

Checks for every new segment: other nets' tracks, vias and pads at --cl (--hs-cl between a --matched net
and a --hs net); the net's own copper outside the run too, except within --anchor-r of the run's two
anchors, so no new loops are made; holes at --hole-cl; the board edge and edge-cut circles at --edge plus
half the edge line. With --split-signal and --split-plane, a new run on the signal layer may not cross the
plane layer's zone edges more often than the run it replaces (a split under a signal is a broken return path).

Pairs (a net with a P/N partner; with --bar-pairs also X / X_N names) only get the exact snap fixes,
except pairs named in --loose-pairs (no impedance or coupling needed: RS-422, Kelvin sense), which are tidied
as single nets while each new run stays within max(--pair-tol, the old run's distance) of its partner line.
Nets matched by --matched or --matched-class (length-matched buses) only take replacements that change the
run by at most --matched-step each and --matched-budget per net, and are never chamfered.

Order of use (knowledge/routing_practice.md): snap, then rm_dangling.py until KiCad's DRC reports nothing
dangling; then pull,chamfer, rm_dangling.py again; prune_loops.py on looped signal nets; a last snap; then
DRC and the design's length checks against the board before. The input board is never overwritten. The input's
.kicad_pro must sit beside it; it and the .kicad_dru are copied beside the output.

Options:
    --passes LIST         snap,pull,chamfer
    --nets GLOBS          nets to work on (*)
    --cl MM               clearance for new runs (0.12). Set it to the largest copper rule a track must keep, usually
                          the fab's pad-to-track rule plus 0.01 (0.21 for PCBWay's 0.20): at the track-to-track
                          rule the pull pass draws tracks the fab's pad rule rejects
    --slack MM            pull: how much longer a straighter run may be than the one it replaces (0.05)
    --snapcl MM           clearance for snap moves (0.10; the rule clearance)
    --hole-cl MM          copper to hole (0.25)
    --edge MM             copper to board edge (0.3)
    --anchor-r MM         own-net copper ignored this close to a run's anchors (0.3)
    --hs GLOBS            high-speed nets (transceivers, reference clocks)
    --matched GLOBS       length-matched nets (memory buses)
    --matched-class SUBS  net class names containing any of these count as matched
    --hs-cl MM            clearance between a matched net and a high-speed net (0.5)
    --matched-step MM     largest length change per replacement on a matched net (0.1)
    --matched-budget MM   largest total length change per matched net (0.3)
    --bar-pairs GLOBS     nets paired by the X / X_N naming (clocks such as CK0 / CK_N0)
    --loose-pairs GLOBS   pairs tidied as single nets kept side by side
    --pair-tol MM         loose-pair distance allowance (0.3)
    --split-signal LAYER  signal layer next to a split plane (KiCad layer name)
    --split-plane LAYER   the split plane layer
"""
import argparse
import collections
import fnmatch
import json
import math
import re

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("inp")
ap.add_argument("out")
ap.add_argument("--passes", default="snap,pull,chamfer")
ap.add_argument("--nets", default="*")
ap.add_argument("--cl", type=float, default=0.12)
ap.add_argument("--snapcl", type=float, default=0.10)
ap.add_argument("--hole-cl", type=float, default=0.25)
ap.add_argument("--slack", type=float, default=0.05)
ap.add_argument("--edge", type=float, default=0.3)
ap.add_argument("--anchor-r", type=float, default=0.3)
ap.add_argument("--hs", default="")
ap.add_argument("--matched", default="")
ap.add_argument("--matched-class", default="")
ap.add_argument("--hs-cl", type=float, default=0.5)
ap.add_argument("--matched-step", type=float, default=0.1)
ap.add_argument("--matched-budget", type=float, default=0.3)
ap.add_argument("--bar-pairs", default="")
ap.add_argument("--loose-pairs", default="")
ap.add_argument("--pair-tol", type=float, default=0.3)
ap.add_argument("--split-signal", default="")
ap.add_argument("--split-plane", default="")
A = ap.parse_args()

globs = lambda s: [g for g in s.split(",") if g]
matches = lambda n, gs: any(fnmatch.fnmatchcase(n, g) for g in gs)
PASSES = A.passes.split(","); NETS = globs(A.nets) or ["*"]
LOOSE, HS, MATCHED, BAR = globs(A.loose_pairs), globs(A.hs), globs(A.matched), globs(A.bar_pairs)
MCLASS = globs(A.matched_class)
CL, SNAPCL, HOLECL = A.cl, A.snapcl, A.hole_cl
IN, OUT = A.inp, A.out
import os, shutil, sys
# KiCad loads a board without its .kicad_pro under its own default rules, and saving then writes those defaults
# into the output's .kicad_pro: every later DRC on the output runs against rules nobody chose (measured: 15 false
# clearance errors on a private board, 2026-12-12). Refuse that, and carry the input's project and rule files over.
PRO_IN = os.path.splitext(IN)[0] + ".kicad_pro"
if not os.path.exists(PRO_IN):
    sys.exit("no %s beside the input board: KiCad would load it under its default rules" % PRO_IN)
b = pcbnew.LoadBoard(IN); M, F = pcbnew.ToMM, pcbnew.FromMM
# The defaults suit a fine-pitch board at 0.10 mm; a board with wider rules must pass its own (knowledge/routing_practice.md).
_ds = b.GetDesignSettings()
for _name, _mine, _board in (("--cl", CL, M(_ds.m_MinClearance)), ("--hole-cl", HOLECL, M(_ds.m_HoleClearance))):
    if _mine + 1e-6 < _board:
        print("WARNING: %s %.3f mm is below the board's own minimum %.3f mm; moved copper may fail DRC. "
              "Pass the board's (and the fabricator's per-item) clearances." % (_name, _mine, _board))
sn = lambda o: str(o.GetNetname()).split("/")[-1]
isx = lambda n: matches(n, HS)
allnets = {str(k).split("/")[-1] for k in b.GetNetsByName().keys()}


def partner(n):
    m = re.match(r"^(.*)([PN])(\d*)$", n)
    if matches(n, BAR):                                    # X_N0 <-> X0
        k = re.match(r"^(.*)_N(\d*)$", n)
        if k and k.group(1) + k.group(2) in allnets: return k.group(1) + k.group(2)
        k = re.match(r"^(.*?)(\d*)$", n)
        if k and k.group(1) + "_N" + k.group(2) in allnets: return k.group(1) + "_N" + k.group(2)
    if not m: return None
    q = m.group(1) + ("N" if m.group(2) == "P" else "P") + m.group(3)
    return q if q in allnets else None


PAIR = {n for n in allnets if partner(n) and not matches(n, LOOSE)}
netclass = {}
for t in b.GetTracks(): netclass.setdefault(sn(t), str(t.GetNet().GetNetClassName()))
isddr = lambda n: matches(n, MATCHED) or any(s in netclass.get(n, "") for s in MCLASS)
CU = [l for l in range(pcbnew.PCB_LAYER_ID_COUNT) if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l)]
L8 = b.GetLayerID(A.split_signal) if A.split_signal else None
L7 = b.GetLayerID(A.split_plane) if A.split_plane else None
stats = collections.Counter()

# ---------- obstacle index ----------
G = 0.5
cells = collections.defaultdict(set)      # (layer, i, j) -> ids
ent = {}                                  # id -> (net, layer, shape, kind, owner)  kind: "cu" or hole clearance (float)
byobj = collections.defaultdict(list)     # owner key -> entry ids
nid = [0]


def bbcells(L, x0, y0, x1, y1):
    for i in range(int(math.floor(x0 / G)), int(math.floor(x1 / G)) + 1):
        for j in range(int(math.floor(y0 / G)), int(math.floor(y1 / G)) + 1): yield (L, i, j)


def add(obj, net, L, shape, kind):
    nid[0] += 1; k = nid[0]; ent[k] = (net, L, shape, kind, obj); byobj[obj].append(k)
    bb = shape.BBox()
    for c in bbcells(L, M(bb.GetLeft()), M(bb.GetTop()), M(bb.GetRight()), M(bb.GetBottom())): cells[c].add(k)


def drop(obj):
    for k in byobj.pop(obj, []):
        net, L, shape, kind, _ = ent.pop(k); bb = shape.BBox()
        for c in bbcells(L, M(bb.GetLeft()), M(bb.GetTop()), M(bb.GetRight()), M(bb.GetBottom())): cells[c].discard(k)


tracks = {}                               # uuid -> PCB_TRACK
def tkey(t): return t.m_Uuid.AsString()


for t in b.GetTracks():
    if t.GetClass() == "PCB_VIA":
        for L in CU:
            if t.IsOnLayer(L): add(tkey(t), sn(t), L, t.GetEffectiveShape(L), "cu")
        add(tkey(t), sn(t), CU[0], t.GetEffectiveHoleShape(), HOLECL)
    elif t.GetClass() == "PCB_TRACK":
        tracks[tkey(t)] = t; add(tkey(t), sn(t), t.GetLayer(), t.GetEffectiveShape(t.GetLayer()), "cu")
for f in b.GetFootprints():
    for p in f.Pads():
        for L in CU:
            if p.IsOnLayer(L): add(id(p), sn(p), L, p.GetEffectiveShape(L), "cu")
        if p.GetDrillSize().x: add(id(p), sn(p), CU[0], p.GetEffectiveHoleShape(), HOLECL)
HOLEL = CU[0]   # holes are indexed once on the first copper layer and checked for every layer
ebb = None; circles = []; ehw = 0.0
for d in b.GetDrawings():
    if d.GetLayer() != pcbnew.Edge_Cuts: continue
    hw = M(d.GetWidth()) / 2; ehw = max(ehw, hw)
    if d.GetShapeStr() == "Rect":
        bb = d.GetBoundingBox(); ebb = (M(bb.GetLeft()) + hw, M(bb.GetTop()) + hw, M(bb.GetRight()) - hw, M(bb.GetBottom()) - hw)
    elif d.GetShapeStr() == "Circle":
        circles.append((M(d.GetCenter().x), M(d.GetCenter().y), M(d.GetRadius()) + hw))
if ebb is None:     # an outline drawn as lines or a polygon: its bounding box, less the line width
    bb = b.GetBoardEdgesBoundingBox()
    ebb = (M(bb.GetLeft()) + ehw, M(bb.GetTop()) + ehw, M(bb.GetRight()) - ehw, M(bb.GetBottom()) - ehw)
EDGE = A.edge + 0.01
l7edges = []
for z in b.Zones():
    if L7 is None or z.GetIsRuleArea() or not z.IsOnLayer(L7): continue
    o = z.Outline()
    for k in range(o.OutlineCount()):
        ch = o.Outline(k)
        for s in range(ch.SegmentCount()):
            sg = ch.CSegment(s); l7edges.append(((M(sg.A.x), M(sg.A.y)), (M(sg.B.x), M(sg.B.y))))


def segx(p, q, a, c):
    d = lambda u, v, w: (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    return (d(p, q, a) * d(p, q, c) < 0) and (d(a, c, p) * d(a, c, q) < 0)


def crossings(pts):
    n = 0
    for p, q in zip(pts, pts[1:]):
        for a, c in l7edges:
            if max(a[0], c[0]) < min(p[0], q[0]) or min(a[0], c[0]) > max(p[0], q[0]) or max(a[1], c[1]) < min(p[1], q[1]) or min(a[1], c[1]) > max(p[1], q[1]): continue
            if segx(p, q, a, c): n += 1
    return n


def segdist(p, a, c):
    vx, vy = c[0] - a[0], c[1] - a[1]; L2 = vx * vx + vy * vy
    t = 0 if L2 == 0 else max(0, min(1, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
    return math.dist(p, (a[0] + t * vx, a[1] + t * vy))


def clear(net, L, pts, w, cl=None, own=None):
    # own = (keys of the tracks being replaced, anchor points): the net's other copper is an obstacle too, except
    # within --anchor-r of the anchors where the run joins it
    hw = w / 2; base = CL if cl is None else cl
    for p, q in zip(pts, pts[1:]):
        for x, y in (p, q):
            if not (ebb[0] + EDGE + hw <= x <= ebb[2] - EDGE - hw and ebb[1] + EDGE + hw <= y <= ebb[3] - EDGE - hw): return False
        for cx, cy, r in circles:
            if segdist((cx, cy), p, q) < r + EDGE + hw: return False
        seg = pcbnew.SEG(pcbnew.VECTOR2I(F(p[0]), F(p[1])), pcbnew.VECTOR2I(F(q[0]), F(q[1])))
        m = max(A.hs_cl, base, HOLECL) + hw + 0.01
        x0, x1, y0, y1 = min(p[0], q[0]) - m, max(p[0], q[0]) + m, min(p[1], q[1]) - m, max(p[1], q[1]) + m
        seen = set()
        for LL in (L, HOLEL):
            for c in bbcells(LL, x0, y0, x1, y1):
                for k in cells.get(c, ()):
                    if k in seen: continue
                    seen.add(k); onet, oL, shape, kind, oobj = ent[k]
                    if kind == "cu":
                        if oL != L: continue
                        if onet == net:
                            if own is None or oobj in own[0]: continue
                            if any(shape.Collide(pcbnew.VECTOR2I(F(a[0]), F(a[1])), F(A.anchor_r)) for a in own[1]): continue
                            if shape.Collide(seg, F(CL + hw)): return False
                            continue
                        c2 = A.hs_cl if (isddr(net) and isx(onet)) or (isx(net) and isddr(onet)) else base
                    else:
                        c2 = kind
                    if shape.Collide(seg, F(c2 + hw)): return False
    return True


PT = collections.defaultdict(set)


def newtrack(net_item, L, w, a, c):
    t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I(F(a[0]), F(a[1]))); t.SetEnd(pcbnew.VECTOR2I(F(c[0]), F(c[1])))
    t.SetWidth(F(w)); t.SetLayer(L); t.SetNet(net_item); b.Add(t)
    tracks[tkey(t)] = t; add(tkey(t), sn(t), L, t.GetEffectiveShape(L), "cu")
    PT[(sn(t), L)].add(tkey(t))
    return t


def deltrack(t):
    k = tkey(t); drop(k); tracks.pop(k, None); b.Remove(t)


P = lambda v: (M(v.x), M(v.y))
want = lambda n: matches(n, NETS)

# ---------- split unlocked tracks at T-junctions in their middle ----------
for _ in range(5):
    tends = collections.defaultdict(set)
    for t in tracks.values():
        for e in (P(t.GetStart()), P(t.GetEnd())): tends[(sn(t), t.GetLayer())].add((round(e[0], 6), round(e[1], 6)))
    nsplit = 0
    for t in list(tracks.values()):
        if t.IsLocked() or not want(sn(t)): continue
        a, c = P(t.GetStart()), P(t.GetEnd()); L0 = math.dist(a, c)
        if L0 < 0.02: continue
        ux, uy = (c[0] - a[0]) / L0, (c[1] - a[1]) / L0
        cut = sorted((((e[0] - a[0]) * ux + (e[1] - a[1]) * uy), e) for e in tends[(sn(t), t.GetLayer())]
                     if 0.01 < (e[0] - a[0]) * ux + (e[1] - a[1]) * uy < L0 - 0.01 and abs((e[0] - a[0]) * uy - (e[1] - a[1]) * ux) < 0.005)
        if not cut: continue
        ni, L, w = t.GetNet(), t.GetLayer(), M(t.GetWidth()); deltrack(t)
        pts = [a] + [e for _, e in cut] + [c]
        for p0, p1 in zip(pts, pts[1:]): newtrack(ni, L, w, p0, p1)
        nsplit += 1
    stats["tracks split at a T in their middle"] += nsplit
    if not nsplit: break

# ---------- pass: snap ----------
if "snap" in PASSES:
    seen = {}
    for t in list(tracks.values()):
        if not want(sn(t)) or t.IsLocked(): continue
        a, c = P(t.GetStart()), P(t.GetEnd())
        if math.dist(a, c) < 1e-6: deltrack(t); stats["zero-length removed"] += 1; continue
        k = (sn(t), t.GetLayer(), t.GetWidth(), tuple(sorted([(round(a[0], 6), round(a[1], 6)), (round(c[0], 6), round(c[1], 6))])))
        if k in seen: deltrack(t); stats["duplicate removed"] += 1; continue
        seen[k] = t
    vias = collections.defaultdict(list)
    for v in b.GetTracks():
        if v.GetClass() == "PCB_VIA": vias[sn(v)].append(v)
    pads = collections.defaultdict(list)
    for f in b.GetFootprints():
        for p in f.Pads(): pads[sn(p)].append(p)
    OPEN = []; DEAD = []
    for it in range(3):
        ends = collections.defaultdict(list)
        for t in tracks.values():
            for e in (P(t.GetStart()), P(t.GetEnd())): ends[(sn(t), t.GetLayer(), (round(e[0], 6), round(e[1], 6)))].append(t)
        moved = 0; done = set()
        for (net, L, xy), ts in list(ends.items()):
            if len(ts) != 1 or not want(net) or id(ts[0]) in done: continue
            t = ts[0]; w = M(t.GetWidth()); V = pcbnew.VECTOR2I(F(xy[0]), F(xy[1]))
            if t.IsLocked(): continue
            if any(p.IsOnLayer(L) and p.HitTest(V) for p in pads[net]): continue
            if any(math.dist(P(v.GetPosition()), xy) <= M(v.GetDrillValue()) / 2 + 1e-3 for v in vias[net]): continue
            # on another same-net track's centre line (a T): connected properly
            if any(o is not t and sn(o) == net and o.GetLayer() == L and segdist(xy, P(o.GetStart()), P(o.GetEnd())) < 1e-3 for o in tracks.values() if abs(M(o.GetStart().x) - xy[0]) < 5 and abs(M(o.GetStart().y) - xy[1]) < 5): continue
            a, c = P(t.GetStart()), P(t.GetEnd()); other = c if (round(a[0], 6), round(a[1], 6)) == xy else a
            okey = (round(other[0], 6), round(other[1], 6))
            best = None
            touch = [q for q in pads[net] if q.IsOnLayer(L) and q.GetEffectiveShape(L).Collide(V, F(w / 2))]
            if touch:
                # an end that overlaps a pad of its net: onto the pad centre if that clears, else left as it is
                c0 = P(touch[0].GetPosition())
                if net not in PAIR and math.dist(other, c0) > 1e-6 and clear(net, L, [other, c0], w, cl=SNAPCL):
                    done.add(id(t)); ni = t.GetNet(); deltrack(t); newtrack(ni, L, w, other, c0); moved += 1; stats["ends moved onto their pad"] += 1
                else: stats["pad-overlap end left"] += 1
                continue
            for v in vias[net]:
                if v.IsOnLayer(L):
                    d = math.dist(P(v.GetPosition()), xy)
                    if d <= M(v.GetWidth(L)) / 2 + w / 2 and (best is None or d < best[0]): best = (d, P(v.GetPosition()))
            for (n2, L2, e2), ts2 in ends.items():
                if n2 == net and L2 == L and e2 != xy and e2 != okey and ts2[0] is not t and not any(id(x) in done for x in ts2):
                    d = math.dist(e2, xy)
                    if d <= (w + M(ts2[0].GetWidth())) / 2 and (best is None or d < best[0]): best = (d, e2)
            if best is None:
                # a T joined by overlap: onto the other track's centre line
                for o in tracks.values():
                    if o is t or sn(o) != net or o.GetLayer() != L or id(o) in done: continue
                    a2, c2 = P(o.GetStart()), P(o.GetEnd())
                    if max(a2[0], c2[0]) < xy[0] - 0.5 or min(a2[0], c2[0]) > xy[0] + 0.5 or max(a2[1], c2[1]) < xy[1] - 0.5 or min(a2[1], c2[1]) > xy[1] + 0.5: continue
                    d = segdist(xy, a2, c2)
                    if d <= (w + M(o.GetWidth())) / 2:
                        vx, vy = c2[0] - a2[0], c2[1] - a2[1]; l2 = vx * vx + vy * vy
                        q = max(0, min(1, ((xy[0] - a2[0]) * vx + (xy[1] - a2[1]) * vy) / l2)) if l2 else 0
                        pr = (a2[0] + q * vx, a2[1] + q * vy)
                        if best is None or d < best[0]: best = (d, pr)
                if best is not None: stats["T ends moved onto the centre line"] += 1
            if best is None:
                stats["open end left (no same-net copper within reach)"] += 1
                if it == 0 and len(OPEN) < 400: OPEN.append((net, b.GetLayerName(L), xy))
                continue
            if net in PAIR: stats["pair end overlapping, left"] += 1; continue
            if math.dist(other, best[1]) < 1e-6: stats["snap would collapse track"] += 1; continue
            if not clear(net, L, [other, best[1]], w, cl=SNAPCL): stats["snap blocked"] += 1; continue
            for (n2, L2, e2), ts2 in ends.items():
                if n2 == net and L2 == L and e2 == best[1]: done.update(id(x) for x in ts2)
            done.add(id(t)); ni = t.GetNet(); deltrack(t)
            newtrack(ni, L, w, other, best[1])
            moved += 1
        stats["ends snapped"] += moved
        if not moved: break
    seen = {}
    for t in list(tracks.values()):
        if t.IsLocked(): continue
        a, c = P(t.GetStart()), P(t.GetEnd())
        k = (sn(t), t.GetLayer(), t.GetWidth(), tuple(sorted([(round(a[0], 6), round(a[1], 6)), (round(c[0], 6), round(c[1], 6))])))
        if k in seen: deltrack(t); stats["duplicate removed after snap"] += 1; continue
        seen[k] = t
    json.dump(OPEN, open(OUT + ".open.json", "w"))
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    zby = collections.defaultdict(list)
    for z in b.Zones():
        if not z.GetIsRuleArea(): zby[sn(z)].append(z)
    bynl = {}

    def live(t, xy):
        net, L, w = sn(t), t.GetLayer(), M(t.GetWidth()); V = pcbnew.VECTOR2I(F(xy[0]), F(xy[1]))
        if any(p.IsOnLayer(L) and p.HitTest(V) for p in pads[net]): return True
        if any(v.IsOnLayer(L) and math.dist(P(v.GetPosition()), xy) <= M(v.GetWidth(L)) / 2 + w / 2 for v in vias[net]): return True
        if any(z.IsOnLayer(L) and z.HitTestFilledArea(L, V) for z in zby[net]): return True
        for o in bynl.get((net, L), ()):
            if tkey(o) != tkey(t) and tkey(o) in tracks and segdist(xy, P(o.GetStart()), P(o.GetEnd())) <= (M(o.GetWidth()) + w) / 2: return True
        return False
    for it in range(20 if "trim" in PASSES else 0):
        bynl = collections.defaultdict(list)
        for t in tracks.values(): bynl[(sn(t), t.GetLayer())].append(t)
        dead = [t for t in tracks.values() if want(sn(t)) and sn(t) not in PAIR and not t.IsLocked()
                and not (live(t, P(t.GetStart())) and live(t, P(t.GetEnd())))]
        if not dead: break
        for t in dead: stats["dead-end track removed"] += 1; DEAD.append((sn(t), b.GetLayerName(t.GetLayer()), P(t.GetStart()), P(t.GetEnd()))); deltrack(t)
    json.dump(DEAD, open(OUT + ".dead.json", "w"))


# ---------- chains ----------
def chains():
    ends = collections.defaultdict(list)
    for t in tracks.values():
        for e in (P(t.GetStart()), P(t.GetEnd())): ends[(sn(t), t.GetLayer(), (round(e[0], 6), round(e[1], 6)))].append(t)
    vxy = collections.defaultdict(list)
    for v in b.GetTracks():
        if v.GetClass() == "PCB_VIA": vxy[sn(v)].append((P(v.GetPosition()), M(v.GetWidth(CU[0])) / 2))
    pads = collections.defaultdict(list)
    for f in b.GetFootprints():
        for p in f.Pads(): pads[sn(p)].append(p)
    bynl = collections.defaultdict(list)
    for t in tracks.values(): bynl[(sn(t), t.GetLayer())].append(t)

    def anchor(net, L, xy):
        ts = ends[(net, L, xy)]
        if len(ts) != 2 or ts[0].GetWidth() != ts[1].GetWidth(): return True
        if any(x.IsLocked() for x in ts): return True          # locked copper is fixed: its ends are anchors
        if any(math.dist(c, xy) <= r + 1e-3 for c, r in vxy[net]): return True
        V = pcbnew.VECTOR2I(F(xy[0]), F(xy[1]))
        if any(p.IsOnLayer(L) and p.HitTest(V) for p in pads[net]): return True
        keys = {tkey(x) for x in ts}
        for o in bynl[(net, L)]:
            if tkey(o) in keys: continue
            if segdist(xy, P(o.GetStart()), P(o.GetEnd())) < 1e-3: return True
        return False
    isanc = {}
    for k in list(ends): isanc[k] = anchor(*k)
    used = set(); out = []
    kk = lambda e: (round(e[0], 6), round(e[1], 6))
    for (net, L, xy), ts in ends.items():
        if not isanc[(net, L, xy)]: continue
        for t in ts:
            if tkey(t) in used: continue
            pts = [xy]; seq = []; cur = t; at = xy
            while True:
                used.add(tkey(cur)); seq.append(cur)
                a, c = kk(P(cur.GetStart())), kk(P(cur.GetEnd())); nxt = c if a == at else a
                pts.append(nxt); at = nxt
                if isanc[(net, L, at)]: break
                o = [x for x in ends[(net, L, at)] if tkey(x) != tkey(cur)][0]
                if tkey(o) in used: break
                cur = o
            if not any(x.IsLocked() for x in seq):            # a chain holding locked copper is not redrawn
                out.append((net, L, M(t.GetWidth()), pts, seq))
    return out


TOG = A.pair_tol
LOOSEP = {n: partner(n) for n in allnets if partner(n) and n not in PAIR}


def partner_tracks(q, L):
    # the partner's tracks on L, kept current by newtrack/deltrack
    return [tracks[k] for k in PT.get((q, L), ()) if k in tracks]


_lp = set(LOOSEP.values())
for _t in tracks.values():
    if sn(_t) in _lp: PT[(sn(_t), _t.GetLayer())].add(tkey(_t))


def pdist(net, L, pts):
    """largest distance (sampled every 0.05 mm) from the run to its partner line on the layer; None without one"""
    q = LOOSEP.get(net)
    if not q: return None
    segs = [(P(t.GetStart()), P(t.GetEnd())) for t in partner_tracks(q, L)]
    if not segs: return None
    worst = 0.0
    for a, c in zip(pts, pts[1:]):
        k = max(1, int(math.dist(a, c) / 0.05))
        for i in range(k + 1):
            x = (a[0] + (c[0] - a[0]) * i / k, a[1] + (c[1] - a[1]) * i / k)
            worst = max(worst, min(segdist(x, s0, s1) for s0, s1 in segs))
    return worst


def together(net, L, new, old):
    """a loose pair's line stays by its partner: the new run strays no further than max(old run's distance, TOG)"""
    if net not in LOOSEP: return True
    dn = pdist(net, L, new)
    if dn is None: return True
    return dn <= max(pdist(net, L, old), TOG) + 1e-6


def oct2(p, q):
    dx, dy = q[0] - p[0], q[1] - p[1]; ax, ay = abs(dx), abs(dy); e = 1e-4
    if ax < e or ay < e or abs(ax - ay) < e: return [[q]]
    sx, sy = math.copysign(1, dx), math.copysign(1, dy); m = min(ax, ay)
    d1 = (p[0] + sx * m, p[1] + sy * m)                       # diagonal first
    s2 = (q[0] - sx * m, q[1] - sy * m)                       # straight first
    return [[d1, q], [s2, q]]


D8 = [(math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)) for k in range(8)]


def tri(p, q, maxlen):
    # three-segment 45/90-degree runs p -> q (turns of 45 or 90 degrees, every leg >= 0.1 mm), shortest first
    dx, dy = q[0] - p[0], q[1] - p[1]; d = math.hypot(dx, dy)
    if d > 6: return []
    out = []
    for k1 in range(8):
        for t1 in (-2, -1, 1, 2):
            k2 = (k1 + t1) % 8
            for t2 in (-2, -1, 1, 2):
                k3 = (k2 + t2) % 8; u1, u2, u3 = D8[k1], D8[k2], D8[k3]
                det = u1[0] * u3[1] - u1[1] * u3[0]
                s = 0.1
                while s <= min(d, 3) + 1e-9:
                    if abs(det) > 1e-9:
                        rx, ry = dx - s * u2[0], dy - s * u2[1]
                        l1 = (rx * u3[1] - ry * u3[0]) / det; l3 = (u1[0] * ry - u1[1] * rx) / det; l2 = s
                    else:
                        # u1 parallel to u3: l1 = s, solve l2 and l3 from l2 u2 + l3 u3 = d - s u1
                        det2 = u2[0] * u3[1] - u2[1] * u3[0]
                        if abs(det2) < 1e-9: break
                        rx, ry = dx - s * u1[0], dy - s * u1[1]
                        l2 = (rx * u3[1] - ry * u3[0]) / det2; l3 = (u2[0] * ry - u2[1] * rx) / det2; l1 = s
                    if min(l1, l2, l3) >= 0.1 - 1e-9 and l1 + l2 + l3 <= maxlen + 1e-6:
                        a = (p[0] + l1 * u1[0], p[1] + l1 * u1[1]); c = (a[0] + l2 * u2[0], a[1] + l2 * u2[1])
                        out.append((l1 + l2 + l3, [a, c, q]))
                    s += 0.05
    out.sort(key=lambda x: x[0])
    return [c for _, c in out]


plen = lambda pts: sum(math.dist(a, c) for a, c in zip(pts, pts[1:]))
nocross = lambda L, new, old: L != L8 or crossings(new) <= crossings(old)


def rewrite(net, L, w, seq, newpts):
    ni = seq[0].GetNet()
    for t in seq: deltrack(t)
    for a, c in zip(newpts, newpts[1:]):
        if math.dist(a, c) > 1e-6: newtrack(ni, L, w, a, c)


budget = collections.Counter()
if "pull" in PASSES:
    for net, L, w, pts, seq in chains():
        if not want(net) or net in PAIR or len(pts) < 2: continue
        ddr = isddr(net); i = 0; res = [pts[0]]; n = len(pts) - 1; changed = False
        OWN = ({tkey(t) for t in seq}, [pts[0], pts[-1]])
        while i < n:
            took = False
            for j in range(min(n, i + 80), i + 1, -1):
                sub = pts[i:j + 1]
                cands = oct2(pts[i], pts[j])
                if 3 < j - i <= 40: cands = cands + tri(pts[i], pts[j], plen(sub) + A.slack)
                for cand in cands:
                    if len(cand) >= j - i: continue
                    full = [pts[i]] + cand; save = plen(sub) - plen(full)
                    if save < (-0.02 if ddr else -A.slack): continue
                    if ddr and (save > A.matched_step or budget[net] + abs(save) > A.matched_budget): continue
                    if not nocross(L, full, sub): continue
                    if together(net, L, full, sub) and clear(net, L, full, w, own=OWN):
                        res += cand; i = j; took = True; changed = True
                        if ddr: budget[net] += abs(save)
                        break
                if took: break
            if not took and not ddr:
                p, q = pts[i], pts[i + 1]; dx, dy = abs(q[0] - p[0]), abs(q[1] - p[1])
                if min(dx, dy) > 1e-4 and abs(dx - dy) > 1e-4 and math.hypot(dx, dy) > 0.05:
                    for cand in oct2(p, q):
                        full = [p] + cand
                        if (plen(full) - math.dist(p, q) <= max(0.1, 0.1 * math.dist(p, q))
                                and min(math.dist(a, c) for a, c in zip(full, full[1:])) >= 0.05
                                and nocross(L, full, [p, q]) and together(net, L, full, [p, q])
                                and clear(net, L, full, w, own=OWN)):
                            res += cand; i += 1; took = True; changed = True; stats["off-angle hops squared"] += 1; break
            if not took: res.append(pts[i + 1]); i += 1
        if changed:
            stats["chains pulled"] += 1; stats["vertices removed"] += len(pts) - len(res)
            rewrite(net, L, w, seq, res)

if "chamfer" in PASSES:
    for net, L, w, pts, seq in chains():
        if not want(net) or net in PAIR or isddr(net) or len(pts) < 3: continue
        res = [pts[0]]; changed = False; OWN = ({tkey(t) for t in seq}, [pts[0], pts[-1]])
        for k in range(1, len(pts) - 1):
            a, v, c = res[-1], pts[k], pts[k + 1]
            u1 = (a[0] - v[0], a[1] - v[1]); u2 = (c[0] - v[0], c[1] - v[1]); l1, l2 = math.hypot(*u1), math.hypot(*u2)
            if l1 < 1e-6 or l2 < 1e-6: res.append(v); continue
            cos = (u1[0] * u2[0] + u1[1] * u2[1]) / (l1 * l2)
            if abs(cos) > 0.01: res.append(v); continue
            cc = min(0.25, l1 / 2, l2 / 2)
            if cc < 0.05: res.append(v); continue
            p1 = (v[0] + u1[0] / l1 * cc, v[1] + u1[1] / l1 * cc); p2 = (v[0] + u2[0] / l2 * cc, v[1] + u2[1] / l2 * cc)
            if nocross(L, [p1, p2], [p1, v, p2]) and together(net, L, [p1, p2], [p1, v, p2]) and clear(net, L, [p1, p2], w, own=OWN):
                res += [p1, p2]; changed = True; stats["corners mitred"] += 1
            else: res.append(v)
        res.append(pts[-1])
        if changed: rewrite(net, L, w, seq, res)

# collinear merge on everything (exact, no length change)
for net, L, w, pts, seq in chains():
    if len(pts) < 3: continue
    res = [pts[0]]
    for p in pts[1:]:
        if len(res) >= 2:
            a, c = res[-2], res[-1]
            if abs((c[0] - a[0]) * (p[1] - c[1]) - (c[1] - a[1]) * (p[0] - c[0])) < 1e-7 and (c[0] - a[0]) * (p[0] - c[0]) + (c[1] - a[1]) * (p[1] - c[1]) > 0:
                res[-1] = p; continue
        res.append(p)
    if len(res) < len(pts):
        stats["collinear vertices merged"] += len(pts) - len(res); rewrite(net, L, w, seq, res)
for k, v in sorted(stats.items()): print(f"{k:45s} {v}")
print("matched-net length change (mm, per net max)", round(max(budget.values(), default=0), 3))
b.Save(OUT)
for ext in (".kicad_pro", ".kicad_dru"):
    src, dst = os.path.splitext(IN)[0] + ext, os.path.splitext(OUT)[0] + ext
    if os.path.exists(src) and os.path.abspath(src) != os.path.abspath(dst):
        shutil.copyfile(src, dst)
