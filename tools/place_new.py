"""Find spots for new parts on a routed board and write their placement rows.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/place_new.py BOARD.kicad_pcb REQUEST.csv OUT.csv [options]

REQUEST.csv has the columns ref, footprint (LIB:NAME), side (T/F or B), x, y, radius (mm, board frame).
An empty x and y means "near the part placed just before" (a decoupling capacitor after its IC). Other
columns are copied to the output. Parts are placed one by one on a copy of the board held in memory, each
placed part an obstacle for the next; the board file is not changed. OUT.csv has ref, footprint, side,
x_mm, y_mm, rot_deg and the copied columns, ready for sync_netlist.py.

A spot is valid when, with the real library footprint at that position and rotation:
- its courtyard, grown by --crt, meets no other courtyard on its side;
- no through-hole or NPTH pad of another part lies inside the courtyard grown by --pth (a press-fit pin
  or a mounting hole under a new SMD part);
- every pad is clear of other parts' pads and of vias on its layers by --pad-cl (the new part has no nets
  yet, so any net counts);
- the courtyard stays --edge inside the board edge, and clear of edge-cut circles (mounting holes);
Tracks under the pads, within --track-cl, are allowed but counted: their nets are displaced and must be
routed again. Vias and pads are never displaced. Rotations --rots are tried on a --step grid within the
row's radius; the best spot has the fewest displaced nets, then the shortest distance to the target.

With --list N, the N best spots of each part (at least 1 mm apart) are printed as well.

All library footprints are loaded first, one load per part, before anything is added to the board:
FootprintLoad after board edits failed in KiCad 10, and copies of one loaded footprint share UUIDs
(knowledge/kicad_python.md). Give each new part its own BOM line so existing references keep their
place in ordered lists (knowledge/placement.md).

Options: --libdir DIR (env KICAD10_FOOTPRINT_DIR, else share/kicad/footprints next to this Python),
--step 0.25, --rots 0,90,180,270, --crt 0.1, --pth 0.3, --pad-cl 0.2, --track-cl 0.15, --edge 0.5, --list 0.
"""
import argparse
import csv
import math
import os
import sys

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("board")
ap.add_argument("request")
ap.add_argument("out")
ap.add_argument("--libdir", default=os.environ.get("KICAD10_FOOTPRINT_DIR", ""))
ap.add_argument("--step", type=float, default=0.25)
ap.add_argument("--rots", default="0,90,180,270")
ap.add_argument("--crt", type=float, default=0.1)
ap.add_argument("--pth", type=float, default=0.3)
ap.add_argument("--pad-cl", type=float, default=0.2)
ap.add_argument("--track-cl", type=float, default=0.15)
ap.add_argument("--edge", type=float, default=0.5)
ap.add_argument("--list", type=int, default=0)
A = ap.parse_args()

libdir = A.libdir or os.path.normpath(os.path.join(os.path.dirname(sys.executable), "..", "share", "kicad", "footprints"))
b = pcbnew.LoadBoard(A.board); M, F = pcbnew.ToMM, pcbnew.FromMM
rows = list(csv.DictReader(open(A.request, encoding="utf-8")))
ROTS = [float(r) for r in A.rots.split(",")]

loaded = []                          # one load per part, before any board edit
for r in rows:
    lib, name = r["footprint"].split(":")
    fp = pcbnew.FootprintLoad(os.path.join(libdir, lib + ".pretty"), name)
    if fp is None: sys.exit(f"footprint {r['footprint']} not found under {libdir!r} (--libdir)")
    loaded.append(fp)

e = b.GetBoardEdgesBoundingBox()
X0, Y0, X1, Y1 = M(e.GetLeft()) + A.edge, M(e.GetTop()) + A.edge, M(e.GetRight()) - A.edge, M(e.GetBottom()) - A.edge
circles = [(M(d.GetCenter().x), M(d.GetCenter().y), M(d.GetRadius()) + M(d.GetWidth()) / 2)
           for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShapeStr() == "Circle"]


def box_hits_circle(l, t, r, bt):
    for cx, cy, rad in circles:
        nx, ny = min(max(cx, l), r), min(max(cy, t), bt)
        if math.hypot(cx - nx, cy - ny) < rad + A.edge: return True
    return False


def courtyard_rel(fp, CY):
    fp.BuildCourtyardCaches()
    c = fp.GetCourtyard(CY)
    bb = c.BBox() if c.OutlineCount() else fp.GetBoundingBox(False)
    return (M(bb.GetLeft()), M(bb.GetTop()), M(bb.GetRight()), M(bb.GetBottom()))


