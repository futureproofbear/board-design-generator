"""Generate the fabrication and assembly files for a board-house order (KiCad's Python; calls kicad-cli).

    "<KiCad>/bin/python.exe" -X utf8 tools/fab_outputs.py BOARD.kicad_pcb OUTDIR [--vendor generic|jlc|pcbway]
        [--pn-field MPN] [--mfr-field Manufacturer] [--lcsc-field LCSC] [--notes NOTES.md] [--step]
        [--part-map MAP.csv] [--owner NAME]

Writes OUTDIR/<board>-<vendor>/:
  gerbers/        every enabled copper layer, both masks, pastes and silkscreens, and the outline (kicad-cli),
                  plus drill files (Excellon, plated and non-plated apart) and a drill map
  <board>-gerbers.zip   the gerbers/ folder zipped, the upload a board house asks for
  <board>.ipc         IPC-D-356 netlist (lets the board house compare its electrical test with the design)
  <board>-stats.txt   kicad-cli's board statistics (size, layers, holes, pads)
  bom-<vendor>.csv    one line per part number: references, quantity, value, footprint, manufacturer, part number
                      (jlc: Comment = the part number, Designator, Footprint, LCSC Part #; pcbway: their column names)
  cpl-<vendor>.csv    placement file from kicad-cli, in mm, both sides (jlc: Designator, Mid X, Mid Y, Layer,
                      Rotation; generic and pcbway: KiCad's columns)
  FAB_NOTES.md        what the order form cannot say: size, layer count, stack-up with every dielectric, copper
                      finish, from the board file; then the design's own notes (--notes: copper weight, via
                      filling and capping, relaxed rules, special parts and stencil, test, export status)
  <board>.step        with --step, for the mechanical check

--owner: the owner written into FAB_NOTES.md's doc header (status=generated; Kaki repos check doc headers).
--part-map: a CSV (Ref, MPN, Manufacturer, LCSC) that replaces the board's fields for the listed references in this
vendor's BOM only, e.g. the stocked equivalents one assembler carries; the board and the other vendors' files keep
the design's parts. Every reference in it must exist on the board.

Footprints that are not assembled (DNP, board-only, excluded from the BOM, no solderable pads, fiducials,
mounting holes, net ties, bare test pads) are left out of the BOM and the placement file. Run tools/fab_ready.py
on the board and on OUTDIR afterwards: it checks the outputs are complete and newer than the board. Generating
files is not sending them: an export check may be needed before a design goes to a vendor abroad.
"""
import csv
import os
import re
import shutil
import subprocess
import sys
import zipfile

import pcbnew

a = sys.argv
if len(a) < 3:
    sys.exit(__doc__)
BOARD, OUT = a[1], a[2]
opt = lambda n, d=None: a[a.index(n) + 1] if n in a else d
VENDOR = opt("--vendor", "generic"); PNF = opt("--pn-field", "MPN"); MFF = opt("--mfr-field", "Manufacturer")
LCF = opt("--lcsc-field", "LCSC")
T = pcbnew.ToMM
name = os.path.splitext(os.path.basename(BOARD))[0]
D = os.path.join(OUT, "%s-%s" % (name, VENDOR)); G = os.path.join(D, "gerbers")
os.makedirs(G, exist_ok=True)
CLI = os.environ.get("KICAD_CLI") or os.path.join(os.path.dirname(sys.executable), "kicad-cli.exe" if os.name == "nt" else "kicad-cli")
if not os.path.exists(CLI):
    CLI = shutil.which("kicad-cli") or sys.exit("kicad-cli not found: set KICAD_CLI")
if not os.path.exists(os.path.splitext(BOARD)[0] + ".kicad_pro"):
    sys.exit("no .kicad_pro beside the board: outputs would use KiCad's default settings")


def cli(*args):
    r = subprocess.run([CLI] + list(args), capture_output=True, text=True)
    if r.returncode:
        sys.exit("kicad-cli %s failed:\n%s%s" % (" ".join(args[:3]), r.stdout, r.stderr))


b = pcbnew.LoadBoard(BOARD)
cu = [b.GetLayerName(l) for l in range(pcbnew.PCB_LAYER_ID_COUNT) if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l)]
std = [b.GetLayerName(l) for l in (pcbnew.F_Mask, pcbnew.B_Mask, pcbnew.F_Paste, pcbnew.B_Paste, pcbnew.F_SilkS,
                                   pcbnew.B_SilkS, pcbnew.Edge_Cuts)]
