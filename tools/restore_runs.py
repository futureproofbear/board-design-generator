"""Put back the outer-layer runs that move_inside.py --rip lifted and no router closed afterwards.

Run with KiCad's bundled Python (it has pcbnew):

    kicad-cli pcb drc --format json --output DRC.json ROUTED.kicad_pcb
    "<KiCad install>/bin/python.exe" -X utf8 tools/restore_runs.py ROUTED.kicad_pcb OUT.kicad_pcb LIFTED.json DRC.json

For every lifted run (LIFTED.json, written by move_inside.py --rip) whose net is still open in the DRC
report's unconnected items, removes the new vias and stubs move_inside placed and puts the original
tracks back on their layer; the net is then as it was before the move. Prints what it restored.
"""
import argparse
import json

import pcbnew

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("inp")
ap.add_argument("out")
ap.add_argument("lifted")
ap.add_argument("drc")
A = ap.parse_args()
b = pcbnew.LoadBoard(A.inp); M, F = pcbnew.ToMM, pcbnew.FromMM
sn = lambda o: str(o.GetNetname()).split("/")[-1]
lifted = json.load(open(A.lifted, encoding="utf-8")); d = json.load(open(A.drc, encoding="utf-8"))
open_nets = set()
for u in d.get("unconnected_items", []):
    for it in u["items"]:
        desc = it["description"]; open_nets.add(desc[desc.find("[") + 1:desc.find("]")].split("/")[-1])
fullname = {}
for k in b.GetNetsByName().keys():                    # names as str first, objects by FindNet (kicad_python.md)
    fullname.setdefault(str(k).split("/")[-1], str(k))
netobj = lambda n: b.FindNet(fullname[n])
for r in lifted:
    n = r["net"]
    if n not in open_nets: continue
    L = b.GetLayerID(r["layer"])
    vias = {(round(x, 4), round(y, 4)) for x, y in r["vias"]}
    stubs = {tuple(round(v, 4) for v in s) for s in r["stubs"]}
    for t in list(b.GetTracks()):
        if sn(t) != n: continue
        if t.GetClass() == "PCB_VIA" and (round(M(t.GetPosition().x), 4), round(M(t.GetPosition().y), 4)) in vias: b.Remove(t)
        elif t.GetClass() == "PCB_TRACK" and t.GetLayer() == L:
            k = (round(M(t.GetStart().x), 4), round(M(t.GetStart().y), 4), round(M(t.GetEnd().x), 4), round(M(t.GetEnd().y), 4))
            if k in stubs: b.Remove(t)
    for x0, y0, x1, y1, w in r["tracks"]:
        t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I(F(x0), F(y0))); t.SetEnd(pcbnew.VECTOR2I(F(x1), F(y1)))
        t.SetWidth(F(w)); t.SetLayer(L); t.SetNet(netobj(n)); b.Add(t)
    print("restored", n, r["layer"], r["length"], "mm")
b.Save(A.out)
