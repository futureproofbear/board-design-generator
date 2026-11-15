"""Where can a via of a net go near a point, and what is in the way where it cannot.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/via_site.py BOARD NET X,Y [options]

Without --search, lists what blocks a via of NET centred at (X, Y), one line per blocker and layer:

    pad      a pad of another net (another part's pad: a placement problem, or the pin's own part)
    hole     a drilled hole closer than the hole-to-hole limit
    fixed    a locked track or via of another net (a person's or a critical route)
    movable  an unlocked track or via of another net (a rip-up problem)
    edge     the board outline or a cut-out closer than the edge clearance
    pour     a filled zone of another net (not a blocker: it refills around the via, but check that the
             pour stays in one piece, knowledge/routing_completion.md)

With --search R, tries every site on a grid within R mm and prints the nearest clear sites, then the
nearest sites blocked by movable copper only, with what would have to move. Copper of NET itself never
blocks. Coordinates in mm, board frame; NET is the full net name or its last path element.

Options (defaults are a 0.35/0.15 mm via on a 0.1 mm clearance board):
    --d MM          via pad diameter (0.35)
    --drill MM      via drill (0.15)
    --clr MM        copper clearance (0.1)
    --hole-clr MM   hole-to-hole clearance, edge to edge (0.25)
    --edge MM       copper-to-edge clearance (0.3)
    --search MM     search radius (none: report the one site)
    --step MM       search grid (0.05)
    --top N         sites to print per class (8)
"""
import argparse
import math
import sys

import pcbnew

F, MM = pcbnew.FromMM, pcbnew.ToMM


def short(n):
    return str(n).split("/")[-1]


def collect(board, net, x, y, reach):
    """Every item within reach of (x, y) that can block a via, as (kind, label, shapes by layer, hole)."""
    win = pcbnew.BOX2I(pcbnew.VECTOR2I(F(x - reach), F(y - reach)), pcbnew.VECTOR2I(F(2 * reach), F(2 * reach)))
    cu = list(board.GetEnabledLayers().CuStack())
    items = []
    for t in board.GetTracks():
        if not t.GetBoundingBox().Intersects(win):
            continue
        own = short(t.GetNetname()) == net or t.GetNetname() == net
        kind = "fixed" if t.IsLocked() else "movable"
        p = t.GetPosition()
        if t.GetClass() == "PCB_VIA":
            label = "via %s (%.3f,%.3f)" % (short(t.GetNetname()), MM(p.x), MM(p.y))
            shapes = [] if own else [(l, t.GetEffectiveShape(l)) for l in cu if t.IsOnLayer(l)]
            items.append((kind, label, shapes, (p, t.GetDrillValue() / 2)))
        elif not own:
            s, e = t.GetStart(), t.GetEnd()
            label = "track %s %s (%.3f,%.3f)-(%.3f,%.3f)" % (short(t.GetNetname()), t.GetLayerName(),
                                                             MM(s.x), MM(s.y), MM(e.x), MM(e.y))
            items.append((kind, label, [(t.GetLayer(), t.GetEffectiveShape(t.GetLayer()))], None))
    for f in board.GetFootprints():
        for p in f.Pads():
            if not p.GetBoundingBox().Intersects(win):
                continue
            own = short(p.GetNetname()) == net or p.GetNetname() == net
            label = "pad %s.%s %s" % (f.GetReference(), p.GetNumber(), short(p.GetNetname()) or "(no net)")
            shapes = [] if own else [(l, p.GetEffectiveShape(l)) for l in cu if p.IsOnLayer(l) and p.FlashLayer(l)]
            d = p.GetDrillSize()
            hole = (p.GetPosition(), max(d.x, d.y) / 2) if d.x else None
            items.append(("pad", label, shapes, hole))
    edges = [s.GetEffectiveShape(pcbnew.Edge_Cuts) for s in board.GetDrawings()
             if s.GetLayer() == pcbnew.Edge_Cuts and s.GetBoundingBox().Intersects(win)]
    for f in board.GetFootprints():
        edges += [g.GetEffectiveShape(pcbnew.Edge_Cuts) for g in f.GraphicalItems()
                  if g.GetLayer() == pcbnew.Edge_Cuts and g.GetBoundingBox().Intersects(win)]
    pours = [z for z in board.Zones() if not z.GetIsRuleArea()
             and short(z.GetNetname()) != net and z.GetNetname() != net and z.GetBoundingBox().Intersects(win)]
    return items, edges, pours


