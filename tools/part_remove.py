"""Remove footprints, then list the copper that only served them, as board_edit.py operations.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/part_remove.py IN.kicad_pcb OUT.kicad_pcb REF [REF ...]
        [--ops OPS.txt]

OUT is IN without the footprints. The copper left behind is not removed: the tool walks it and prints
`rmtrk` and `rmvia` operations (also to --ops) for tools/board_edit.py, so the cut can be read and
checked before it is made:

    "<KiCad install>/bin/python.exe" tools/board_edit.py OUT.kicad_pcb CUT.kicad_pcb $(cat OPS.txt)

then DRC on CUT against IN: the open count must not rise (knowledge/routing_completion.md).

The walk starts at the removed pads and follows only their nets. A track is taken up when one of its ends
touches nothing of its net any more; a via when one track or none still reaches it and it sits in no fill
of its net. Each take-up frees the next piece of the chain. "Touches" is KiCad's rule, not an end-point
match: a track end joins a fill of its net it lies in, a via where it reaches the via's pad, a pad where it
lies in the pad's box on that layer, and another track of its net where the round ends overlap (distance
to the other segment under the sum of the half widths), unless that track is only the next piece of this
one (it touches this track's other end as well). An exact end-point match cut live copper on a private
design, where two ends overlapped 0.095 mm apart.

All board data is read into plain tuples before the footprints are removed: KiCad's Python wrappers of a
board's items are not safe to use after `Remove()` in the same pass (knowledge/kicad_python.md).
"""
import argparse
import math

import pcbnew

MM = pcbnew.ToMM


def seg_dist(q, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((q[0] - ax) * dx + (q[1] - ay) * dy) / L))
    return math.dist(q, (ax + t * dx, ay + t * dy))


def P(v):
    return (MM(v.x), MM(v.y))


def read(board, refs):
    removed, nets = [], set()
    for f in board.GetFootprints():
        if f.GetReference() in refs:
            for p in f.Pads():
                if p.GetNetname():
                    removed.append(P(p.GetPosition()))
                    nets.add(p.GetNetname())
    tracks, vias, pads = [], [], []
    for t in board.GetTracks():
        if t.GetNetname() not in nets:
            continue
        if t.GetClass() == "PCB_VIA":
            p = t.GetPosition()
            in_fill = any(z.GetNetname() == t.GetNetname() and z.HitTestFilledArea(l, p)
                          for z in board.Zones() for l in z.GetLayerSet().CuStack() if t.IsOnLayer(l))
            vias.append((t.GetNetname(), P(p), MM(t.GetWidth(pcbnew.F_Cu)) / 2, in_fill))
        else:
            fill = {P(e) for e in (t.GetStart(), t.GetEnd())
                    if any(z.GetNetname() == t.GetNetname() and z.HitTestFilledArea(t.GetLayer(), e)
                           for z in board.Zones() if z.IsOnLayer(t.GetLayer()))}
            tracks.append((t.GetNetname(), t.GetLayerName(), P(t.GetStart()), P(t.GetEnd()), MM(t.GetWidth()), fill))
    for f in board.GetFootprints():
        if f.GetReference() in refs:
            continue
        for p in f.Pads():
            if p.GetNetname() in nets:
                bb = p.GetBoundingBox()
                pads.append((p.GetNetname(), {board.GetLayerName(l) for l in p.GetLayerSet().CuStack()},
                             MM(bb.GetLeft()), MM(bb.GetRight()), MM(bb.GetTop()), MM(bb.GetBottom())))
    return removed, nets, tracks, vias, pads


def walk(removed, tracks, vias, pads, reach=0.05):
    """The rmtrk/rmvia operations, in take-up order."""
    T, V = list(tracks), list(vias)
    front = list(removed)               # points where copper was taken up; the walk only looks next to them
    near = lambda q: any(math.dist(q, p) < reach + 1.0 for p in front)
    sn = lambda n: n.split("/")[-1]
    ops = []

    def attached(t, q):
        net, lay, _, _, w, fill = t
        if q in fill:                   # the end lies in a fill of its net
            return True
        if any(n == net and lay in ls and x0 - w / 2 <= q[0] <= x1 + w / 2 and y0 - w / 2 <= q[1] <= y1 + w / 2
               for n, ls, x0, x1, y0, y1 in pads):
            return True
        if any(n == net and math.dist(v, q) < r + w / 2 for n, v, r, _ in V):
            return True
        other = t[3] if q == t[2] else t[2]
        for o in T:
            if o is t or o[0] != net or o[1] != lay:
                continue
            # the end lies on the other track, or their round ends overlap: a joint, unless the other track
            # is just the next piece of this one (it touches this track's other end too, as on a short jog
            # whose free end reaches back over its neighbour; KiCad calls that end dangling)
            if seg_dist(q, o[2], o[3]) < (w + o[4]) / 2 and seg_dist(other, o[2], o[3]) >= (w + o[4]) / 2:
                return True
        return False

    changed = True
    while changed:
        changed = False
        for t in list(T):
            for q in (t[2], t[3]):
                if near(q) and not attached(t, q):
                    T.remove(t)
                    front += [t[2], t[3]]
                    ops.append("rmtrk:%s:%s:%g,%g:%g,%g" % (sn(t[0]), t[1], *t[2], *t[3]))
                    changed = True
                    break
        for v in list(V):
            net, q, r, in_fill = v
            if in_fill or not near(q):
                continue
            k = sum(1 for o in T if o[0] == net and (seg_dist(q, o[2], o[3]) < r + o[4] / 2))
            on_pad = any(n == net and x0 <= q[0] <= x1 and y0 <= q[1] <= y1 for n, _, x0, x1, y0, y1 in pads)
            if k <= 1 and not on_pad:
                V.remove(v)
                front.append(q)
                ops.append("rmvia:%s:%g,%g" % (sn(net), *q))
                changed = True
    return ops


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("refs", nargs="+")
    ap.add_argument("--ops", help="also write the operations to this file, one per line")
    a = ap.parse_args()
    refs = set(a.refs)
    board = pcbnew.LoadBoard(a.inp)
    found = {f.GetReference() for f in board.GetFootprints()} & refs
    if found != refs:
        raise SystemExit("not on the board: %s" % ", ".join(sorted(refs - found)))
    removed, nets, tracks, vias, pads = read(board, refs)
    for f in [f for f in board.GetFootprints() if f.GetReference() in refs]:
        board.Remove(f)
    board.Save(a.out)
    print("removed %s; saved %s" % (", ".join(sorted(refs)), a.out))
    ops = walk(removed, tracks, vias, pads)
    print("nets: %s" % ", ".join(sorted(n.split("/")[-1] for n in nets)))
    print("%d operations to take up the copper left behind:" % len(ops))
    for o in ops:
        print(o)
    if a.ops:
        with open(a.ops, "w", encoding="utf-8") as fh:
            fh.write("\n".join(ops) + ("\n" if ops else ""))


if __name__ == "__main__":
    main()
