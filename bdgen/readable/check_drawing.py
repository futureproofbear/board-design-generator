"""Readability checks of the exported schematic PDF and its sheets (bdgen.readable).

    python -I -X utf8 check_drawing.py ROOT.kicad_sch ROOT.pdf [-v] [--lib NAME]

Run with a Python that has pymupdf (KiCad's own Python has none). --lib: the library name of the generated symbols
(the rail power symbol is NAME:RAIL; default GEN).

Counts, per page and in total:
  text   words that overlap other words (KiCad's duplicate text layer ignored; boxes as the PDF gives them,
         more than 0.8 pt both ways)
  w-text wire segments through a word (the word's ink box: the PDF box less its ascent and descent margins)
  w-body wire segments through a symbol body (the drawn outline of the unit, pins excluded, less 0.3 mm)
  t-body words on a symbol body other than its own pin names and numbers (a label or value over a part)
  cross  wire crossings (a horizontal and a vertical segment meeting inside both, not at an end of either)
  colin  collinear wire overlaps (two segments on one line sharing a length)
  frame  words outside the page frame
  w-box  wires running along a block's dashed frame (within 0.8 mm, more than 1 mm of length)
  j-miss a point where three or more connections meet on a wire (a tee, or three wire ends) without a junction dot
  4-way  a point where four or more connections meet (should be two tees)
  dangle a wire end that reaches no pin, other wire, label, power symbol, junction or no-connect
  grid   a wire end off the 1.27 mm grid
  detour a wire path (between pins, junctions, labels or bends that branch) longer than 1.5 times the distance
         between its ends, or one that turns back on itself (a U-turn)
  fill   (listed, not counted) the share of the drawable area (inside the frame's inner line, less the title
         block) covered by the drawn blocks: the dashed block frames, or on the overview and the power tree the
         sheet boxes and drawn boxes
  clear  words within 0.5 mm of the end of a pin of another net (the label of the pin's own net, and the symbol's
         own pin names and numbers, excepted), or within 0.5 mm of the page frame
Wires and bodies come from the .kicad_sch files (the root's sheet list gives each sheet's page), words from the PDF.
-v lists every finding.
"""
import math
import re
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kisch as K  # noqa: E402  (standalone: this script runs under another Python than the engine)

RAIL = "GEN:RAIL"      # set from --lib in main()

MM = 25.4 / 72
FRAME = 10.0


