"""Routing flow: add length to routed nets with serpentines (trombone bumps), for skew matching.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/length_tune.py BOARD.kicad_pcb --add NET=MM [--add NET=MM ...]
        [-o OUT.kicad_pcb] [--gap 0.3] [--hmax 1.0] [--clearance 0.10] [--hole-clearance 0.25]
        [--avoid U1,U2] [--layers In2.Cu,In4.Cu]

For each net, the straight tracks of the net (longest first; on --layers if given) are tried in turn; no bump
goes inside the courtyards of the --avoid footprints (BGA fields leave no room there). On a track a row of one-sided bumps
is laid on either side, its height solved so the net gains the asked length (to 0.01 mm), the row slid along
the track until no new segment comes nearer than --clearance to copper of another net (tracks, vias, pads,
zones on that layer) or nearer than --hole-clearance to a drilled hole. The first fit replaces the track.
A net that fits on no single track is split over several, longest first.

Geometry: legs --gap apart centre to centre (default 0.3 mm, three track widths of 0.10 mm: the usual rule
against a serpentine coupling to itself), corners mitred at 45 degrees, bump height at most --hmax.

Locked tracks are touched only with --locked (critical routes locked in routing step 1 are tuned as part of
that step); the new segments keep the lock. The input board is never overwritten (default output <board>_tuned.kicad_pcb).
Prints per net the length asked and added; the person checks the result in the DRC and the length report.
"""
import argparse
import math
import os
import sys

import pcbnew

MM = pcbnew.FromMM


def mm(v):
    return pcbnew.ToMM(v)


def vec(x, y):
    return pcbnew.VECTOR2I(int(round(x)), int(round(y)))


def bump_path(a, u, n, s, h, k, c):
    """points of k one-sided bumps from a along unit u, out along unit n by h, legs s apart, corners mitred c"""
    pts = [a]
    p = a
    for _ in range(k):
        # up: corner in, rise, corner out; across s; down; across s
        for (dx, dy) in ((u[0] * c + n[0] * c, u[1] * c + n[1] * c),
                         (n[0] * (h - 2 * c), n[1] * (h - 2 * c)),
                         (u[0] * c + n[0] * c, u[1] * c + n[1] * c),
                         (u[0] * (s - 2 * c), u[1] * (s - 2 * c)),
                         (u[0] * c - n[0] * c, u[1] * c - n[1] * c),
                         (-n[0] * (h - 2 * c), -n[1] * (h - 2 * c)),
                         (u[0] * c - n[0] * c, u[1] * c - n[1] * c),
                         (u[0] * (s - 2 * c), u[1] * (s - 2 * c))):
            p = (p[0] + dx, p[1] + dy)
            pts.append(p)
    return pts


