"""Find and prune copper loops on signal nets: keep only the shortest paths from a source pad to every other pad.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/prune_loops.py BOARD --list [--nets GLOBS] [--exclude GLOBS]
    "<KiCad install>/bin/python.exe" -X utf8 tools/prune_loops.py IN OUT --nets GLOBS [--src REF|*] [options]

--list prints, per net, the loops in its copper (cycle rank = edges - nodes + components of the track and via
graph), duplicate tracks, tracks lying inside one via, and the T-junctions found (an end landing mid-track).
Nothing is saved. Power and ground may mesh; pass them in --exclude.

Pruning, per net: tracks are split where an end of another track of the net and layer lies on them (within
half the width); a via joins track ends within its drill radius on its layers (the inner pads of unused
layers may be removed, the hole is what joins); a pad joins ends inside it and vias in it. Dijkstra from the
source pad; tracks no path uses are removed, tracks used in part are trimmed to the used parts (one track
per used piece), vias no path uses are removed. A net whose source pad is not joined, or with a pad the
search does not reach, is skipped and reported: never prune a net the graph cannot trace whole. Removal is
by UUID at the end, then the board is saved. Prints per net what went.

The source is --src REF, or with --src * (default) the largest IC on the net: the part with the most pads
among those whose reference starts with --ic-prefix (U), else any part. --src-for GLOB=REF (repeatable)
fixes the source for some nets (a memory bus: the controller).

Check afterwards with KiCad's DRC (nothing unrouted, nothing dangling) and with the design's length checks:
a pruned loop can lengthen a net when the shorter branch is the one that goes (knowledge/routing_practice.md).
"""
import argparse
import collections
import fnmatch
import heapq
import math

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("inp")
ap.add_argument("out", nargs="?")
ap.add_argument("--nets", default=None, help="net name globs, comma-separated (all nets with --list)")
ap.add_argument("--exclude", default="", help="net globs never touched (power, ground)")
ap.add_argument("--src", default="*")
ap.add_argument("--src-for", action="append", default=[], help="GLOB=REF")
ap.add_argument("--ic-prefix", default="U")
ap.add_argument("--list", action="store_true")
A = ap.parse_args()
if not A.list and not (A.out and A.nets): ap.error("OUT and --nets are needed unless --list")

b = pcbnew.LoadBoard(A.inp); M, F = pcbnew.ToMM, pcbnew.FromMM
sn = lambda o: str(o.GetNetname()).split("/")[-1]
gl = lambda s: [g for g in s.split(",") if g]
NG, EX = gl(A.nets or "*"), gl(A.exclude)
want = lambda n: bool(n) and any(fnmatch.fnmatchcase(n, g) for g in NG) and not any(fnmatch.fnmatchcase(n, g) for g in EX)
SRCFOR = [tuple(s.split("=", 1)) for s in A.src_for]
R = lambda p: (round(p[0], 4), round(p[1], 4))
tracks, vias, pads = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
for t in b.GetTracks():
    n = sn(t)
    if not want(n): continue
    if t.GetClass() == "PCB_VIA": vias[n].append(t)
    elif t.GetClass() == "PCB_TRACK": tracks[n].append(t)
for f in b.GetFootprints():
    for p in f.Pads():
        if want(sn(p)): pads[sn(p)].append((f.GetReference(), p))
NETS = sorted(set(tracks) | set(vias))


