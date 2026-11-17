"""Joints that hold only by overlapping copper: a stricter connectivity test than KiCad's.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/overlap_joints.py BOARD.kicad_pcb [--nets GLOBS] [--power GLOBS] [--n 40]

KiCad joins two copper items whose shapes overlap. A joint that holds only that way (a track end inside
another track's width but off its centre line, an end near but not on another end) is fragile: a later
edit that shortens or moves one piece opens the net without a visible gap, and many tools that walk track
ends do not see it. Two reports:

1. ends: track ends that touch a same-net track of their layer within the two half-widths but more than
   0.001 mm off its centre line, and are not on another end, a via or a pad of the net. Counted as
   power (--power globs) or signal.
2. nets: nets whose copper splits into more than one piece when joined only exactly (track ends meeting,
   ends on a track's centre line, ends within a via's drill radius, ends inside a pad, via centres inside a
   pad, zones on their layers). Such nets are held together by overlap somewhere.

Fix with tidy_routes.py --passes snap (moves the ends onto the centre, pad or end they touch), then run
this again: trimming dead ends can leave new overlap-only joints (knowledge/routing_practice.md).
"""
import argparse
import collections
import fnmatch
import math

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("board")
ap.add_argument("--nets", default="*")
ap.add_argument("--power", default="+*,GND*,VDD*,VCC*,*VTT*")
ap.add_argument("--n", type=int, default=40)
A = ap.parse_args()
gl = lambda s: [g for g in s.split(",") if g]
want = lambda n: any(fnmatch.fnmatchcase(n, g) for g in gl(A.nets))
power = lambda n: any(fnmatch.fnmatchcase(n, g) for g in gl(A.power))
b = pcbnew.LoadBoard(A.board); M = pcbnew.ToMM; sn = lambda o: str(o.GetNetname()).split("/")[-1]
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
T = collections.defaultdict(list); V = collections.defaultdict(list); PD = collections.defaultdict(list); Z = collections.defaultdict(list)
for t in b.GetTracks():
    if not want(sn(t)): continue
    if t.GetClass() == "PCB_VIA": V[sn(t)].append(t)
    elif t.GetClass() == "PCB_TRACK": T[sn(t)].append(t)
for f in b.GetFootprints():
    for p in f.Pads(): PD[sn(p)].append((str(f.GetReference()) + "." + str(p.GetNumber()), p))
for z in b.Zones():
    if not z.GetIsRuleArea(): Z[sn(z)].append(z)

# 1. off-centre ends
out = []
for n, ts0 in T.items():
    by = collections.defaultdict(list)
    for t in ts0: by[t.GetLayer()].append(t)
    for L, ts in by.items():
        E = collections.Counter((e.x, e.y) for t in ts for e in (t.GetStart(), t.GetEnd()))
        for t in ts:
            for e in (t.GetStart(), t.GetEnd()):
                if E[(e.x, e.y)] > 1: continue
                if any(v.IsOnLayer(L) and math.dist((e.x, e.y), (v.GetPosition().x, v.GetPosition().y)) <= v.GetWidth(L) / 2 for v in V[n]): continue
                if any(p.IsOnLayer(L) and p.HitTest(e) for _, p in PD[n]): continue
                for o in ts:
                    if o is t: continue
                    d = pcbnew.SEG(o.GetStart(), o.GetEnd()).Distance(e)
                    if 1000 < d <= (o.GetWidth() + t.GetWidth()) / 2:
                        out.append((n, str(b.GetLayerName(L)), round(M(e.x), 3), round(M(e.y), 3), round(M(d), 3))); break
print("ends joined by overlap only:", len(out), dict(collections.Counter("power" if power(x[0]) else "signal" for x in out)))
for x in out[:A.n]: print("   ", x)

# 2. nets split under exact joins
bad = []
for n in sorted(set(T) | set(V)):
    if not n or len(PD[n]) < 2: continue
    par = {}

    def f(x):
        while par.setdefault(x, x) != x: par[x] = par[par[x]]; x = par[x]
        return x

    def u(a, c): par[f(a)] = f(c)
    key = lambda L, p: ("t", L, p.x, p.y)
    for t in T[n]: u(key(t.GetLayer(), t.GetStart()), key(t.GetLayer(), t.GetEnd()))
    ends = [(t.GetLayer(), e) for t in T[n] for e in (t.GetStart(), t.GetEnd())]
    for t in T[n]:
        s = pcbnew.SEG(t.GetStart(), t.GetEnd())
        for L, e in ends:
            if L == t.GetLayer() and s.Distance(e) <= 1000: u(key(L, e), key(L, t.GetStart()))
    for j, v in enumerate(V[n]):
        for L, e in ends:
            if v.IsOnLayer(L) and math.dist((e.x, e.y), (v.GetPosition().x, v.GetPosition().y)) <= v.GetDrillValue() / 2 + 1000: u(("v", j), key(L, e))
    for nm, p in PD[n]:
        for L, e in ends:
            if p.IsOnLayer(L) and p.HitTest(e): u(("p", nm), key(L, e))
        for j, v in enumerate(V[n]):
            if p.HitTest(v.GetPosition()): u(("p", nm), ("v", j))
    for k, z in enumerate(Z[n]):
        for L in z.GetLayerSet().Seq():
            for L2, e in ends:
                if L2 == L and z.HitTestFilledArea(L, e): u(("z", k), key(L, e))
            for j, v in enumerate(V[n]):
                if v.IsOnLayer(L) and z.HitTestFilledArea(L, v.GetPosition()): u(("z", k), ("v", j))
            for nm, p in PD[n]:
                if p.IsOnLayer(L) and z.HitTestFilledArea(L, p.GetPosition()): u(("z", k), ("p", nm))
    roots = {f(("p", nm)) for nm, _ in PD[n] if ("p", nm) in par}
    if len(roots) > 1: bad.append((n, len(roots)))
print("nets held together by overlap somewhere:", len(bad))
for x in bad[:A.n]: print("   ", x)