placed, last = [], None
extra = [k for k in (rows[0].keys() if rows else []) if k not in ("ref", "footprint", "side", "x", "y", "radius")]
for r, fp in zip(rows, loaded):
    ref, side, RAD = r["ref"], r["side"].upper(), float(r["radius"])
    if r.get("x", "").strip() and r.get("y", "").strip(): X, Y = float(r["x"]), float(r["y"])
    elif last: X, Y = last
    else: print(f"{ref:6s} no target and no part before it; skipped"); continue
    fp.SetParent(b); fp.SetReference(ref)
    bottom = side == "B"
    if bottom: fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    CY = pcbnew.B_CrtYd if bottom else pcbnew.F_CrtYd
    near = lambda bb: M(bb.GetRight()) > X - RAD - 10 and M(bb.GetLeft()) < X + RAD + 10 and M(bb.GetBottom()) > Y - RAD - 10 and M(bb.GetTop()) < Y + RAD + 10
    crt, pads, vias, trks = [], [], [], []
    for f in b.GetFootprints():
        c = f.GetCourtyard(CY)
        if c.OutlineCount() and near(c.BBox()):
            bb = c.BBox(); crt.append((M(bb.GetLeft()), M(bb.GetTop()), M(bb.GetRight()), M(bb.GetBottom())))
        for p in f.Pads():
            if near(p.GetBoundingBox()): pads.append(p)
    for t in b.GetTracks():
        if near(t.GetBoundingBox()): (vias if t.GetClass() == "PCB_VIA" else trks).append(t)
    holes = [(M(q.GetPosition().x), M(q.GetPosition().y)) for q in pads if q.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)]
    res = []; steps = int(RAD / A.step); best = None
    for rot in ROTS:
        fp.SetOrientationDegrees(rot); fp.SetPosition(pcbnew.VECTOR2I(0, 0))
        rel = courtyard_rel(fp, CY)
        for i in range(-steps, steps + 1):
            for j in range(-steps, steps + 1):
                cx, cy = X + i * A.step, Y + j * A.step; d = math.hypot(cx - X, cy - Y)
                if d > RAD: continue
                if not A.list and best and best[0] == 0 and d >= best[1]: continue
                l, t_, r_, b_ = cx + rel[0], cy + rel[1], cx + rel[2], cy + rel[3]
                if l < X0 or t_ < Y0 or r_ > X1 or b_ > Y1 or box_hits_circle(l, t_, r_, b_): continue
                if any(l < c[2] + A.crt and r_ > c[0] - A.crt and t_ < c[3] + A.crt and b_ > c[1] - A.crt for c in crt): continue
                if any(l - A.pth < hx < r_ + A.pth and t_ - A.pth < hy < b_ + A.pth for hx, hy in holes): continue
                fp.SetPosition(pcbnew.VECTOR2I(F(cx), F(cy)))
                ok = True; hit = set()
                for p in fp.Pads():
                    for L in (pcbnew.F_Cu, pcbnew.B_Cu):
                        if not p.IsOnLayer(L): continue
                        sh = p.GetEffectiveShape(L)
                        if any(q.IsOnLayer(L) and q.GetEffectiveShape(L).Collide(sh, F(A.pad_cl)) for q in pads): ok = False; break
                        if any(v.GetEffectiveShape(L).Collide(sh, F(A.pad_cl)) for v in vias): ok = False; break
                        hit |= {str(t.GetNetname()).split("/")[-1] for t in trks if t.GetLayer() == L and t.GetEffectiveShape(L).Collide(sh, F(A.track_cl))}
                    if not ok: break
                if not ok: continue
                cand = (len(hit), d, cx, cy, rot, sorted(hit))
                if A.list: res.append(cand)
                if best is None or cand[:2] < best[:2]: best = cand
    if A.list:
        res.sort(key=lambda x: (x[0], x[1])); shown = []
        for k, d, x, y, rot, hit in res:
            if any(math.hypot(x - a, y - c) < 1.0 for a, c in shown): continue
            shown.append((x, y)); print(f"   {ref:6s} {k} nets  {d:5.2f} mm  ({x:.2f}, {y:.2f}) rot {rot:g}  {hit[:5]}")
            if len(shown) >= A.list: break
    if best is None:
        print(f"{ref:6s} NO SPOT within {RAD} mm of ({X}, {Y})"); continue
    k, d, cx, cy, rot, hit = best
    fp.SetOrientationDegrees(rot); fp.SetPosition(pcbnew.VECTOR2I(F(cx), F(cy))); b.Add(fp)
    last = (cx, cy)
    row = {"ref": ref, "footprint": r["footprint"], "side": side, "x_mm": f"{cx:.3f}", "y_mm": f"{cy:.3f}", "rot_deg": f"{rot:g}"}
    row.update({k2: r[k2] for k2 in extra})
    placed.append(row)
    print(f"{ref:6s} {side} ({cx:.2f}, {cy:.2f}) rot {rot:3g}  {d:4.1f} mm from target  displaces {k}: {hit}")
if placed:
    with open(A.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(placed[0])); w.writeheader(); w.writerows(placed)
print("placed", len(placed), "of", len(rows))