def xf(x, y, rot, mirror):
    """Library point -> sheet offset (KiCad: Y flipped, rotated, then mirrored)."""
    sx, sy = x, -y
    for _ in range((rot // 90) % 4):
        sx, sy = sy, -sx
    if mirror == "x":
        sy = -sy
    elif mirror == "y":
        sx = -sx
    return sx, sy


def _pts(node, key):
    return [(float(x[1]), float(x[2])) for x in K.find(node, key)]


def lib_bodies(root):
    """lib_id -> {unit: [points]} of the body graphics (pins excluded); lib_id -> its pin names and numbers."""
    out, names = {}, {}
    for ls in K.find(root, "lib_symbols"):
        for s in K.find(ls, "symbol"):
            lid = str(s[1])
            units = {}
            nm = names.setdefault(lid, set())
            for sub in K.find(s, "symbol"):
                for p in K.find(sub, "pin"):
                    for key in ("name", "number"):
                        for f in K.find(p, key):
                            t = str(f[1]).replace("~{", "").replace("}", "")
                            nm.update(t.split() + [t, t.replace(" ", "_")])
                m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
                u = int(m.group(1)) if m else 0
                pts = []
                for r in K.find(sub, "rectangle"):
                    pts += _pts(r, "start") + _pts(r, "end")
                for pl in K.find(sub, "polyline"):
                    for p in K.find(pl, "pts"):
                        pts += _pts(p, "xy")
                for c in K.find(sub, "circle"):
                    (cx, cy), = _pts(c, "center")
                    rad = float(K.find(c, "radius")[0][1])
                    pts += [(cx - rad, cy - rad), (cx + rad, cy + rad)]
                for a in K.find(sub, "arc"):
                    pts += _pts(a, "start") + _pts(a, "end") + _pts(a, "mid")
                units.setdefault(u, []).extend(pts)
            out[lid] = units
    return out, names


def sheet_geometry(path):
    root = K.parse(path.read_text(encoding="utf-8"))
    libs, names = lib_bodies(root)
    wires = []
    for w in K.find(root, "wire"):
        (a, b), (c, d) = _pts(K.find(w, "pts")[0], "xy")
        wires.append((a, b, c, d))
    bodies = []
    for s in K.find(root, "symbol"):
        lid = str(K.find(s, "lib_id")[0][1])
        at = K.find(s, "at")[0]
        x, y, rot = float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0
        mir = str(K.find(s, "mirror")[0][1]) if K.find(s, "mirror") else None
        unit = int(K.find(s, "unit")[0][1]) if K.find(s, "unit") else 1
        u = libs.get(lid, {})
        pts = u.get(0, []) + u.get(unit, [])
        if not pts:
            continue
        tp = [xf(px, py, rot, mir) for px, py in pts]
        ref = ""
        for p in K.find(s, "property"):
            if str(p[1]) == "Reference":
                ref = str(p[2])
        bodies.append((x + min(p[0] for p in tp), y + min(p[1] for p in tp),
                       x + max(p[0] for p in tp), y + max(p[1] for p in tp), ref or lid, names.get(lid, set())))
    boxes = []
    for r in K.find(root, "rectangle"):
        st = K.find(r, "stroke")
        if st and any(x[0] == "type" and str(x[1]) == "dash" for x in st[0] if isinstance(x, list)):
            (a, b), = _pts(r, "start")
            (c, d), = _pts(r, "end")
            boxes.append((min(a, c), min(b, d), max(a, c), max(b, d)))
    return wires, bodies, boxes


def _key(x, y):
    return (round(x * 100), round(y * 100))


def clearance(path, ws, pw, ph):
    """Words too close to another net's pin end or to the page frame (see the module notes)."""
    root = K.parse(path.read_text(encoding="utf-8"))
    lib_pins, names = {}, {}
    for ls in K.find(root, "lib_symbols"):
        for sy in K.find(ls, "symbol"):
            lid = str(sy[1])
            for sub in K.find(sy, "symbol"):
                m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
                u = int(m.group(1)) if m else 0
                for p in K.find(sub, "pin"):
                    at = K.find(p, "at")[0]
                    lib_pins.setdefault(lid, {}).setdefault(u, []).append((float(at[1]), float(at[2])))
                    for key in ("name", "number"):
                        for f in K.find(p, key):
                            t = str(f[1]).replace("~{", "").replace("}", "")
                            names.setdefault(lid, set()).update(t.split() + [t, t.replace(" ", "_")])
    par = {}

    def f(k):
        while par.setdefault(k, k) != k:
            par[k] = par[par[k]]
            k = par[k]
        return k
    wires = []
    for w in K.find(root, "wire"):
        (a, b), (c, d) = _pts(K.find(w, "pts")[0], "xy")
        wires.append((a, b, c, d))
        ka, kb = f(_key(a, b)), f(_key(c, d))
        par[ka] = kb
    pins = []          # (x, y, symbol names)
    named = []         # (text, x, y): labels and power symbols
    for sy in K.find(root, "symbol"):
        lid = str(K.find(sy, "lib_id")[0][1])
        at = K.find(sy, "at")[0]
        x, y, rot = float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0
        mir = str(K.find(sy, "mirror")[0][1]) if K.find(sy, "mirror") else None
        unit = int(K.find(sy, "unit")[0][1]) if K.find(sy, "unit") else 1
        own = set(names.get(lid, set()))
        for p in K.find(sy, "property"):
            if str(p[1]) in ("Reference", "Value"):
                own.update(str(p[2]).split())
        for px, py in lib_pins.get(lid, {}).get(0, []) + lib_pins.get(lid, {}).get(unit, []):
            ox, oy = xf(px, py, rot, mir)
            pins.append((round(x + ox, 2), round(y + oy, 2), own))
        if lid.startswith("power:") or lid == RAIL:
            val = next((str(p[2]) for p in K.find(sy, "property") if str(p[1]) == "Value"), "")
            named.append((val, x, y))
    for kind in ("label", "global_label", "hierarchical_label"):
        for lb in K.find(root, kind):
            at = K.find(lb, "at")[0]
            named.append((str(lb[1]), float(at[1]), float(at[2])))
    # points on the inside of a wire join it
    for px, py in [(p[0], p[1]) for p in pins] + [(n[1], n[2]) for n in named]:
        for a, b, c, d in wires:
            if min(a, c) - 0.01 <= px <= max(a, c) + 0.01 and min(b, d) - 0.01 <= py <= max(b, d) + 0.01:
                par[f(_key(px, py))] = f(_key(a, b))
    at_point = {}       # pins that meet (a part's pin and a power symbol's): each one's names count for all
    for px, py, own in pins:
        at_point.setdefault(_key(px, py), set()).update(own)
    pins = [(px, py, at_point[_key(px, py)]) for px, py, own in pins]
    out = []
    for w in ws:
        ink = (w[0] + 0.15, w[1] + 0.55, w[2] - 0.15, w[3] - 0.45)
        inner = FRAME + 2.0     # the inner line of KiCad's frame (the zone marks sit between the two lines)
        if ink[2] < inner or ink[3] < inner or ink[0] > pw - inner or ink[1] > ph - inner or                 (ink[0] > pw - FRAME - 112.0 and ink[1] > ph - FRAME - 34.0):
            continue            # the frame's own zone marks and the title block
        if ink[0] < inner + 0.5 or ink[1] < inner + 0.5 or ink[2] > pw - inner - 0.5 or ink[3] > ph - inner - 0.5:
            out.append(f"{w[4]!r} at {w[0]:.1f},{w[1]:.1f} within 0.5 mm of the page frame")
            continue
        for px, py, own in pins:
            dx = max(ink[0] - px, px - ink[2], 0.0)
            dy = max(ink[1] - py, py - ink[3], 0.0)
            if dx * dx + dy * dy > 0.25 or w[4] in own:
                continue
            comp = f(_key(px, py))
            if any(t.split()[0] == w[4] or w[4] in t for t, nx, ny in named
                   if f(_key(nx, ny)) == comp and abs(nx - px) + abs(ny - py) < 40):
                continue        # the pin's own net name
            out.append(f"{w[4]!r} at {w[0]:.1f},{w[1]:.1f} within 0.5 mm of a pin end at {px:.2f},{py:.2f}")
            break
    return out


def fill(path, pw, ph):
    """Share of the drawable area covered by the blocks (1 mm raster) and the share of each quarter of it."""
    root = K.parse(path.read_text(encoding="utf-8"))
    rects = []
    for r in K.find(root, "rectangle"):
        (a, b), = _pts(r, "start")
        (c, d), = _pts(r, "end")
        rects.append((min(a, c), min(b, d), max(a, c), max(b, d)))
    for sh in K.find(root, "sheet"):
        (x, y), = _pts(sh, "at")
        sz = K.find(sh, "size")[0]
        rects.append((x, y, x + float(sz[1]), y + float(sz[2])))
    x0, y0, x1, y1 = FRAME + 2, FRAME + 2, pw - FRAME - 2, ph - FRAME - 2
    tb = (pw - FRAME - 112.0, ph - FRAME - 34.0)
    tot = cov = 0
    quad = [[0, 0] for _ in range(4)]
    for gx in range(int(x0), int(x1)):
        for gy in range(int(y0), int(y1)):
            cx, cy = gx + 0.5, gy + 0.5
            if cx > tb[0] and cy > tb[1]:
                continue
            tot += 1
            q = (cx > (x0 + x1) / 2) + 2 * (cy > (y0 + y1) / 2)
            quad[q][0] += 1
            if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rects):
                cov += 1
                quad[q][1] += 1
    return cov / tot, [c / t for t, c in quad]


def junction_checks(path):
    """Junction dots, four-way joins, dangling wire ends and off-grid wires of one sheet."""
    root = K.parse(path.read_text(encoding="utf-8"))
    lib_pins = {}
    for ls in K.find(root, "lib_symbols"):
        for sy in K.find(ls, "symbol"):
            lid = str(sy[1])
            for sub in K.find(sy, "symbol"):
                m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
                u = int(m.group(1)) if m else 0
                for p in K.find(sub, "pin"):
                    at = K.find(p, "at")[0]
                    lib_pins.setdefault(lid, {}).setdefault(u, []).append((float(at[1]), float(at[2])))
    wires = [tuple(v for xy in _pts(K.find(w, "pts")[0], "xy") for v in xy) for w in K.find(root, "wire")]
    other = {}          # point -> count of pins, labels, power pins, no-connects there
    for sy in K.find(root, "symbol"):
        lid = str(K.find(sy, "lib_id")[0][1])
        at = K.find(sy, "at")[0]
        x, y, rot = float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0
        mir = str(K.find(sy, "mirror")[0][1]) if K.find(sy, "mirror") else None
        unit = int(K.find(sy, "unit")[0][1]) if K.find(sy, "unit") else 1
        for px, py in lib_pins.get(lid, {}).get(0, []) + lib_pins.get(lid, {}).get(unit, []):
            ox, oy = xf(px, py, rot, mir)
            k = _key(x + ox, y + oy)
            other[k] = other.get(k, 0) + 1
    marks = set()       # labels and no-connects: they end a wire but are not a branch of it
    for kind in ("label", "global_label", "hierarchical_label", "no_connect"):
        for lb in K.find(root, kind):
            at = K.find(lb, "at")[0]
            marks.add(_key(float(at[1]), float(at[2])))
    juncs = {_key(*_pts(j, "at")[0]) for j in K.find(root, "junction")}
    ends = {}
    for a, b, c, d in wires:
        for k in (_key(a, b), _key(c, d)):
            ends[k] = ends.get(k, 0) + 1
    miss, four, dangle, grid = [], [], [], []
    for k, n in ends.items():
        x, y = k[0] / 100, k[1] / 100
        through = sum(1 for a, b, c, d in wires if (abs(b - d) < 1e-3 and abs(y - b) < 0.01 and min(a, c) + 0.01 < x < max(a, c) - 0.01)
                      or (abs(a - c) < 1e-3 and abs(x - a) < 0.01 and min(b, d) + 0.01 < y < max(b, d) - 0.01))
        deg = n + 2 * through + other.get(k, 0)
        if deg >= 3 and k not in juncs:
            miss.append(f"no junction at {x:.2f},{y:.2f} ({deg} connections)")
        if deg >= 4:
            four.append(f"{deg}-way join at {x:.2f},{y:.2f}")
        if deg == 1 and k not in marks:
            dangle.append(f"dangling wire end at {x:.2f},{y:.2f}")
        for v in (x, y):
            if abs(v / 1.27 - round(v / 1.27)) > 0.01:
                grid.append(f"wire end off the grid at {x:.2f},{y:.2f}")
                break
    return miss, four, dangle, grid


def detours(path):
    """Wire paths: chains of wires through points where exactly two wire ends meet and nothing else."""
    root = K.parse(path.read_text(encoding="utf-8"))
    wires = [tuple(round(v, 2) for xy in _pts(K.find(w, "pts")[0], "xy") for v in xy) for w in K.find(root, "wire")]
    stops = set()
    for kind in ("label", "global_label", "hierarchical_label", "no_connect", "junction"):
        for lb in K.find(root, kind):
            stops.add(_key(*_pts(lb, "at")[0]))
    for sy in K.find(root, "symbol"):       # power symbols and flags stop a path at their pin
        lid = str(K.find(sy, "lib_id")[0][1])
        if lid.startswith("power:") or lid == RAIL:
            at = K.find(sy, "at")[0]
            stops.add(_key(float(at[1]), float(at[2])))
    ends = {}
    for i, (a, b, c, d) in enumerate(wires):
        for k in (_key(a, b), _key(c, d)):
            ends.setdefault(k, []).append(i)
    used, out = set(), []

    def through(k):
        return len(ends.get(k, [])) == 2 and k not in stops
    for i in range(len(wires)):
        if i in used:
            continue
        # walk both ways from wire i to the path's ends
        chain, pts = [i], None
        a, b, c, d = wires[i]
        left, right = _key(a, b), _key(c, d)
        seq = [left, right]
        for side in (0, 1):
            k = seq[0] if side == 0 else seq[-1]
            prev = i
            while through(k):
                nxt = [j for j in ends[k] if j != prev][0]
                if nxt in chain:
                    break
                chain.append(nxt)
                a, b, c, d = wires[nxt]
                k2 = _key(c, d) if _key(a, b) == k else _key(a, b)
                if side == 0:
                    seq.insert(0, k2)
                else:
                    seq.append(k2)
                prev, k = nxt, k2
        used.update(chain)
        if len(seq) < 3:
            continue
        length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(seq, seq[1:])) / 100
        man = (abs(seq[0][0] - seq[-1][0]) + abs(seq[0][1] - seq[-1][1])) / 100
        dirs = []
        for p, q in zip(seq, seq[1:]):
            dirs.append(((q[0] > p[0]) - (q[0] < p[0]), (q[1] > p[1]) - (q[1] < p[1])))
        uturn = any(d1 == (-d3[0], -d3[1]) for d1, d3 in zip(dirs, dirs[2:]))
        if length > 1.5 * man + 0.01 or uturn:
            out.append(f"path {seq[0][0] / 100:.2f},{seq[0][1] / 100:.2f} -> {seq[-1][0] / 100:.2f},{seq[-1][1] / 100:.2f}: "
                       f"{length:.1f} mm for {man:.1f} mm{' (U-turn)' if uturn else ''}")
    return out