def list_loops():
    R3 = lambda v: round(v, 3)
    for n in NETS:
        vs = [(M(v.GetPosition().x), M(v.GetPosition().y), M(v.GetWidth(pcbnew.F_Cu)) / 2) for v in vias[n]]
        ts = [(t.GetLayer(), (M(t.GetStart().x), M(t.GetStart().y)), (M(t.GetEnd().x), M(t.GetEnd().y)), M(t.GetWidth()) / 2) for t in tracks[n]]
        parent = {}

        def f(x):
            while parent.setdefault(x, x) != x: parent[x] = parent[parent[x]]; x = parent[x]
            return x
        E = 0; nodes = set(); tj = []
        same = lambda a, c: any(math.dist(a, (vx, vy)) <= r + 1e-3 and math.dist(c, (vx, vy)) <= r + 1e-3 for vx, vy, r in vs)
        seen = set(); dup = invia = 0; kept = []
        for L, a, c, h in ts:
            k = (L,) + tuple(sorted([(R3(a[0]), R3(a[1])), (R3(c[0]), R3(c[1]))]))
            if k in seen: dup += 1; continue
            seen.add(k)
            if same(a, c): invia += 1; continue
            kept.append((L, a, c, h))
        ends = [(L, a) for L, a, c, h in kept] + [(L, c) for L, a, c, h in kept]
        for L, a, c, h in kept:
            pts = [a, c]
            for L2, e in ends:
                if L2 != L or math.dist(e, a) < 1e-3 or math.dist(e, c) < 1e-3: continue
                dx, dy = c[0] - a[0], c[1] - a[1]; ll = dx * dx + dy * dy
                if not ll: continue
                u = ((e[0] - a[0]) * dx + (e[1] - a[1]) * dy) / ll
                if 0 < u < 1 and math.hypot(a[0] + u * dx - e[0], a[1] + u * dy - e[1]) < h:
                    pts.append(e); tj.append((b.GetLayerName(L), R3(e[0]), R3(e[1])))
            pts = sorted(set((R3(p[0]), R3(p[1])) for p in pts), key=lambda p: math.dist(p, a))
            for p, q in zip(pts, pts[1:]):
                u, v = (L, p), (L, q); nodes.update([u, v]); E += 1
                parent[f(u)] = f(v)
        for i, (vx, vy, r) in enumerate(vs):
            vn = ("via", i); nodes.add(vn)
            for nd in list(nodes):
                if nd[0] != "via" and math.dist(nd[1], (vx, vy)) <= r + 1e-3:
                    E += 1; parent[f(vn)] = f(nd)
        comps = len({f(x) for x in nodes})
        rank = E - len(nodes) + comps
        if rank > 0 or dup:
            print(n, "loops", rank, "dup", dup, "in-via", invia, "T-junctions", sorted(set(tj))[:6])


if A.list:
    list_loops()
    raise SystemExit(0)


def source_ref(n):
    for g, ref in SRCFOR:
        if fnmatch.fnmatchcase(n, g): return ref
    if A.src != "*": return A.src
    refs = {r for r, _ in pads[n]}
    if not refs: return None
    return max(refs, key=lambda r: (r.startswith(A.ic_prefix), b.FindFootprintByReference(r).GetPadCount()))