cli("pcb", "export", "gerbers", "--output", G + os.sep, "--layers", ",".join(cu + std), "--subtract-soldermask", BOARD)
cli("pcb", "export", "drill", "--output", G + os.sep, "--format", "excellon", "--excellon-separate-th",
    "--generate-map", "--map-format", "gerberx2", "--drill-origin", "absolute", "--excellon-units", "mm", BOARD)
cli("pcb", "export", "ipcd356", "--output", os.path.join(D, name + ".ipc"), BOARD)
cli("pcb", "export", "stats", "--output", os.path.join(D, name + "-stats.txt"), BOARD)
if "--step" in a:
    cli("pcb", "export", "step", "--output", os.path.join(D, name + ".step"), "--subst-models", BOARD)
z = os.path.join(D, name + "-gerbers.zip")
with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
    for n in sorted(os.listdir(G)):
        zf.write(os.path.join(G, n), n)

# ---- parts that are assembled
EXEMPT = re.compile(r"fiducial|mountinghole|nettie|net_tie|testpoint_pad|logo|symbol", re.I)
_fld = lambda f, n: f.GetFieldText(n) if f.HasField(n) else ""
PMAP = {}
if opt("--part-map"):
    for row in csv.DictReader(open(opt("--part-map"), encoding="utf-8-sig")):
        PMAP[row["Ref"].strip()] = {PNF: row.get("MPN", "").strip(), MFF: row.get("Manufacturer", "").strip(),
                                    LCF: row.get("LCSC", "").strip()}
    missing = set(PMAP) - {f.GetReference() for f in b.GetFootprints()}
    if missing:
        sys.exit("--part-map names references not on the board: %s" % ", ".join(sorted(missing)))


def fld(f, n):
    o = PMAP.get(f.GetReference(), {}).get(n)
    return o if o else _fld(f, n)
parts = []
for f in b.GetFootprints():
    if EXEMPT.search(f.GetFPIDAsString()) or f.IsDNP() or f.IsBoardOnly() or f.IsExcludedFromBOM():
        continue
    if not any(p.GetAttribute() in (pcbnew.PAD_ATTRIB_SMD, pcbnew.PAD_ATTRIB_PTH) for p in f.Pads()):
        continue
    parts.append(f)
refs = {f.GetReference() for f in parts}
key = lambda f: (f.GetValue(), f.GetFPIDAsString().split(":")[-1], fld(f, MFF), fld(f, PNF), fld(f, LCF))
groups = {}
for f in sorted(parts, key=lambda f: (re.sub(r"\d", "", f.GetReference()), int(re.sub(r"\D", "", f.GetReference()) or 0))):
    groups.setdefault(key(f), []).append(f)

