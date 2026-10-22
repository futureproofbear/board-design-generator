"""Fill a board's zones with KiCad's own zone filler.

**This module is never imported by bdgen.**  It is executed by KiCad's own
Python interpreter -- the only one that can ``import pcbnew`` -- and
:func:`bdgen.backends.kicad_pcb.fill_zones` runs it as a subprocess::

    <kicad>/bin/python kicad_zonefill.py in.kicad_pcb out.kicad_pcb report.json

It writes the filled board to ``out`` and a JSON report to ``report.json``:
per-zone filled area, and per-net how much of the net the pour actually
reaches.  Both are measured by KiCad after the fill, not predicted before it,
because the whole reason the fill is delegated is that KiCad's answer is the
one the Gerber and the DRC will agree with.

Why a subprocess at all: ``pcbnew`` is a compiled extension built against
KiCad's libraries and cannot be pip-installed into the interpreter running
bdgen.  Shelling out to the interpreter that already has it keeps bdgen
dependency-free and keeps the fill exactly KiCad's.
"""
from __future__ import annotations

import json
import math
import sys


def fill(src: str, dst: str, report_path: str = "") -> dict:
    import pcbnew

    board = pcbnew.LoadBoard(src)
    zones = board.Zones()
    out = {"source": src, "output": dst, "zones": len(zones),
           "kicad": pcbnew.GetBuildVersion(), "filled": 0, "empty": [],
           "by_zone": [], "by_net": {}}

    board.BuildConnectivity()
    out["unconnected_before"] = board.GetConnectivity(
        ).GetUnconnectedCount(False)

    filler = pcbnew.ZONE_FILLER(board)
    out["fill_returned"] = bool(filler.Fill(zones))

    def mm2(v):
        return round(pcbnew.ToMM(pcbnew.ToMM(v)), 3)

    for z in zones:
        if z.GetIsRuleArea():
            continue
        area = mm2(z.GetFilledArea())
        row = {"uuid": str(z.m_Uuid.AsString()), "net": z.GetNetname(),
               "layer": board.GetLayerName(z.GetLayer()),
               "priority": z.GetAssignedPriority(),
               "filled_mm2": area}
        out["by_zone"].append(row)
        if z.IsFilled() and area > 0:
            out["filled"] += 1
        else:
            out["empty"].append(row)

    board.BuildConnectivity()
    conn = board.GetConnectivity()
    out["unconnected_after"] = conn.GetUnconnectedCount(False)

    # How much of each poured net the pour actually reaches.  Two numbers,
    # because they answer different questions and reporting only the kinder
    # one is how a pour that misses its own pads goes unnoticed:
    #
    #   reached -- plane copper exists in the pad's immediate neighbourhood,
    #              so a via dropped there lands in copper.  This is what a
    #              pour is responsible for, and the only one of the two it
    #              can be blamed for.
    #   joined  -- KiCad's own connectivity puts the pad and the pour in one
    #              cluster.  For an inner plane that additionally needs a via
    #              the router placed, so a low figure is a routing fact.
    #
    # `reached` samples a ring at `pad radius + thermal gap`, not the pad
    # centre.  Testing the centre looks obvious and is wrong: a through-hole
    # pad of the zone's own net is thermally relieved, so its centre sits in
    # the relief gap by design and a centre test called 38 correctly relieved
    # connector and BGA pads "not reached" on the first measurement -- an
    # artefact of the probe, in the direction that makes the pour look worse
    # than it is.
    poured = {}
    for z in zones:
        if z.GetIsRuleArea() or not z.GetNetname():
            continue
        poured.setdefault(z.GetNetname(), []).append(z)

    for net, zs in sorted(poured.items()):
        pads = [p for p in board.GetPads() if p.GetNetname() == net]
        reached = 0
        for pad in pads:
            pos = pad.GetPosition()
            sz = pad.GetSize()
            r = 0.5 * max(sz.x, sz.y)
            hit = False
            for z in zs:
                layer = z.GetLayer()
                if not z.HasFilledPolysForLayer(layer):
                    continue
                if z.HitTestFilledArea(layer, pos, 0):
                    hit = True
                    break
                # internal units throughout: GetThermalReliefGap is already
                # in them, and mixing millimetres in here would put the probe
                # ring a million times too far out.
                probe = r + z.GetThermalReliefGap() + pcbnew.FromMM(0.05)
                for k in range(16):
                    a = 2 * math.pi * k / 16
                    pt = pcbnew.VECTOR2I(int(pos.x + probe * math.cos(a)),
                                         int(pos.y + probe * math.sin(a)))
                    if z.HitTestFilledArea(layer, pt, 0):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                reached += 1
        seen = set()
        for z in zs:
            for item in conn.GetConnectedItems(z):
                if item.Type() == pcbnew.PCB_PAD_T:
                    seen.add(str(item.m_Uuid.AsString()))
        out["by_net"][net] = {
            "pads": len(pads), "reached": reached, "joined_pads": len(seen),
            "zones": len(zs),
            "filled_mm2": round(sum(mm2(z.GetFilledArea()) for z in zs), 1),
            "layers": sorted({board.GetLayerName(z.GetLayer()) for z in zs}),
        }

    pcbnew.SaveBoard(dst, board)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    return out


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: kicad_zonefill.py IN.kicad_pcb "
                         "OUT.kicad_pcb [REPORT.json]")
    res = fill(sys.argv[1], sys.argv[2],
               sys.argv[3] if len(sys.argv) > 3 else "")
    print(json.dumps({k: v for k, v in res.items()
                      if k not in ("by_zone", "by_net")}))
