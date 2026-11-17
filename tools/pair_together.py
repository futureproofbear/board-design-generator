"""How much of each pair runs side by side: a check for pairs routed or tidied as single nets.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" -X utf8 tools/pair_together.py BOARD.kicad_pcb GLOB [GLOB ...] [--near 0.5]

For each net matching a GLOB whose name ends in P (optionally followed by digits) and whose partner (the
same name with N) exists, samples every 0.05 mm of the P line and prints the share of its length within
--near mm of a partner track on the same layer, the P line's length, and the count of segments under
0.1 mm in both lines (grid stair steps). Meant for pairs that need no impedance or gap rule (RS-422, Kelvin
sense) but should still run together for noise rejection (knowledge/routing_practice.md); impedance pairs
are checked by KiCad's own pair rules.
"""
import argparse
import collections
import fnmatch
import math
import re

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("board")
ap.add_argument("globs", nargs="+")
ap.add_argument("--near", type=float, default=0.5)
A = ap.parse_args()
b = pcbnew.LoadBoard(A.board); M = pcbnew.ToMM; sn = lambda o: str(o.GetNetname()).split("/")[-1]
tr = collections.defaultdict(list)
for t in b.GetTracks():
    if t.GetClass() == "PCB_TRACK": tr[sn(t)].append(t)


def segd(p, a, c):
    vx, vy = c[0] - a[0], c[1] - a[1]; l2 = vx * vx + vy * vy
    q = 0 if not l2 else max(0, min(1, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / l2))
    return math.dist(p, (a[0] + q * vx, a[1] + q * vy))


for n in sorted(tr):
    m = re.match(r"^(.*)P(\d*)$", n)
    if not m or not any(fnmatch.fnmatchcase(n, g) for g in A.globs): continue
    q = m.group(1) + "N" + m.group(2)
    if q not in tr: continue
    tot = near = 0
    for t in tr[n]:
        a, c = (M(t.GetStart().x), M(t.GetStart().y)), (M(t.GetEnd().x), M(t.GetEnd().y)); L = math.dist(a, c); k = max(1, int(L / 0.05))
        for i in range(k):
            p = (a[0] + (c[0] - a[0]) * (i + 0.5) / k, a[1] + (c[1] - a[1]) * (i + 0.5) / k); tot += L / k
            if any(o.GetLayer() == t.GetLayer() and segd(p, (M(o.GetStart().x), M(o.GetStart().y)), (M(o.GetEnd().x), M(o.GetEnd().y))) <= A.near for o in tr[q]): near += L / k
    tiny = sum(1 for t in tr[n] + tr[q] if M(t.GetLength()) < 0.1)
    print(f"{n:24s} together {100 * near / max(tot, 1e-9):5.1f} %  length P {tot:6.1f}  tiny {tiny}")
