"""Is a board ready to order from a board house? Read-only checks on the board and its files (KiCad's Python).

    "<KiCad>/bin/python.exe" -X utf8 tools/fab_ready.py BOARD.kicad_pcb [--fab-rules VENDOR.kicad_dru]
        [--pn-field MPN] [--generic "CAP,RES,TBD,?"] [--outputs DIR] [--signoff FILE --contains TEXT]
        [--min-fiducials 3] [--fine-pitch 0.65] [--json OUT.json]

DRC, parity and bdgen's verify_board are not repeated here (run them first, FAB_CHECKLIST / design-check). This
checks what those do not, each found missing on a real prototype that had passed them (a private board, 2026-12):

  rules      the board's .kicad_pro and .kicad_dru sit beside it; silk clearance is not 0 (KiCad then skips
             silk checks). With --fab-rules, every rule in the board's .kicad_dru that is not in the vendor's
             file is listed: each one relaxes or adds to the vendor's rules and must be confirmed by the vendor.
  stackup    the board file defines a stack-up (layer thicknesses) and a copper finish.
  symmetry   copper weight and dielectrics mirror about the board's centre (tools/stackup_check.py).
  fiducials  at least --min-fiducials fiducial footprints on each side that carries a part with a pad pitch at or
             below --fine-pitch mm (machine placement aligns on them).
  sides      every footprint's side agrees with its SMD pads' copper layer (a footprint declared on F.Cu with
             B.Cu pads is invisible to DRC and goes into the position file on the wrong side).
  parts      every fitted footprint that is assembled has a manufacturer part number (footprint field
             --pn-field) that is not a placeholder (--generic). Footprints with no pads to solder (fiducials,
             mounting holes, net ties, bare test pads, logos) are exempt; DNP and board-only footprints too.
  holes      every mounting hole (Edge.Cuts circle) is covered by a copper keep-out rule area, so pours and
             planes keep clear of the screw head.
  outputs    with --outputs: Gerbers for every enabled copper layer, mask and edge, and drill files, all newer
             than the board file.
  signoff    with --signoff: a release or export sign-off file exists (and contains --contains). Sending a
             design to a vendor abroad may need an export check first.

Prints one line per check (PASS, WARN, FAIL) with details. Exit 0 when nothing fails, 2 otherwise.
"""
import json
import math
import os
import re
import sys

import pcbnew

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stackup_check  # noqa: E402

a = sys.argv
if len(a) < 2:
    sys.exit(__doc__)
BOARD = a[1]
opt = lambda n, d=None: a[a.index(n) + 1] if n in a else d
T = pcbnew.ToMM
res = []


def report(check, status, msg, items=None):
    res.append({"check": check, "status": status, "message": msg, "items": items or []})


base = os.path.splitext(BOARD)[0]
PRO, DRU = base + ".kicad_pro", base + ".kicad_dru"

# ---- rules
miss = [p for p in (PRO, DRU) if not os.path.exists(p)]
if miss:
    report("rules", "FAIL", "missing beside the board: " + ", ".join(os.path.basename(p) for p in miss))
else:
    try:
        silk = json.load(open(PRO, encoding="utf-8"))["board"]["design_settings"]["rules"].get("min_silk_clearance", 0)
    except Exception:
        silk = None
    if silk in (None, 0, 0.0):
        report("rules", "FAIL", "project silk clearance is %s: KiCad does not check silk against silk" % silk)
    else:
        report("rules", "PASS", "project and rule files beside the board; silk clearance %.2f mm" % silk)
    if opt("--fab-rules"):
        def rules(p):
            txt = open(p, encoding="utf-8").read()
            return {m.group(1): m.group(0) for m in re.finditer(r'\(rule\s+"([^"]+)"', txt)}
        mine, ven = rules(DRU), rules(opt("--fab-rules"))
        extra = sorted(set(mine) - set(ven))
        report("rules", "WARN" if extra else "PASS",
               ("%d rule(s) beyond the vendor's file: the vendor must confirm each" % len(extra)) if extra
               else "the board's rule file holds the vendor's rules and nothing else", extra)

