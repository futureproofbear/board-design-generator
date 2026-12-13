"""Find clear spots for a new via or a moved footprint (KiCad's Python; shapely via --pylib, see _boardgeo.py).
Read-only.

    clear_spot.py BOARD via NET X0 Y0 X1 Y1 TX TY [--n 8] [--inside REF.PAD] [options]
    clear_spot.py BOARD fp  REF X0 Y0 X1 Y1 TX TY [--rot DEG] [--side F|B] [--n 8] [options]
    options: --cu-cl 0.20 --hole-cl 0.35 --hole-hole 0.55 --layers F.Cu,In2.Cu,B.Cu --pylib DIR

Scans a 0.05 mm grid over the box and prints the candidates nearest the target (TX, TY). A candidate must keep
copper --cu-cl from other nets' copper on the signal layers (the plane layers refill round it); every hole
--hole-cl from other nets' copper and --hole-hole from other nets' holes (set them to the fab's rules plus a margin);
a moved footprint's courtyard clear of the other courtyards on its side. DRC still has the last word.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import pcbnew  # noqa: E402
import shapely  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

T, F = pcbnew.ToMM, pcbnew.FromMM
b = pcbnew.LoadBoard(sys.argv[1])
mode, what = sys.argv[2], sys.argv[3]
X0, Y0, X1, Y1, TX, TY = map(float, sys.argv[4:10])


def opt(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


N = int(opt("--n", "8"))
SIG = bg.signal_layers(b, opt("--layers", ""))
CU, HOLE_CU, HOLE_HOLE = float(opt("--cu-cl", "0.20")), float(opt("--hole-cl", "0.35")), float(opt("--hole-hole", "0.55"))


def poly(item, layer):
    ps = pcbnew.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(ps, layer, 0, F(0.005), pcbnew.ERROR_INSIDE)
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        pts = [(T(o.CPoint(k).x), T(o.CPoint(k).y)) for k in range(o.PointCount())]
        if len(pts) >= 3:
            out.append(Polygon(pts).buffer(0))
    return unary_union(out) if out else None


skip_ref = what if mode == "fp" else None
net = what if mode == "via" else None
pad_net = {}
if mode == "fp":
    fp = [f for f in b.GetFootprints() if f.GetReference() == what][0]
    pad_net = {p.GetNumber(): p.GetNetname() for p in fp.Pads()}
win = shapely.box(X0 - 5, Y0 - 5, X1 + 5, Y1 + 5)

cop = {l: [] for l in SIG}          # (net, geometry)
holes = []                          # (net, Point buffered to hole radius)
for t in b.GetTracks():
    pos = t.GetPosition() if t.Type() == pcbnew.PCB_VIA_T else t.GetStart()
    for l in SIG:
        if t.IsOnLayer(l):
            g = poly(t, l)
            if g is not None and g.intersects(win):
                cop[l].append((t.GetNetname(), g))
    if t.Type() == pcbnew.PCB_VIA_T:
        holes.append((t.GetNetname(), Point(T(pos.x), T(pos.y)).buffer(T(t.GetDrillValue()) / 2)))
for f in b.GetFootprints():
    if f.GetReference() == skip_ref:
        continue
    for p in f.Pads():
        for l in SIG:
            if p.IsOnLayer(l):
                g = poly(p, l)
                if g is not None and g.intersects(win):
                    cop[l].append((p.GetNetname(), g))
        if p.GetDrillSize().x > 0:
            holes.append((p.GetNetname(), Point(T(p.GetPosition().x), T(p.GetPosition().y)).buffer(T(p.GetDrillSize().x) / 2)))
for z in b.Zones():
    for l in SIG:
        if z.IsOnLayer(l):
            fl = z.GetFilledPolysList(l)
            for i in range(fl.OutlineCount()):
                o = fl.Outline(i)
                pg = Polygon([(T(o.CPoint(k).x), T(o.CPoint(k).y)) for k in range(o.PointCount())]).buffer(0)
                if pg.intersects(win):
                    cop[l].append((z.GetNetname(), pg))


def clear(shapes, hole_list, nets_of):
    """shapes: {layer: [(net, geom)]}; hole_list: [(net, geom)]"""
    for l, items in shapes.items():
        for n, g in items:
            for on, og in cop[l]:
                if on != n and g.distance(og) < CU:
                    return False
    for n, h in hole_list:
        for l in SIG:
            for on, og in cop[l]:
                if on != n and h.distance(og) < HOLE_CU:
                    return False
        for on, oh in holes:
            if on != n and h.distance(oh) < HOLE_HOLE:
                return False
    return True


res = []
xs = [X0 + 0.05 * i for i in range(int((X1 - X0) / 0.05) + 1)]
ys = [Y0 + 0.05 * i for i in range(int((Y1 - Y0) / 0.05) + 1)]
if mode == "via":
    inside = None
    if "--inside" in sys.argv:
        r, pn = opt("--inside", "").split(".")
        pp = [p for f in b.GetFootprints() if f.GetReference() == r for p in f.Pads() if p.GetNumber() == pn][0]
        inside = poly(pp, pp.GetLayerSet().CuStack()[0])
    for x in xs:
        for y in ys:
            c = Point(x, y)
            if inside is not None and not inside.buffer(-0.3).contains(c):
                continue
            if clear({l: [(net, c.buffer(0.3))] for l in SIG}, [(net, c.buffer(0.15))], None):
                res.append((math.hypot(x - TX, y - TY), x, y))
else:
    rot = float(opt("--rot", str(fp.GetOrientationDegrees())))
    side = opt("--side", "F" if fp.GetLayer() == pcbnew.F_Cu else "B")
    if (side == "F") != (fp.GetLayer() == pcbnew.F_Cu):
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    fp.SetOrientationDegrees(rot)
    crt_layer = pcbnew.F_CrtYd if side == "F" else pcbnew.B_CrtYd
    others = []
    for f in b.GetFootprints():
        if f.GetReference() == what:
            continue
        cy = f.GetCourtyard(crt_layer)
        if cy.OutlineCount():
            o = cy.Outline(0)
            others.append(Polygon([(T(o.CPoint(k).x), T(o.CPoint(k).y)) for k in range(o.PointCount())]).buffer(0))
    for x in xs:
        for y in ys:
            fp.SetPosition(pcbnew.VECTOR2I(F(x), F(y)))
            cy = fp.GetCourtyard(crt_layer)
            if cy.OutlineCount():
                o = cy.Outline(0)
                cyp = Polygon([(T(o.CPoint(k).x), T(o.CPoint(k).y)) for k in range(o.PointCount())]).buffer(0)
                if any(cyp.intersects(g) and cyp.intersection(g).area > 1e-4 for g in others):
                    continue
            shapes = {l: [] for l in SIG}
            hl = []
            for p in fp.Pads():
                for l in SIG:
                    if p.IsOnLayer(l):
                        shapes[l].append((p.GetNetname(), poly(p, l)))
                if p.GetDrillSize().x > 0:
                    hl.append((p.GetNetname(), Point(T(p.GetPosition().x), T(p.GetPosition().y)).buffer(T(p.GetDrillSize().x) / 2)))
            if clear(shapes, hl, None):
                res.append((math.hypot(x - TX, y - TY), x, y))
res.sort()
for d, x, y in res[:N]:
    print("candidate (%.2f, %.2f)  %.2f mm from target" % (x, y, d))
print("%d clear positions in the box" % len(res))