bom = os.path.join(D, "bom-%s.csv" % VENDOR)
with open(bom, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    if VENDOR == "jlc":
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #", "Manufacturer", "MPN", "Value"])
        # JLC's matcher searches the Comment column (with the footprint), not the MPN column: a bare value such as
        # "100nF" matched 01005 parts to 0402 pads and 1.5k to 21.5k on Board A. Put the part number there.
        for (val, fp, mfr, pn, lc), fs in groups.items():
            w.writerow([pn or val, ",".join(x.GetReference() for x in fs), fp, lc, mfr, pn, val])
    elif VENDOR == "pcbway":
        w.writerow(["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value", "Package/Footprint", "Type"])
        for i, ((val, fp, mfr, pn, lc), fs) in enumerate(groups.items(), 1):
            th = any(p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH for p in fs[0].Pads())
            w.writerow([i, ",".join(x.GetReference() for x in fs), len(fs), mfr, pn, val, fp, "THT" if th else "SMD"])
    else:
        w.writerow(["References", "Qty", "Value", "Footprint", "Manufacturer", "Part number"])
        for (val, fp, mfr, pn, lc), fs in groups.items():
            w.writerow([" ".join(x.GetReference() for x in fs), len(fs), val, fp, mfr, pn])

raw = os.path.join(D, "_pos.csv")
cli("pcb", "export", "pos", "--output", raw, "--format", "csv", "--units", "mm", "--side", "both", BOARD)
rows = list(csv.DictReader(open(raw, encoding="utf-8")))
os.remove(raw)
cpl = os.path.join(D, "cpl-%s.csv" % VENDOR)
with open(cpl, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    if VENDOR == "jlc":
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for r in rows:
            if r["Ref"] in refs:
                w.writerow([r["Ref"], r["PosX"] + "mm", r["PosY"] + "mm", "Top" if r["Side"] == "top" else "Bottom", r["Rot"]])
    else:
        w.writerow(list(rows[0].keys()) if rows else ["Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side"])
        for r in rows:
            if r["Ref"] in refs:
                w.writerow(list(r.values()))

# ---- fab notes from the board file
txt = open(BOARD, encoding="utf-8").read()
st = re.search(r"\(stackup(.*?)\n\t\t\)", txt, re.S)
layers = re.findall(r'\(layer "([^"]+)"\s*\(type "([^"]*)"\)\s*(?:\(color "[^"]*"\)\s*)?\(thickness ([\d.]+)\)(?:\s*\(material "([^"]*)"\))?', st.group(1)) if st else []
thick = re.search(r"\(general\s*\(thickness ([\d.]+)\)", txt)
fin = re.search(r'\(copper_finish "([^"]+)"\)', txt)
bb = b.GetBoardEdgesBoundingBox()
ew = max([T(d.GetWidth()) for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts] or [0.0])   # the box includes the line width
holes = sum(1 for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts and d.GetShape() == pcbnew.SHAPE_T_CIRCLE)
vias = sum(1 for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T)
with open(os.path.join(D, "FAB_NOTES.md"), "w", encoding="utf-8") as fh:
    fh.write('<!-- doc: title="Fabrication notes: %s (%s)" status=generated date=%s owner=%s -->\n'
             % (name, VENDOR, __import__("datetime").date.today().isoformat(), opt("--owner", "unassigned")))
    fh.write("# Fabrication notes: %s\n\n" % name)
    fh.write("| Item | Value |\n|---|---|\n")
    fh.write("| Board size | %.2f x %.2f mm (outline on Edge.Cuts; %d mounting holes drawn as cut-outs) |\n" % (T(bb.GetWidth()) - ew, T(bb.GetHeight()) - ew, holes))
    fh.write("| Layers | %d copper |\n" % len(cu))
    fh.write("| Finished thickness | %s mm |\n" % (thick.group(1) if thick else "see stack-up"))
    fh.write("| Copper finish | %s |\n" % (fin.group(1) if fin else "not set in the board file"))
    fh.write("| Vias | %d |\n" % vias)
    fh.write("| Assembled parts | %d (%d BOM lines) |\n\n" % (len(parts), len(groups)))
    if layers:
        fh.write("## Stack-up (from the board file; the board house may propose its equivalent for approval)\n\n")
        fh.write("| Layer | Type | Thickness (mm) | Material |\n|---|---|---|---|\n")
        for ln, ty, th, mat in layers:
            fh.write("| %s | %s | %s | %s |\n" % (ln, ty, th, mat))
        fh.write("\n")
    if opt("--notes"):
        fh.write("## Design notes\n\n" + re.sub(r"\A\s*<!--\s*doc:.*?-->\s*", "", open(opt("--notes"), encoding="utf-8").read(), flags=re.S) + "\n")
    else:
        fh.write("## Design notes\n\nNone given (--notes): state copper weight, via filling and capping, relaxed rules the "
                 "vendor must confirm, special parts and stencil, electrical test, and the export status.\n")
if PMAP:
    with open(os.path.join(D, "FAB_NOTES.md"), "a", encoding="utf-8") as fh:
        fh.write("\n## Parts substituted in this vendor's BOM (--part-map)\n\n| Ref | Design part | This order |\n|---|---|---|\n")
        for f in sorted((f for f in b.GetFootprints() if f.GetReference() in PMAP), key=lambda f: f.GetReference()):
            m = PMAP[f.GetReference()]
            fh.write("| %s | %s %s | %s %s %s |\n" % (f.GetReference(), _fld(f, MFF), _fld(f, PNF), m[MFF], m[PNF],
                                                       ("(%s)" % m[LCF]) if m[LCF] else ""))
print("wrote", D)
print("  gerbers and drill:", len(os.listdir(G)), "files; zip", os.path.basename(z))
print("  BOM %d lines, %d parts; placement %d parts" % (len(groups), len(parts), sum(1 for r in rows if r["Ref"] in refs)))
nopn = [k for k in groups if not k[3].strip()]
if nopn:
    print("  WARNING: %d BOM line(s) without a part number (%s): fab_ready.py 'parts'" % (len(nopn), PNF))
if VENDOR == "jlc" and any(not k[4].strip() for k in groups):
    print("  WARNING: BOM lines without an LCSC number (%s): JLC assembly needs one per line" % LCF)