def along(wires, boxes):
    out = []
    for a, b, c, d in wires:
        x0, y0, x1, y1 = min(a, c), min(b, d), max(a, c), max(b, d)
        for bx0, by0, bx1, by1 in boxes:
            if abs(y0 - y1) < 1e-3:
                for e in (by0, by1):
                    if abs(y0 - e) < 0.8 and min(x1, bx1) - max(x0, bx0) > 1.0:
                        out.append(f"wire {x0:.2f},{y0:.2f}-{x1:.2f} along a frame")
            elif abs(x0 - x1) < 1e-3:
                for e in (bx0, bx1):
                    if abs(x0 - e) < 0.8 and min(y1, by1) - max(y0, by0) > 1.0:
                        out.append(f"wire {x0:.2f},{y0:.2f}-{y1:.2f} along a frame")
    return out


def pages_of(root_path):
    """[(page number, sheet file)] from the root sheet."""
    text = root_path.read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r'\(property "Sheetfile" "([^"]+)".*?\(page "(\d+)"\)', text, re.S):
        out.append((int(m.group(2)), root_path.parent / m.group(1)))
    return out


def words(page):
    ws, seen = [], set()
    for w in page.get_text("words"):
        if not w[4].strip():
            continue
        k = (round(w[0]), round(w[1]), w[4])
        if k in seen:
            continue
        seen.add(k)
        ws.append((w[0] * MM, w[1] * MM, w[2] * MM, w[3] * MM, w[4]))
    return ws