b = pcbnew.LoadBoard(BOARD)
fps = list(b.GetFootprints())

# ---- stack-up and finish (from the file: pcbnew's stack-up API differs between versions)
txt = open(BOARD, encoding="utf-8").read()
th = re.findall(r'\(layer "dielectric \d+"\s*\(type "[^"]*"\)\s*\(thickness ([\d.]+)', txt)
fin = re.search(r'\(copper_finish "([^"]+)"\)', txt)
ncu = sum(1 for l in range(pcbnew.PCB_LAYER_ID_COUNT) if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l))
if not re.search(r"\(stackup", txt):
    report("stackup", "FAIL", "no stack-up in the board file: the fab drawing has nothing to state")
else:
    status = "PASS" if fin and fin.group(1).lower() not in ("none", "") else "FAIL"
    report("stackup", status, "%d copper layers; dielectrics %s mm; finish %s" % (
        ncu, ", ".join(th) if th else "(not read)", fin.group(1) if fin else "not set"))

    sym = stackup_check.read(txt)
    if sym is None:
        report("symmetry", "WARN", "stack-up not readable: check by hand that it mirrors about the centre")
    else:
        bad = stackup_check.findings(*sym)
        report("symmetry", "FAIL" if bad else "PASS",
               "mirror layers differ: the fab will ask for a symmetric build" if bad
               else "copper weights and dielectrics mirror about the centre", bad)