def blockers(board, items, edges, pours, x, y, a):
    c = pcbnew.VECTOR2I(F(x), F(y))
    pad = pcbnew.SHAPE_CIRCLE(c, F(a.d / 2))
    out = []
    for kind, label, shapes, hole in items:
        hit = [board.GetLayerName(l) for l, s in shapes if s.Collide(pad, F(a.clr))]
        if hit:
            out.append((kind, label, ",".join(hit)))
        if hole and math.dist((x, y), (MM(hole[0].x), MM(hole[0].y))) - MM(hole[1]) - a.drill / 2 < a.hole_clr:
            out.append(("hole", label, ""))
    if any(e.Collide(pad, F(a.edge)) for e in edges):
        out.append(("edge", "board edge", ""))
    for z in pours:
        lay = [board.GetLayerName(l) for l in z.GetLayerSet().CuStack() if z.HitTestFilledArea(l, c)]
        if lay:
            out.append(("pour", "zone %s" % short(z.GetNetname()), ",".join(lay)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("net")
    ap.add_argument("xy")
    ap.add_argument("--d", type=float, default=0.35)
    ap.add_argument("--drill", type=float, default=0.15)
    ap.add_argument("--clr", type=float, default=0.1)
    ap.add_argument("--hole-clr", type=float, default=0.25)
    ap.add_argument("--edge", type=float, default=0.3)
    ap.add_argument("--search", type=float, default=0.0)
    ap.add_argument("--step", type=float, default=0.05)
    ap.add_argument("--top", type=int, default=8)
    a = ap.parse_args()
    board = pcbnew.LoadBoard(a.board)
    x, y = map(float, a.xy.split(","))
    if not any(short(n) == a.net or str(n) == a.net for n in board.GetNetsByName().keys()):
        sys.exit("no net %r on the board" % a.net)
    items, edges, pours = collect(board, a.net, x, y, a.search + a.d + 2.0)

    if not a.search:
        found = blockers(board, items, edges, pours, x, y, a)
        for kind, label, lay in found:
            print("%-8s %s %s" % (kind, label, lay))
        hard = [b for b in found if b[0] != "pour"]
        print("clear" if not hard else "blocked: " + ", ".join(sorted({b[0] for b in hard})))
        return

    clear, movable, other = [], [], 0
    n = int(a.search / a.step)
    for j in range(-n, n + 1):
        for i in range(-n, n + 1):
            r = math.hypot(i, j) * a.step
            if r > a.search:
                continue
            px, py = round(x + i * a.step, 4), round(y + j * a.step, 4)
            found = blockers(board, items, edges, [], px, py, a)   # pours refill: not checked per site
            if not found:
                clear.append((r, px, py))
            elif all(b[0] == "movable" for b in found):
                movable.append((len({b[1] for b in found}), r, px, py, sorted({b[1] for b in found})))
            else:
                other += 1
    clear.sort()
    movable.sort()
    print("clear sites: %d, blocked by movable copper only: %d, blocked by pads, holes, fixed copper or edge: %d"
          % (len(clear), len(movable), other))
    for r, px, py in clear[:a.top]:
        print("clear   %.3f,%.3f  %.2f mm" % (px, py, r))
    for k, r, px, py, labels in movable[:a.top]:
        print("movable %.3f,%.3f  %.2f mm  take up %d: %s" % (px, py, r, k, "; ".join(labels)))


if __name__ == "__main__":
    main()