def text_overlaps(ws):
    out = []
    t = 0.8 * MM
    for a in range(len(ws)):
        x0, y0, x1, y1, s = ws[a]
        for b in range(a + 1, len(ws)):
            X0, Y0, X1, Y1, S = ws[b]
            if min(x1, X1) - max(x0, X0) > t and min(y1, Y1) - max(y0, Y0) > t and \
                    not (s == S and abs(x0 - X0) < 0.5 and abs(y0 - Y0) < 0.5):
                out.append(f"{s!r} / {S!r} at {x0:.1f},{y0:.1f}")
    return out


def seg_box(a, b, c, d):
    return min(a, c), min(b, d), max(a, c), max(b, d)


def hits(w, bx):
    return bx[0] < bx[2] and bx[1] < bx[3] and w[0] <= bx[2] and bx[0] <= w[2] and w[1] <= bx[3] and bx[1] <= w[3]


def wire_checks(wires, bodies, ws):
    wt, wb, cr, co, tb = [], [], [], [], []
    segs = [seg_box(*w) for w in wires]
    for s in segs:
        for x0, y0, x1, y1, t in ws:
            ink = (x0 + 0.15, y0 + 0.55, x1 - 0.15, y1 - 0.45)
            if hits(s, ink):
                wt.append(f"wire {s[0]:.2f},{s[1]:.2f}-{s[2]:.2f},{s[3]:.2f} through {t!r}")
        for x0, y0, x1, y1, ref, nm in bodies:
            inner = (x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)
            if hits(s, inner):
                wb.append(f"wire {s[0]:.2f},{s[1]:.2f}-{s[2]:.2f},{s[3]:.2f} through {ref}")
    for x0, y0, x1, y1, ref, nm in bodies:
        inner = (x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)
        for w in ws:
            ink = (w[0] + 0.15, w[1] + 0.55, w[2] - 0.15, w[3] - 0.45)
            if w[4] not in nm and inner[0] < ink[2] and ink[0] < inner[2] and inner[1] < ink[3] and ink[1] < inner[3]:
                tb.append(f"{w[4]!r} over {ref}")
    hs = [s for s in segs if abs(s[1] - s[3]) < 1e-3 and s[2] - s[0] > 1e-3]
    vs = [s for s in segs if abs(s[0] - s[2]) < 1e-3 and s[3] - s[1] > 1e-3]
    e = 1e-3
    for h in hs:
        for v in vs:
            if h[0] + e < v[0] < h[2] - e and v[1] + e < h[1] < v[3] - e:
                cr.append(f"crossing at {v[0]:.2f},{h[1]:.2f}")
    for grp, ax in ((hs, 1), (vs, 0)):
        lines = {}
        for s in grp:
            lines.setdefault(round(s[ax], 3), []).append((s[1 - ax], s[3 - ax]))
        for k, iv in lines.items():
            iv.sort()
            for i in range(len(iv)):
                for j in range(i + 1, len(iv)):
                    if iv[j][0] >= iv[i][1] - e:
                        break
                    co.append(f"collinear overlap on {'y' if ax else 'x'}={k:.2f}")
    return wt, wb, cr, co, tb


