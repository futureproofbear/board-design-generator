"""Routing that reads as drawn by a person: style metrics on unlocked copper (KiCad's Python). Read-only.

    python.exe route_metrics.py BOARD.kicad_pcb

Targets for a finished board: 0 jogs, 0 odd angles, 0 acute corners, 0 right-angle (unmitred) corners.
The definitions:
jog: a segment < 0.25 mm whose both ends join other track of its net only (not a pad or via) -- staircase residue;
a 45-degree leg of that length cutting a 90-degree corner (perpendicular runs on both sides) is a "mitre leg", not a jog.
odd: segment angle not a multiple of 45 deg.  acute: corner < 90 deg between consecutive segments.
right: 90 deg corner (unmitred).  vias per net, and tracks shorter than 0.25 mm that end on a pad (pad exits, fine)."""
import sys, math, collections, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); T = pcbnew.ToMM
tr = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
vias = collections.defaultdict(list)
for v in b.GetTracks():
    if v.Type() == pcbnew.PCB_VIA_T: vias[v.GetNetname()].append((T(v.GetPosition().x), T(v.GetPosition().y), T(v.GetWidth(pcbnew.F_Cu)) / 2))
pads = collections.defaultdict(list)
for p in b.GetPads(): pads[p.GetNetname()].append(p)
ends = collections.defaultdict(list)
def k(pt): return (round(T(pt.x), 4), round(T(pt.y), 4))
for t in tr: ends[(t.GetNetname(), t.GetLayer(), k(t.GetStart()))].append(t); ends[(t.GetNetname(), t.GetLayer(), k(t.GetEnd()))].append(t)
def on_anchor(t, pt):
    x, y = T(pt.x), T(pt.y)
    if any(math.hypot(x - a, y - c) <= r + 1e-3 for a, c, r in vias[t.GetNetname()]): return True
    return any(p.IsOnLayer(t.GetLayer()) and p.HitTest(pt) for p in pads[t.GetNetname()])
def direction(t, frm):
    a, z = (t.GetStart(), t.GetEnd()) if k(t.GetStart()) == frm else (t.GetEnd(), t.GetStart())
    dx, dy = T(z.x - a.x), T(z.y - a.y); n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 1e-9 else None
def mitre(t):
    """a short 45-degree leg cutting a 90-degree corner: one other track at each end, the two perpendicular"""
    ds = []
    for pt in (t.GetStart(), t.GetEnd()):
        o = [x for x in ends[(t.GetNetname(), t.GetLayer(), k(pt))] if x is not t]
        if len(o) != 1: return False
        d = direction(o[0], k(pt))
        if d is None: return False
        ds.append(d)
    (ax, ay), (bx, by) = ds; u = direction(t, k(t.GetStart()))
    if u is None or abs(ax * bx + ay * by) > 0.02: return False
    return all(abs(abs(u[0] * dx + u[1] * dy) - math.sqrt(0.5)) < 0.02 for dx, dy in ds)
c = collections.Counter()
for t in tr:
    if t.IsLocked(): continue
    s, e = t.GetStart(), t.GetEnd(); dx, dy = T(e.x - s.x), T(e.y - s.y); L = math.hypot(dx, dy)
    a = math.degrees(math.atan2(dy, dx)) % 45
    if L > 0.05 and min(a, 45 - a) > 1: c["odd angle"] += 1
    if L < 0.25:
        if on_anchor(t, s) or on_anchor(t, e):
            c["short pad/via exit"] += 1
        else:
            c["mitre leg" if mitre(t) else "jog"] += 1
for key, ts in ends.items():
    if len(ts) != 2 or any(x.IsLocked() for x in ts): continue
    (n, l, (x, y)) = key
    vs = []
    for t in ts:
        a, z = k(t.GetStart()), k(t.GetEnd()); far = z if a == (x, y) else a
        vs.append((far[0] - x, far[1] - y))
    (ax, ay), (bx, by) = vs; na, nb = math.hypot(ax, ay), math.hypot(bx, by)
    if na < 1e-6 or nb < 1e-6: continue
    ang = math.degrees(math.acos(max(-1, min(1, (ax * bx + ay * by) / (na * nb)))))
    if ang < 89: c["acute corner"] += 1
    elif ang < 91: c["right-angle corner"] += 1
print(dict(c), "unlocked tracks", sum(1 for t in tr if not t.IsLocked()), "vias", sum(len(v) for v in vias.values()))
