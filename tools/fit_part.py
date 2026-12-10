"""Where a part fits in a window, on either side, with each pad clear of copper of other nets.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/fit_part.py BOARD --ref REF --side F|B --win x0,y0,x1,y1 [options]
    "<KiCad install>/bin/python.exe" tools/fit_part.py BOARD --fp LIB:NAME --libdir DIR --nets 1=NETA,2=NETB ...

--ref tries a part already on the board somewhere else (its pads keep their nets; its own pads and
courtyard are not obstacles). --fp tries a library footprint, with pad nets from --nets (pads not listed
have no net and may touch nothing). Nothing is saved; move the part afterwards with tools/board_edit.py
(`move`, or `flip` for the other side).

A site fits when the courtyard, grown by --crt, meets no other courtyard on that side; every pad is clear
of the copper of every other net on each of its layers by --clr (tracks, vias, pads; zones refill and are
ignored), of every hole by --hole-clr, and of the board edge by --edge. The net check is per pad: a pad
may touch copper of its own net only. A check per part (any of the part's nets on any of its pads)
offered a site that put a signal pad on a supply bus of the same part, on a private design.

Options: --rot 0,90,180,270 (orientations to try), --step 0.1, --clr 0.1, --hole-clr 0.25, --edge 0.3,
--crt 0.05, --top 12. Prints the fits nearest the window centre: x, y, rotation, distance.
"""
import argparse
import os

import pcbnew

F, MM = pcbnew.FromMM, pcbnew.ToMM


