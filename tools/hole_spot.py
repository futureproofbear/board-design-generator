"""Clear spots for an M3 mounting hole (KiCad's Python; shapely via --pylib, see _boardgeo.py). Read-only.

    hole_spot.py BOARD X0 Y0 X1 Y1 TX TY [--r 3.2] [--edge-gap 1.5] [--outline X0,Y0,X1,Y1] [--layers ...] [--pylib DIR]

Use it with hole_keepout.py: a spot clear of tracks and pads can still lie in a pour; the keep-out clears the pours.

A spot keeps a circle of radius --r (M3 pan head 5.5 mm plus margin) clear of every pad, track and via on the signal
layers (outer layers and inner layers with tracks, or --layers), of every footprint courtyard on both sides and of the other holes, and keeps the 3.2 mm hole at least
--edge-gap from the outline. Plane layers are not obstacles: the planes clear round the hole when refilled.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

bg.use_pylib()

import pcbnew  # noqa: E402
from shapely.geometry import Point, Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

T, F = pcbnew.ToMM, pcbnew.FromMM
a = sys.argv
b = pcbnew.LoadBoard(a[1])
X0, Y0, X1, Y1, TX, TY = map(float, a[2:8])
opt = lambda n, d: a[a.index(n) + 1] if n in a else d
R, EG = float(opt("--r", "3.2")), float(opt("--edge-gap", "1.5"))
OX0, OY0, OX1, OY1 = map(float, opt("--outline", "0,0,1e9,1e9").split(","))
SIG = bg.signal_layers(b, opt("--layers", ""))


def poly(item, layer):
    ps = pcbnew.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(ps, layer, 0, F(0.01), pcbnew.ERROR_INSIDE)
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        pts = [(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]
        if len(pts) >= 3:
            out.append(Polygon(pts).buffer(0))
    return out


obs = []
win = box(X0 - R - 2, Y0 - R - 2, X1 + R + 2, Y1 + R + 2)
for t in b.GetTracks():
    for l in SIG:
        if t.IsOnLayer(l):
            obs += [g for g in poly(t, l) if g.intersects(win)]
for f in b.GetFootprints():
    for p in f.Pads():
        for l in SIG:
            if p.IsOnLayer(l):
                obs += [g for g in poly(p, l) if g.intersects(win)]
    for cl in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
        cy = f.GetCourtyard(cl)
        for i in range(cy.OutlineCount()):
            o = cy.Outline(i)
            g = Polygon([(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]).buffer(0)
            if g.intersects(win):
                obs.append(g)
for d in b.GetDrawings():
    if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShape() == pcbnew.SHAPE_T_CIRCLE:
        c = d.GetCenter()
        obs.append(Point(T(c.x), T(c.y)).buffer(T(d.GetRadius())))
U = unary_union(obs)
res = []
x = X0
while x <= X1 + 1e-9:
    y = Y0
    while y <= Y1 + 1e-9:
        if min(x - OX0, OX1 - x, y - OY0, OY1 - y) - 1.6 >= EG and Point(x, y).distance(U) >= R:
            res.append((math.hypot(x - TX, y - TY), x, y))
        y += 0.1
    x += 0.1
res.sort()
for d, x, y in res[:5]:
    print("hole candidate (%.2f, %.2f)  %.2f mm from target" % (x, y, d))
print(len(res), "clear positions")