def path_len(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


class Obstacles:
    def __init__(self, board, layer, net, clearance, hole_clearance):
        self.items = []             # (bbox, shape, clearance, uuid): other nets, and the net's own tracks (a bump
        #                             must not run into another part of its own route)
        for t in board.GetTracks():
            if t.IsOnLayer(layer):
                own = t.GetNetCode() == net
                if not own or t.GetClass() == "PCB_TRACK":
                    self.items.append((t.GetBoundingBox(), t.GetEffectiveShape(layer), clearance,
                                       t.m_Uuid.AsString() if own else None))
            if t.GetClass() == "PCB_VIA":
                self.items.append((t.GetBoundingBox(), t.GetEffectiveHoleShape(), hole_clearance, None))
        for fp in board.GetFootprints():
            for p in fp.Pads():
                if p.IsOnLayer(layer) and p.GetNetCode() != net:
                    self.items.append((p.GetBoundingBox(), p.GetEffectiveShape(layer), clearance, None))
                if p.HasHole():
                    self.items.append((p.GetBoundingBox(), p.GetEffectiveHoleShape(), hole_clearance, None))
        for z in board.Zones():
            if z.IsOnLayer(layer) and (z.GetIsRuleArea() or z.GetNetCode() != net):
                self.items.append((z.GetBoundingBox(), z.GetEffectiveShape(layer), 0 if z.GetIsRuleArea() else clearance,
                                   None))

    def free(self, a, b, width, skip, boxes=()):
        seg = pcbnew.SHAPE_SEGMENT(a, b, width)
        lo_x, hi_x, lo_y, hi_y = min(a.x, b.x), max(a.x, b.x), min(a.y, b.y), max(a.y, b.y)
        for bb in boxes:
            if not (bb.GetRight() < lo_x or bb.GetLeft() > hi_x or bb.GetBottom() < lo_y or bb.GetTop() > hi_y):
                return False
        pad = width + MM(1)
        for bb, shape, clr, own in self.items:
            if own == skip and own is not None:
                continue
            if (bb.GetRight() < lo_x - pad or bb.GetLeft() > hi_x + pad or bb.GetBottom() < lo_y - pad
                    or bb.GetTop() > hi_y + pad):
                continue
            if shape.Collide(seg, clr):
                return False
        return True


def try_track(board, t, add, args, boxes, obstacles_by_layer):
    """lay bumps on t adding `add` (nm); returns the length added (nm) or 0"""
    a, b = t.GetStart(), t.GetEnd()
    S = math.hypot(b.x - a.x, b.y - a.y)
    w = t.GetWidth()
    s, c = MM(args.gap), MM(min(args.gap / 4, 0.05))
    margin = MM(args.margin)
    room = S - 2 * margin
    if room < 2 * s:
        return 0
    u = ((b.x - a.x) / S, (b.y - a.y) / S)
    kmax = int(room // (2 * s))
    hmax, hmin = MM(args.hmax), 2 * c + w
    layer = t.GetLayer()
    if layer not in obstacles_by_layer:
        obstacles_by_layer[layer] = {}
    obs = obstacles_by_layer[layer].get(t.GetNetCode())
    if obs is None:
        obs = obstacles_by_layer[layer][t.GetNetCode()] = Obstacles(board, layer, t.GetNetCode(), MM(args.clearance),
                                                                     MM(args.hole_clearance))
    for k in range(1, kmax + 1):
        # bumps add 2(h - 2c) + 4c*sqrt2 - 4c per bump over the straight run of 2s; solve h
        per = add / k
        h = (per - 4 * c * math.sqrt(2) + 4 * c) / 2 + 2 * c
        if h > hmax:
            continue
        if h < hmin:
            break
        span = 2 * s * k
        steps = max(1, int((room - span) // MM(0.1)))
        for side in (1, -1):
            n = (-u[1] * side, u[0] * side)
            for i in range(steps + 1):
                # from the middle outwards
                off = (room - span) / 2 + ((i + 1) // 2) * MM(0.1) * (1 if i % 2 else -1)
                if off < 0 or off > room - span:
                    continue
                start = (a.x + u[0] * (margin + off), a.y + u[1] * (margin + off))
                pts = bump_path(start, u, n, s, h, k, c)
                vs = [vec(*p) for p in pts]
                me = t.m_Uuid.AsString()
                if all(obs.free(p, q, w, me, boxes) for p, q in zip(vs, vs[1:])):
                    added = path_len(pts) - span
                    lay(board, t, a, b, vs)
                    return added
    return 0


def lay(board, t, a, b, vs):
    """replace t by a -> vs[0], the bumps, vs[-1] -> b"""
    chain = [a] + vs + [b]
    for p, q in zip(chain, chain[1:]):
        if p.x == q.x and p.y == q.y:
            continue
        n = pcbnew.PCB_TRACK(board)
        n.SetStart(p)
        n.SetEnd(q)
        n.SetWidth(t.GetWidth())
        n.SetLayer(t.GetLayer())
        n.SetNetCode(t.GetNetCode())
        n.SetLocked(t.IsLocked())
        board.Add(n)
    t.SetEnd(t.GetStart())          # zero length; deleted after the run (Remove() breaks the board object)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("--add", action="append", default=[], help="NET=MM: length to add to the net")
    ap.add_argument("-o", "--out")
    ap.add_argument("--gap", type=float, default=0.3, help="leg pitch, centre to centre, mm")
    ap.add_argument("--hmax", type=float, default=1.0, help="largest bump height, mm")
    ap.add_argument("--margin", type=float, default=0.3, help="kept straight at each end of a track, mm")
    ap.add_argument("--clearance", type=float, default=0.10)
    ap.add_argument("--hole-clearance", type=float, default=0.25)
    ap.add_argument("--avoid", default="", help="footprints (comma separated) whose courtyards get no bumps")
    ap.add_argument("--locked", action="store_true", help="tune locked tracks too")
    ap.add_argument("--layers", default="", help="layers (comma separated KiCad or user names) to tune on")
    a = ap.parse_args()
    src = os.path.abspath(a.board)
    out = os.path.abspath(a.out or src.replace(".kicad_pcb", "_tuned.kicad_pcb"))
    if out == src:
        sys.exit("refusing to overwrite the input board")
    board = pcbnew.LoadBoard(src)
    boxes = []
    for ref in filter(None, a.avoid.split(",")):
        fp = board.FindFootprintByReference(ref)
        if fp:
            boxes.append(fp.GetCourtyard(pcbnew.F_CrtYd if not fp.IsFlipped() else pcbnew.B_CrtYd).BBox())
    layers = {board.GetLayerID(L) for L in filter(None, a.layers.split(","))}
    obstacles = {}
    worst = 0.0
    for spec in a.add:
        name, val = spec.rsplit("=", 1)
        want = MM(float(val))
        net = board.FindNet(name)
        if not net:
            print("%-28s no such net" % name)
            continue
        cands = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetNetCode() == net.GetNetCode()
                 and (a.locked or not t.IsLocked()) and (not layers or t.GetLayer() in layers)]
        cands.sort(key=lambda t: -t.GetLength())
        left = want
        for t in cands:
            if left < MM(0.01):
                break
            got = try_track(board, t, left, a, boxes, obstacles)
            if not got:
                # split: as much as this track takes, in steps of a quarter
                for frac in (0.75, 0.5, 0.25):
                    got = try_track(board, t, left * frac, a, boxes, obstacles)
                    if got:
                        break
            if got:
                left -= got
                obstacles.clear()           # new copper of this net: other nets' obstacle sets are stale
        print("%-28s asked %6.2f mm, added %6.2f mm%s" % (name, mm(want), mm(want - left),
                                                        "" if left < MM(0.01) else "  SHORT by %.2f" % mm(left)))
        worst = max(worst, mm(left))
    for t in [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetLength() == 0]:
        board.Delete(t)
    board.Save(out)
    print("written", out)
    return 1 if worst >= 0.01 else 0


if __name__ == "__main__":
    sys.exit(main())