def short(n):
    return str(n).split("/")[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("--ref")
    ap.add_argument("--fp")
    ap.add_argument("--libdir", default=os.environ.get("KICAD10_FOOTPRINT_DIR", ""))
    ap.add_argument("--nets", default="", help="pad=net,... for --fp")
    ap.add_argument("--side", choices="FB", required=True)
    ap.add_argument("--win", required=True)
    ap.add_argument("--rot", default="0,90,180,270")
    ap.add_argument("--step", type=float, default=0.1)
    ap.add_argument("--clr", type=float, default=0.1)
    ap.add_argument("--hole-clr", type=float, default=0.25)
    ap.add_argument("--edge", type=float, default=0.3)
    ap.add_argument("--crt", type=float, default=0.05)
    ap.add_argument("--top", type=int, default=12)
    a = ap.parse_args()
    if bool(a.ref) == bool(a.fp):
        raise SystemExit("give one of --ref or --fp")
    board = pcbnew.LoadBoard(a.board)
    x0, y0, x1, y1 = map(float, a.win.split(","))
    win = pcbnew.BOX2I(pcbnew.VECTOR2I(F(x0 - 3), F(y0 - 3)), pcbnew.VECTOR2I(F(x1 - x0 + 6), F(y1 - y0 + 6)))
    cyl = pcbnew.F_CrtYd if a.side == "F" else pcbnew.B_CrtYd
    cu = list(board.GetEnabledLayers().CuStack())

    if a.ref:
        fp = next((f for f in board.GetFootprints() if f.GetReference() == a.ref), None)
        if fp is None:
            raise SystemExit("no footprint %s" % a.ref)
    else:
        lib, name = a.fp.split(":")
        fp = pcbnew.FootprintLoad(os.path.join(a.libdir, lib + ".pretty"), name)
        if fp is None:
            raise SystemExit("footprint %s not found under %r (--libdir)" % (a.fp, a.libdir))
        want = dict(kv.split("=", 1) for kv in a.nets.split(",") if kv)
        for p in fp.Pads():
            if p.GetNumber() in want:
                net = board.FindNet(want[p.GetNumber()]) or next(
                    (board.FindNet(n) for n in board.GetNetsByName().keys() if short(n) == want[p.GetNumber()]), None)
                if net is None:
                    raise SystemExit("no net %s" % want[p.GetNumber()])
                p.SetNet(net)

    # obstacles: (net, layer, shape); holes; other courtyards on the side; the edge
    cop, holes, crt = [], [], []
    for t in board.GetTracks():
        if not t.GetBoundingBox().Intersects(win):
            continue
        if t.GetClass() == "PCB_VIA":
            cop += [(t.GetNetname(), l, t.GetEffectiveShape(l)) for l in cu if t.IsOnLayer(l)]
            holes.append(pcbnew.SHAPE_CIRCLE(t.GetPosition(), int(t.GetDrillValue() / 2)))
        else:
            cop.append((t.GetNetname(), t.GetLayer(), t.GetEffectiveShape(t.GetLayer())))
    for f in board.GetFootprints():
        if a.ref and f.GetReference() == a.ref:
            continue
        c = f.GetCourtyard(cyl)
        if c.OutlineCount() and c.BBox().Intersects(win):
            crt.append(c.BBox())
        for p in f.Pads():
            if not p.GetBoundingBox().Intersects(win):
                continue
            d = p.GetDrillSize()
            if d.x:
                holes.append(pcbnew.SHAPE_CIRCLE(p.GetPosition(), int(max(d.x, d.y) / 2)))
            cop += [(p.GetNetname(), l, p.GetEffectiveShape(l)) for l in cu if p.IsOnLayer(l) and p.FlashLayer(l)]
    edges = [s.GetEffectiveShape(pcbnew.Edge_Cuts) for s in board.GetDrawings() if s.GetLayer() == pcbnew.Edge_Cuts]

    if not a.ref:
        board.Add(fp)                   # flipping needs a parent board; nothing is saved
    if fp.IsFlipped() != (a.side == "B"):
        flip = pcbnew.FLIP_DIRECTION_TOP_BOTTOM if hasattr(pcbnew, "FLIP_DIRECTION_TOP_BOTTOM") else False
        fp.Flip(fp.GetPosition(), flip)

    out = []
    nx, ny = int(round((x1 - x0) / a.step)) + 1, int(round((y1 - y0) / a.step)) + 1
    for r in map(float, a.rot.split(",")):
        fp.SetOrientationDegrees(r)
        for j in range(ny):
            for i in range(nx):
                X, Y = x0 + i * a.step, y0 + j * a.step
                fp.SetPosition(pcbnew.VECTOR2I(F(X), F(Y)))
                fp.BuildCourtyardCaches()
                mb = fp.GetCourtyard(cyl).BBox()
                mb.Inflate(F(a.crt))
                if any(mb.Intersects(c) for c in crt):
                    continue
                ok = True
                for p in fp.Pads():
                    for l in cu:
                        if not (p.IsOnLayer(l) and p.FlashLayer(l)):
                            continue
                        s = p.GetEffectiveShape(l)
                        own = p.GetNetname()
                        if any(l == ol and (not own or n != own) and s.Collide(o, F(a.clr)) for n, ol, o in cop):
                            ok = False
                            break
                    if ok:
                        s = p.GetEffectiveShape(fp.GetLayer())
                        ok = not any(s.Collide(h, F(a.hole_clr)) for h in holes) and \
                            not any(s.Collide(e, F(a.edge)) for e in edges)
                    if not ok:
                        break
                # the part's own holes (a locating peg's unplated hole has no pad copper) against copper of
                # every layer: a peg hole placed on an inner-layer track passed the pad check on a private design
                for p in fp.Pads() if ok else ():
                    d = p.GetDrillSize()
                    if d.x and ok:
                        h = p.GetEffectiveHoleShape()
                        ok = not any(o.Collide(h, F(a.hole_clr)) for n, l, o in cop
                                     if not (p.GetNetname() and n == p.GetNetname()))
                if ok:
                    d = abs(X - (x0 + x1) / 2) + abs(Y - (y0 + y1) / 2)
                    out.append((round(d, 2), round(X, 3), round(Y, 3), r))
    out.sort()
    print("%d fits" % len(out))
    for d, X, Y, r in out[:a.top]:
        print("%.3f,%.3f rot %g  (%.2f mm from the window centre)" % (X, Y, r, d))


if __name__ == "__main__":
    main()
