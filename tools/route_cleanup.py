"""Routing flow step 3: clean up an autorouted board before the person's review (FRAMEWORK.md).

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/route_cleanup.py BOARD.kicad_pcb [-o OUT.kicad_pcb] [--report R.md]

Does only what is plainly redundant, on unlocked copper only, and checks the changes against KiCad's
connectivity (the count of unconnected items must not rise; a batch that raises it is split in halves
until the offending change is found and left out):

1. merges collinear touching segments of one net, layer and width where nothing else meets the joint;
2. removes dangling stubs (a track end that touches nothing), repeatedly, so a dead branch goes whole, and
   tracks lying wholly on another track of their net and layer (duplicates and overlaps);
3. removes vias that join copper on one layer only (every track and pad at the via on the same layer,
   no zone of the net on another).

Then lists for the person, with board coordinates, what needs judgement rather than a rule: acute
angles (< 90 degrees between consecutive segments), right-angle corners, nets with more vias than
layer changes need (more than 2 per two-pin connection), degenerate jogs (< 0.05 mm; the 45-degree corner pieces an autorouter makes are fine). That review is the
15 to 30 minutes of hand cleanup; the script only saves the person the mechanical part.

The input board is never overwritten: the result goes to -o (default: <board>_clean.kicad_pcb).
"""
import argparse
import math
import os
import sys

import pcbnew

TOL = pcbnew.FromMM(0.001)
# Items are never removed while checking: after Remove() the pcbnew board object stops working (KiCad 10,
# knowledge/kicad_python.md). A candidate is detached instead and restored if the check fails; the detached
# items are deleted at the end, then the board is saved and loaded again. Detaching moves the item far off
# the board and clears its net: clearing the net alone is not enough, KiCad's connectivity still joins the
# item to the copper it touches (a removed via went unnoticed that way), and moving it alone leaves an
# isolated item of the net that counts as unconnected. Items are keyed by KiCad's UUID: pcbnew returns a new
# Python wrapper for the same item on every GetTracks(), so id() of a wrapper identifies nothing between calls.
DETACHED = {}           # uuid -> original net code
AWAY = pcbnew.VECTOR2I(pcbnew.FromMM(1000), 0)       # KiCad coordinates are 32-bit nanometres (+-2.1 m)


def uid(item):
    return item.m_Uuid.AsString()


def detach(item):
    DETACHED[uid(item)] = item.GetNetCode()
    item.SetNetCode(0)
    item.Move(AWAY)


def attach(item):
    item.Move(pcbnew.VECTOR2I(-AWAY.x, -AWAY.y))
    item.SetNetCode(DETACHED.pop(uid(item)))


def live(item):
    return uid(item) not in DETACHED


def mm(v):
    return pcbnew.ToMM(v)


def key(p):
    return (round(p.x / TOL), round(p.y / TOL))


def seg_dist(t, pt):
    """distance from pt to the centreline of track t"""
    a, b = t.GetStart(), t.GetEnd()
    dx, dy = b.x - a.x, b.y - a.y
    ll = dx * dx + dy * dy
    u = 0.0 if ll == 0 else max(0.0, min(1.0, ((pt.x - a.x) * dx + (pt.y - a.y) * dy) / ll))
    return math.hypot(a.x + u * dx - pt.x, a.y + u * dy - pt.y)


def tracks(board):
    return [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and live(t)]


