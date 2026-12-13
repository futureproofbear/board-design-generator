"""Copper keep-out round every mounting hole (KiCad's Python):

    python.exe hole_keepout.py IN.kicad_pcb OUT.kicad_pcb [--r 3.2]

Adds one rule area per Edge.Cuts circle on all copper layers: no tracks, vias, pads or pours within --r of the hole
centre (M3 pan head 5.5 mm, standoff or washer up to 6.4 mm). Without it the pours and planes run up to the hole wall
and a screw head or a metal standoff would touch them (seen: a power input pour under a screw head on a private
board, found only by looking at the copper plot, 2026-12-12). Existing keep-outs of the same name are replaced.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

import pcbnew  # noqa: E402

a = sys.argv
R = float(a[a.index("--r") + 1]) if "--r" in a else 3.2
F, T = pcbnew.FromMM, pcbnew.ToMM
b = pcbnew.LoadBoard(a[1])
# read the holes first: once an item is removed, KiCad's Python can no longer list the board's drawings in this run
holes = [(T(d.GetCenter().x), T(d.GetCenter().y)) for d in b.GetDrawings()
         if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShape() == pcbnew.SHAPE_T_CIRCLE]
old = [z for z in b.Zones() if z.GetIsRuleArea() and z.GetZoneName().startswith("mounting hole keep-out")]
for z in old:
    b.Remove(z)
n = 0
for cx, cy in holes:
    z = pcbnew.ZONE(b)
    z.SetIsRuleArea(True)
    z.SetDoNotAllowTracks(True); z.SetDoNotAllowVias(True); z.SetDoNotAllowPads(True)
    z.SetDoNotAllowZoneFills(True); z.SetDoNotAllowFootprints(False)
    z.SetLayerSet(pcbnew.LSET.AllCuMask())
    z.SetZoneName("mounting hole keep-out %d" % (n + 1))
    o = z.Outline(); o.NewOutline()
    for k in range(32):
        t = 2 * math.pi * k / 32
        o.Append(F(cx + R * math.cos(t)), F(cy + R * math.sin(t)))
    b.Add(z); n += 1
    print("keep-out r %.1f at (%.2f, %.2f)" % (R, cx, cy))
print("replaced %d existing keep-outs" % len(old))
bg.save(b, a[1], a[2])