# ---- fiducials against fine pitch
def min_pitch(f):
    pts = [(T(p.GetPosition().x), T(p.GetPosition().y)) for p in f.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
    best = None
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = math.dist(pts[i], pts[j])
            if d > 0.01 and (best is None or d < best):
                best = d
    return best


FP = float(opt("--fine-pitch", "0.65")); NF = int(opt("--min-fiducials", "3"))
fine = {"F": [], "B": []}
fid = {"F": 0, "B": 0}
for f in fps:
    side = "F" if f.GetLayer() == pcbnew.F_Cu else "B"
    if "fiducial" in f.GetFPIDAsString().lower() or f.GetReference().upper().startswith("FID"):
        fid[side] += 1
        continue
    mp = min_pitch(f)
    if mp is not None and mp <= FP:
        fine[side].append("%s (%.2f mm)" % (f.GetReference(), mp))
for side in ("F", "B"):
    if fine[side] and fid[side] < NF:
        report("fiducials", "FAIL", "%s side: %d fiducial(s) for %d fine-pitch part(s); at least %d needed"
               % (side, fid[side], len(fine[side]), NF), fine[side][:12])
    else:
        report("fiducials", "PASS", "%s side: %d fiducial(s), %d fine-pitch part(s)" % (side, fid[side], len(fine[side])))

# ---- footprint side against pad layers
bad = []
for f in fps:
    smd = [p for p in f.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
    if not smd:
        continue
    onf = sum(1 for p in smd if p.IsOnLayer(pcbnew.F_Cu)); onb = sum(1 for p in smd if p.IsOnLayer(pcbnew.B_Cu))
    side = f.GetLayer()
    if (side == pcbnew.F_Cu and onb and not onf) or (side == pcbnew.B_Cu and onf and not onb):
        bad.append(f.GetReference())
report("sides", "FAIL" if bad else "PASS",
       ("%d footprint(s) declared on one side with their pads on the other" % len(bad)) if bad
       else "every footprint's side agrees with its pads", bad)

# ---- part numbers
PNF = opt("--pn-field", "MPN")
GEN = [g.strip().upper() for g in opt("--generic", "CAP,RES,IND,TBD,?,-,N/A,GENERIC,ZENER,DIODE,LED,FUSE,FERRITE,XTAL,CONN").split(",")]
# also a placeholder: a part number that is only a value ("10uF", "5.1V", "93.1k", "8m") or says "to select"
# at most 5 digits: a manufacturer part number that is all digits and a letter (Wurth 9774025243R) is not a value
VALUE_LIKE = re.compile(r"^\d{1,5}(\.\d+)?\s*(?:[pnuµmkKMG]\s*[FHVAWRΩ]?|[FHVAWRΩ])(\s*\d+(\.\d+)?\s*V)?$")
is_placeholder = lambda pn: (not pn.strip() or pn.strip().upper() in GEN or "to select" in pn.lower()
                             or bool(VALUE_LIKE.match(pn.strip())))
EXEMPT = re.compile(r"fiducial|mountinghole|nettie|net_tie|testpoint_pad|logo|symbol", re.I)
missing = []
for f in fps:
    if EXEMPT.search(f.GetFPIDAsString()) or not any(p.GetAttribute() in (pcbnew.PAD_ATTRIB_SMD, pcbnew.PAD_ATTRIB_PTH) for p in f.Pads()):
        continue
    if f.IsDNP() or f.IsBoardOnly() or f.IsExcludedFromBOM():
        continue
    pn = f.GetFieldText(PNF) if f.HasField(PNF) else ""      # KiCad 10: HasField / GetFieldText
    if is_placeholder(pn):
        missing.append("%s=%s" % (f.GetReference(), pn.strip() or "(none)"))
report("parts", "FAIL" if missing else "PASS",
       ("%d assembled footprint(s) without an orderable %s" % (len(missing), PNF)) if missing
       else "every assembled footprint has an orderable %s" % PNF, missing[:40])

# ---- mounting holes and keep-outs
keep = [z for z in b.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowZoneFills() and z.GetDoNotAllowTracks()]
holes = [(d.GetCenter(), T(d.GetRadius())) for d in b.GetDrawings()
         if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShape() == pcbnew.SHAPE_T_CIRCLE]
uncovered = ["(%.2f, %.2f)" % (T(c.x), T(c.y)) for c, r in holes
             if not any(z.Outline().Contains(c) for z in keep)]
report("holes", "FAIL" if uncovered else "PASS",
       ("%d of %d mounting hole(s) without a copper keep-out (tools/hole_keepout.py)" % (len(uncovered), len(holes)))
       if uncovered else "%d mounting hole(s), each in a copper keep-out" % len(holes), uncovered)

# ---- outputs
if opt("--outputs"):
    d = opt("--outputs"); t0 = os.path.getmtime(BOARD)
    files = [os.path.join(r, n) for r, _, ns in os.walk(d) for n in ns] if os.path.isdir(d) else []
    names = [os.path.basename(p).lower() for p in files]
    want = ["edge_cuts", "f_mask", "b_mask"] + [b.GetLayerName(l).lower().replace(".", "_")
                                               for l in range(pcbnew.PCB_LAYER_ID_COUNT)
                                               if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l)]
    gone = [w for w in want if not any(w in n or w.replace("_", "-") in n for n in names)]
    if not any(n.endswith((".drl", ".xln", ".exc")) for n in names):
        gone.append("drill file")
    stale = [os.path.basename(p) for p in files if os.path.getmtime(p) < t0]
    if gone or stale:
        report("outputs", "FAIL", "fab outputs incomplete or older than the board", gone + ["stale: " + s for s in stale[:10]])
    else:
        report("outputs", "PASS", "%d files, all newer than the board" % len(files))

# ---- sign-off
if opt("--signoff"):
    p = opt("--signoff"); want = opt("--contains")
    ok = os.path.exists(p) and (not want or want in open(p, encoding="utf-8", errors="replace").read())
    report("signoff", "PASS" if ok else "FAIL", ("%s present" % p) if ok else "%s missing or without '%s'" % (p, want))

for r in res:
    print("%-5s %-10s %s" % (r["status"], r["check"], r["message"]))
    for it in r["items"][:12]:
        print("              %s" % it)
    if len(r["items"]) > 12:
        print("              ... %d more" % (len(r["items"]) - 12))
if opt("--json"):
    json.dump(res, open(opt("--json"), "w"), indent=1)
sys.exit(2 if any(r["status"] == "FAIL" for r in res) else 0)
