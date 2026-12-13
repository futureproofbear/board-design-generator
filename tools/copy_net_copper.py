"""Copy the unlocked tracks and vias of named nets from one board to another (KiCad's Python):

    python.exe copy_net_copper.py SRC.kicad_pcb DST.kicad_pcb OUT.kicad_pcb NET,NET [--skip-near x,y,r;...]

The destination's unlocked copper on those nets is removed first. --skip-near leaves out source items with an end
within r mm of a point (branches to parts that have moved). Used to keep a net's proven route where a grid router
cannot reproduce a tight escape (a router at the fab clearances could not re-route five nets out of a dense
copied power cell on a private board; their old routes passed DRC). Restore them before routing anything else.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _boardgeo as bg  # noqa: E402

import pcbnew  # noqa: E402

T, F = pcbnew.ToMM, pcbnew.FromMM
a = sys.argv
src, dst = pcbnew.LoadBoard(a[1]), pcbnew.LoadBoard(a[2])
nets = set(a[4].split(","))
skip = [tuple(map(float, s.split(","))) for s in (a[a.index("--skip-near") + 1].split(";") if "--skip-near" in a else []) if s]
dn = dst.GetNetsByName()
old = [t for t in dst.GetTracks() if t.GetNetname() in nets and not t.IsLocked()]
for t in old:
    dst.Remove(t)
n = 0
for t in src.GetTracks():
    if t.GetNetname() not in nets or t.IsLocked():
        continue
    pts = [t.GetPosition()] if t.Type() == pcbnew.PCB_VIA_T else [t.GetStart(), t.GetEnd()]
    if any(math.hypot(T(p.x) - x, T(p.y) - y) < r for p in pts for x, y, r in skip):
        continue
    if t.Type() == pcbnew.PCB_VIA_T:
        c = pcbnew.PCB_VIA(dst); v = t.Cast()
        c.SetPosition(v.GetPosition()); c.SetWidth(v.GetWidth(pcbnew.F_Cu)); c.SetDrill(v.GetDrillValue()); c.SetViaType(v.GetViaType())
    else:
        c = pcbnew.PCB_TRACK(dst)
        c.SetStart(t.GetStart()); c.SetEnd(t.GetEnd()); c.SetWidth(t.GetWidth()); c.SetLayer(t.GetLayer())
    c.SetNet(dn[t.GetNetname()]); dst.Add(c); n += 1
bg.save(dst, a[2], a[3])
print("removed %d, copied %d items of %s" % (len(old), n, ",".join(sorted(nets))))