def vias(board):
    return [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA" and live(t)]


def unconnected(board):
    board.BuildConnectivity()
    return board.GetConnectivity().GetUnconnectedCount(False)


class Index:
    """Track ends, vias, pads and zones by net, built once per pass."""

    def __init__(self, board):
        self.board = board
        self.ends = {}
        self.vias = {}
        self.pads = {}
        self.zones = {}
        self.segs = {}                  # (layer, net) -> tracks, for T-junctions on a segment's middle
        for t in board.GetTracks():
            if not live(t):
                continue
            net = t.GetNetname()
            if t.GetClass() == "PCB_VIA":
                self.vias.setdefault(net, []).append(t)
            else:
                self.segs.setdefault((t.GetLayer(), net), []).append(t)
                for p in (t.GetStart(), t.GetEnd()):
                    self.ends.setdefault((key(p), t.GetLayer(), net), []).append(t)
        for fp in board.GetFootprints():
            for p in fp.Pads():
                self.pads.setdefault(p.GetNetname(), []).append(p)
        for z in board.Zones():
            self.zones.setdefault(z.GetNetname(), []).append(z)

    def others(self, pt, layer, net, skip):
        """anything of `net` on `layer` touching pt, other than the items in skip"""
        # by UUID: KiCad items compare equal by geometry (a duplicate would count as skipped), and every
        # GetTracks() returns new wrappers, so `is` fails between two listings of the same item
        skip = {uid(s) for s in skip}
        if any(uid(t) not in skip for t in self.ends.get((key(pt), layer, net), ())):
            return True
        # a track ending on the middle of another (a T-junction, common in autorouter output); strictly
        # inside its copper: a stub whose free end lies exactly on the edge of the next segment's end (a
        # 0.05 mm jog at half a 0.10 mm width) touches nothing but that segment
        for t in self.segs.get((layer, net), ()):
            if uid(t) in skip:
                continue
            if seg_dist(t, pt) < t.GetWidth() / 2:
                return True
        for v in self.vias.get(net, ()):
            if uid(v) not in skip and v.IsOnLayer(layer) and (v.GetPosition() - pt).EuclideanNorm() <= v.GetWidth(layer) / 2:
                return True
        for p in self.pads.get(net, ()):
            if p.IsOnLayer(layer) and p.HitTest(pt):
                return True
        for z in self.zones.get(net, ()):
            if z.IsOnLayer(layer) and z.HitTestFilledArea(layer, pt):
                return True
        return False


def apply_checked(board, base, changes):
    """changes: [(do, undo)]. Applies them, keeps the largest set that does not raise the unconnected count
    (bisecting a failing batch). Returns the number kept."""
    if not changes:
        return 0
    for do, _ in changes:
        do()
    if unconnected(board) <= base:
        return len(changes)
    for _, undo in reversed(changes):
        undo()
    if len(changes) == 1:
        return 0
    h = len(changes) // 2
    return apply_checked(board, base, changes[:h]) + apply_checked(board, base, changes[h:])


def merge_pass(board, base):
    ix, used, changes = Index(board), set(), []
    for (k, layer, net), ts in ix.ends.items():
        if len(ts) != 2:
            continue
        a, b = ts
        if (uid(a) == uid(b) or a.IsLocked() or b.IsLocked() or uid(a) in used or uid(b) in used
                or a.GetWidth() != b.GetWidth()):
            continue
        pt = a.GetStart() if key(a.GetStart()) == k else a.GetEnd()
        if ix.others(pt, layer, net, skip=(a, b)):
            continue
        a0 = a.GetEnd() if key(a.GetStart()) == k else a.GetStart()
        b0 = b.GetEnd() if key(b.GetStart()) == k else b.GetStart()
        cross = (pt.x - a0.x) * (b0.y - a0.y) - (pt.y - a0.y) * (b0.x - a0.x)
        if abs(cross) > TOL * max((b0 - a0).EuclideanNorm(), 1):
            continue
        used |= {uid(a), uid(b)}
        sa, ea = pcbnew.VECTOR2I(a.GetStart()), pcbnew.VECTOR2I(a.GetEnd())

        def do(a=a, b=b, a0=a0, b0=b0):
            a.SetStart(a0)
            a.SetEnd(b0)
            detach(b)

        def undo(a=a, b=b, sa=sa, ea=ea):
            a.SetStart(sa)
            a.SetEnd(ea)
            attach(b)
        changes.append((do, undo))
    return apply_checked(board, base, changes)


def stub_pass(board, base):
    """dangling tracks, peeled back until nothing dangles (a dead branch goes whole in one pass, not one segment
    per round), and tracks covered by another"""
    ix = Index(board)
    gone = {}                           # uid -> track, removed so far in this pass
    work = [t for t in tracks(board) if not t.IsLocked()]
    while work:                         # a removal puts the other unlocked tracks of its net and layer back
        t = work.pop()
        if uid(t) in gone:
            continue
        skip = list(gone.values()) + [t]
        # never strand locked copper: a track that a locked track ends on stays (taking it away left the locked
        # pieces of a person's route dangling)
        if any(o.IsLocked() for p in (t.GetStart(), t.GetEnd())
               for o in ix.ends.get((key(p), t.GetLayer(), t.GetNetname()), ())):
            continue
        if (any(not ix.others(p, t.GetLayer(), t.GetNetname(), skip=skip) for p in (t.GetStart(), t.GetEnd()))
                or covered(ix, t, gone)):
            gone[uid(t)] = t
            work += [o for o in ix.segs.get((t.GetLayer(), t.GetNetname()), ())
                     if not o.IsLocked() and uid(o) not in gone]
    changes = [(lambda t=t: detach(t), lambda t=t: attach(t)) for t in gone.values()]
    return apply_checked(board, base, changes)


def covered(ix, t, gone):
    """t lies wholly on another track of its net and layer, at least as wide (a duplicate, or an overlap a router
    left behind). Of two exact duplicates only the first found goes."""
    for o in ix.segs.get((t.GetLayer(), t.GetNetname()), ()):
        if uid(o) == uid(t) or uid(o) in gone or o.GetWidth() < t.GetWidth():
            continue
        if all(seg_dist(o, p) <= TOL for p in (t.GetStart(), t.GetEnd())):
            return True
    return False


def net_complete(ix, net):
    """every pad of the net joined by its copper (tracks, vias, zones), joints as KiCad counts them"""
    pads = ix.pads.get(net, [])
    segs = [t for (L, n), ts in ix.segs.items() if n == net for t in ts]
    vs = ix.vias.get(net, [])
    zs = ix.zones.get(net, [])
    items = [("p", p) for p in pads] + [("t", t) for t in segs] + [("v", v) for v in vs] + [("z", z) for z in zs]
    par = list(range(len(items)))

    def find(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    def anchors(kind, it):
        if kind == "t":
            return [(it.GetLayer(), it.GetStart()), (it.GetLayer(), it.GetEnd())]
        if kind == "v":
            return [(L, it.GetPosition()) for L in it.GetLayerSet().CuStack()]
        if kind == "p":
            return [(L, it.GetPosition()) for L in it.GetLayerSet().CuStack()]
        return []

    def touches(kind, it, layer, pt):
        if not it.IsOnLayer(layer):
            return False
        if kind == "t":
            return it.GetLayer() == layer and seg_dist(it, pt) < it.GetWidth() / 2
        if kind == "v":
            return (it.GetPosition() - pt).EuclideanNorm() <= it.GetWidth(layer) / 2
        if kind == "p":
            return it.HitTest(pt)
        return it.HitTestFilledArea(layer, pt)
    for i, (ki, a) in enumerate(items):
        for layer, pt in anchors(ki, a):
            for j, (kj, c) in enumerate(items):
                if j != i and find(i) != find(j) and touches(kj, c, layer, pt):
                    par[find(i)] = find(j)
    return len({find(i) for i, (k, _) in enumerate(items) if k == "p"}) <= 1


def via_pass(board, base):
    ix, changes = Index(board), []
    complete = {}
    for v in vias(board):
        if v.IsLocked():
            continue
        net, pt = v.GetNetname(), v.GetPosition()
        layers = set()
        # a track joins the via where it reaches the via's pad, not only at its exact centre: routers end
        # tracks off-centre (a via in a passive's pad, a track ending 0.03 mm short)
        for layer in v.GetLayerSet().CuStack():
            r = v.GetWidth(layer) / 2
            for t in ix.segs.get((layer, net), ()):
                if seg_dist(t, pt) <= r + t.GetWidth() / 2:
                    layers.add(layer)
                    break
        for p in ix.pads.get(net, ()):
            if p.HitTest(pt):
                layers |= set(p.GetLayerSet().CuStack())
        zl = {l for z in ix.zones.get(net, ()) for l in z.GetLayerSet().CuStack() if z.HitTestFilledArea(l, pt)}
        if len(layers) == 1 and not (zl - layers):
            # a via on a net not yet fully routed may be its fan-out waiting for a route (a via in a ball pad, a
            # dog-bone): it serves one layer only until the route arrives. Removing such vias (it did: 186 on one
            # board) passes the connectivity check, the net being open before and after
            if net not in complete:
                complete[net] = net_complete(ix, net)
            if complete[net]:
                changes.append((lambda v=v: detach(v), lambda v=v: attach(v)))
    return apply_checked(board, base, changes)


def review_items(board):
    """(kind, net, layer, x, y, detail) for the person"""
    out = []
    ix = Index(board)
    for t in tracks(board):
        if t.GetLength() < pcbnew.FromMM(0.05):
            c = t.GetStart()
            out.append(("short jog", t.GetNetname(), board.GetLayerName(t.GetLayer()), mm(c.x), mm(c.y),
                        "%.3f mm" % mm(t.GetLength())))
    for (k, layer, net), ts in ix.ends.items():
        if len(ts) != 2 or ts[0] is ts[1]:
            continue
        a, b = ts
        pa = a.GetStart() if key(a.GetStart()) == k else a.GetEnd()
        ao = a.GetEnd() if key(a.GetStart()) == k else a.GetStart()
        bo = b.GetEnd() if key(b.GetStart()) == k else b.GetStart()
        v1, v2 = (ao.x - pa.x, ao.y - pa.y), (bo.x - pa.x, bo.y - pa.y)
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if not n1 or not n2:
            continue
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))))
        if ang < 89.5:
            out.append(("acute angle", net, board.GetLayerName(layer), mm(pa.x), mm(pa.y), "%.0f deg" % ang))
        elif ang < 90.5:
            out.append(("right angle", net, board.GetLayerName(layer), mm(pa.x), mm(pa.y), "90 deg"))
    for net, vs in ix.vias.items():
        npads = len(ix.pads.get(net, ()))
        conns = max(npads - 1, 1)
        if 2 <= npads <= 12 and len(vs) > 2 * conns:
            out.append(("many vias", net, "", 0.0, 0.0, "%d vias for %d connection(s)" % (len(vs), conns)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("-o", "--out")
    ap.add_argument("--report")
    a = ap.parse_args()
    src = os.path.abspath(a.board)
    out = os.path.abspath(a.out or src.replace(".kicad_pcb", "_clean.kicad_pcb"))
    if out == src:
        sys.exit("refusing to overwrite the input board")
    board = pcbnew.LoadBoard(src)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    base = unconnected(board)
    t0, v0 = len(tracks(board)), len(vias(board))
    merged = stubs = single = 0
    for rnd in range(1, 21):            # each round can expose more; 20 is far beyond what boards need
        m = merge_pass(board, base)
        s = stub_pass(board, base)
        v = via_pass(board, base)
        merged, stubs, single = merged + m, stubs + s, single + v
        print("round %d: merged %d, stubs %d, single-layer vias %d" % (rnd, m, s, v), flush=True)
        if not (m or s or v):
            break
    after = unconnected(board)
    t1, v1 = len(tracks(board)), len(vias(board))
    gone = [t for t in board.GetTracks() if uid(t) in DETACHED]     # fresh wrappers, deleted once each
    for t in gone:
        board.Delete(t)
    board.Save(out)
    # the stored zone fill still has the clearance holes of the deleted vias: refill, then save again
    board = pcbnew.LoadBoard(out)
    DETACHED.clear()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.Save(out)
    check = unconnected(board)
    items = review_items(board)
    lines = ["# Routing cleanup: %s" % os.path.basename(src), "",
             "Automatic (unlocked copper only, connectivity checked): %d collinear segments merged, %d dangling "
             "stubs removed, %d single-layer vias removed. Tracks %d -> %d, vias %d -> %d; unconnected items "
             "%d -> %d (reloaded: %d)." % (merged, stubs, single, t0, t1, v0, v1, base, after, check),
             "", "Result: %s (the input board is unchanged)." % os.path.basename(out), "",
             "## For review by hand", ""]
    counts = {}
    for it in items:
        counts[it[0]] = counts.get(it[0], 0) + 1
    lines += ["| item | count |", "|---|---|"] + ["| %s | %d |" % kv for kv in sorted(counts.items())]
    lines += ["", "| item | net | layer | x mm | y mm | detail |", "|---|---|---|---|---|---|"]
    for k, net, layer, x, y, det in sorted(items, key=lambda i: (i[0], i[1])):
        lines.append("| %s | %s | %s | %.2f | %.2f | %s |" % (k, net, layer, x, y, det))
    rep = a.report or out.replace(".kicad_pcb", "_cleanup.md")
    with open(rep, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(lines[2])
    print("review items: %s -> %s" % (counts, rep))
    if check > base:
        sys.exit("WARNING: the saved board has %d more unconnected items than the input; do not use it"
                 % (check - base))


if __name__ == "__main__":
    main()