def main():
    root = Path(sys.argv[1])
    doc = pymupdf.open(sys.argv[2])
    verbose = "-v" in sys.argv
    global RAIL
    if "--lib" in sys.argv:
        RAIL = sys.argv[sys.argv.index("--lib") + 1] + ":RAIL"
    sheets = dict(pages_of(root))
    tot = {k: 0 for k in ("text", "w-text", "w-body", "t-body", "cross", "colin", "w-box", "frame", "clear", "j-miss",
                          "4-way", "dangle", "grid", "detour")}
    print(f"{'page':>4} {'sheet':18} " + " ".join(f"{k:>6}" for k in tot))
    for i, page in enumerate(doc):
        no = i + 1
        ws = words(page)
        pw, ph = page.rect.width * MM, page.rect.height * MM
        res = {"text": text_overlaps(ws),
               "frame": [f"{w[4]!r} at {w[0]:.1f},{w[1]:.1f}" for w in ws
                         if w[0] < FRAME - 0.5 or w[1] < FRAME - 0.5 or w[2] > pw - FRAME + 0.5
                         or w[3] > ph - FRAME + 0.5]}
        name = "(root)"
        if no in sheets:
            name = sheets[no].stem
            wires, bodies, frames = sheet_geometry(sheets[no])
            res["w-box"] = along(wires, frames)
            res["clear"] = clearance(sheets[no], ws, pw, ph)
            res["j-miss"], res["4-way"], res["dangle"], res["grid"] = junction_checks(sheets[no])
            res["detour"] = detours(sheets[no])
            res["w-text"], res["w-body"], res["cross"], res["colin"], res["t-body"] = wire_checks(wires, bodies, ws)
        for k in tot:
            tot[k] += len(res.get(k, []))
        if any(res.get(k) for k in tot):
            print(f"{no:4d} {name[:18]:18} " + " ".join(f"{len(res.get(k, [])):6d}" for k in tot))
            if verbose:
                for k in tot:
                    for m in res.get(k, []):
                        print(f"       {k}: {m}")
    print(f"{'':4} {'total':18} " + " ".join(f"{v:6d}" for v in tot.values()))
    print("fill per page (share of the drawable area; quarters TL TR BL BR):")
    fills = []
    for no, path in sorted(sheets.items()):
        pg = doc[no - 1]
        f_, q = fill(path, pg.rect.width * MM, pg.rect.height * MM)
        fills.append(f_)
        print(f"{no:4d} {path.stem[:18]:18} {100 * f_:5.0f} %   " + " ".join(f"{100 * v:4.0f}" for v in q))
    f_, q = fill(root, doc[0].rect.width * MM, doc[0].rect.height * MM)
    fills.append(f_)
    print(f"{1:4d} {'(root)':18} {100 * f_:5.0f} %   " + " ".join(f"{100 * v:4.0f}" for v in q))
    print(f"     mean fill {100 * sum(fills) / len(fills):.0f} %, lowest {100 * min(fills):.0f} %")


if __name__ == "__main__":
    main()