REMOVE, TRIM, report = set(), [], {}
for n in NETS:
    T = [(t, t.GetLayer(), (M(t.GetStart().x), M(t.GetStart().y)), (M(t.GetEnd().x), M(t.GetEnd().y)), M(t.GetWidth()) / 2) for t in tracks[n]]
    ends = [(L, a) for _, L, a, c, h in T] + [(L, c) for _, L, a, c, h in T]
    G = collections.defaultdict(list)
    for i, (t, L, a, c, h) in enumerate(T):
        dx, dy = c[0] - a[0], c[1] - a[1]; ll = dx * dx + dy * dy; Ls = math.sqrt(ll)
        us = {0.0, 1.0}
        if ll:
            for L2, e in ends:
                if L2 != L: continue
                u = ((e[0] - a[0]) * dx + (e[1] - a[1]) * dy) / ll
                if 1e-6 < u < 1 - 1e-6 and math.hypot(a[0] + u * dx - e[0], a[1] + u * dy - e[1]) < h: us.add(u)
        us = sorted(us)
        pt = lambda u: R((a[0] + u * dx, a[1] + u * dy))
        for u0, u1 in zip(us, us[1:]):
            p, q = (L, pt(u0)), (L, pt(u1)); w = (u1 - u0) * Ls
            G[p].append((q, w, (i, u0, u1))); G[q].append((p, w, (i, u0, u1)))
    nodes = list(G.keys())
    for j, v in enumerate(vias[n]):
        vx, vy, r = M(v.GetPosition().x), M(v.GetPosition().y), M(v.GetDrillValue()) / 2
        vn = ("via", j)
        for nd in nodes:
            if v.IsOnLayer(nd[0]) and math.dist(nd[1], (vx, vy)) <= r + 1e-3:
                G[vn].append((nd, 0.0, None)); G[nd].append((vn, 0.0, None))
    src = None; terms = []
    S = source_ref(n)
    for k, (ref, p) in enumerate(pads[n]):
        pn = ("pad", k)
        for nd in nodes:
            if p.IsOnLayer(nd[0]) and p.HitTest(pcbnew.VECTOR2I(F(nd[1][0]), F(nd[1][1]))):
                G[pn].append((nd, 0.0, None)); G[nd].append((pn, 0.0, None))
        for j, v in enumerate(vias[n]):
            if p.HitTest(v.GetPosition()): G[pn].append((("via", j), 0.0, None)); G[("via", j)].append((pn, 0.0, None))
        if ref == S and src is None: src = pn
        else: terms.append(pn)
    if src is None or not G[src]: report[n] = "no source pad joined; skipped"; continue
    D = {src: 0.0}; prev = {}; h = [(0.0, 0, src)]; c = 0
    while h:
        d, _, u = heapq.heappop(h)
        if d > D[u]: continue
        for v, w, info in G[u]:
            if d + w < D.get(v, 1e18) - 1e-9: D[v] = d + w; prev[v] = (u, info); c += 1; heapq.heappush(h, (d + w, c, v))
    used = collections.defaultdict(set); usedv = set(); miss = []
    for tm in terms:
        if tm not in D: miss.append(tm); continue
        u = tm
        while u != src:
            if u[0] == "via": usedv.add(u[1])
            u, info = prev[u]
            if info: used[info[0]].add((info[1], info[2]))
            if u[0] == "via": usedv.add(u[1])
    if miss: report[n] = f"{len(miss)} pads not reached; skipped"; continue
    rm = tr = 0
    for i, (t, L, a, cc, hw) in enumerate(T):
        us = used.get(i)
        if not us: REMOVE.add(t.m_Uuid.AsString()); rm += 1; continue
        pieces = sorted(us)
        if len(pieces) > 1 or pieces[0][0] > 1e-9 or pieces[0][1] < 1 - 1e-9:
            TRIM.append((t.m_Uuid.AsString(), pieces)); tr += 1     # one track per used piece: every junction an end
    vr = 0
    for j, v in enumerate(vias[n]):
        if j not in usedv: REMOVE.add(v.m_Uuid.AsString()); vr += 1
    report[n] = f"removed {rm} tracks, trimmed {tr}, removed {vr} vias"
trimmap = {u: pcs for u, pcs in TRIM}
for t in list(b.GetTracks()):
    u = t.m_Uuid.AsString()
    if u in trimmap:
        a, c = t.GetStart(), t.GetEnd()
        at = lambda w: pcbnew.VECTOR2I(int(round(a.x + w * (c.x - a.x))), int(round(a.y + w * (c.y - a.y))))
        pcs = trimmap[u]
        for u0, u1 in pcs[1:]:
            nt = pcbnew.PCB_TRACK(b); nt.SetStart(at(u0)); nt.SetEnd(at(u1)); nt.SetWidth(t.GetWidth())
            nt.SetLayer(t.GetLayer()); nt.SetNet(t.GetNet()); b.Add(nt)
        t.SetStart(at(pcs[0][0])); t.SetEnd(at(pcs[0][1]))
dead = [t for t in b.GetTracks() if t.m_Uuid.AsString() in REMOVE]
for t in dead: b.Remove(t)
b.Save(A.out)
for n, r in sorted(report.items()): print(n, r)
