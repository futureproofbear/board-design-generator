"""Pages of the readable schematic: one A3 page per function, the circuits of a page drawn as blocks (a heading, a
dashed frame, the circuit wired inside), blocks packed in columns, signals between the blocks of a page routed as
wires, labels only where a signal leaves the page.

The unit's plan (plan.PLAN) lists the pages in order; each page names its blocks by the group they come from (topic and
the start of the group title, bridge.groups) and the recipe that draws them (RECIPES, plus the plan's own RECIPES).
Every record must land on exactly one page (build() checks it)."""

import re

from . import draw as D
from . import kisch as K
from . import recipes as R
from . import styles

G, GRID = D.G, D.GRID
X0, Y0 = 16.0, 16.0                       # top left of the drawing area
X1, Y1 = D.PAGE_W - 13.0, D.PAGE_H - 14.0      # inside the frame's inner line (2 mm zone strip)
TBX, TBY = D.PAGE_W - D.FRAME - D.TB_W - 3, D.PAGE_H - D.FRAME - D.TB_H - 3


class Block:
    def __init__(self, title, cv, note=None, frame=True):
        self.title, self.cv, self.note, self.frame = title, cv, note, frame


def compose(name, title, blocks, cols=None):
    """A page from blocks: each block's heading (bold) and note above its circuit, a dashed frame around; blocks
    flow down a column and on to the next column. cols: optional list of block counts per column."""
    page = D.Canvas(name, title)
    x, y, colw = X0, Y0, 0.0
    placed = []
    items = []      # (block, heading canvas, heading height, content bbox, x, y, width, height) before the stretch
    col_i, in_col = 0, 0
    rows = any(b == "=" for b in blocks)
    rowh = 0.0
    for bi, b in enumerate(blocks):
        if b == "=":            # rows mode: a new row of blocks
            x, y = X0, y + rowh + 3.0
            rowh = 0.0
            continue
        if b is None:           # a column break
            if placed and y > Y0:
                x, y = x + colw + 5.0, Y0
                colw = 0.0
            continue
        bb = b.cv.bbox()
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        hw = max(w, getattr(b, "minw", 45.0))
        head = D.Canvas()
        hh = head.note(b.title, 0, 0, hw, 1.8, True) + 1.0
        if b.note:
            hh += head.note(b.note, 0, hh, hw, NOTE_SIZE) + 0.5
        need = hh + h + 8.0        # (the frame 3 mm under the circuit: no wire along it)
        new_col = False
        if rows:
            items.append([b, head, hh, bb, x, y, max(w, hw) + 5.0, need])
            if x + max(w, hw) + 5.0 > X1 or y + need > Y1 + 1 or (x + max(w, hw) > TBX and y + need > TBY):
                print(f"  {name}: block '{b.title[:40]}' does not fit ({x:.0f},{y:.0f} {max(w, hw):.0f} x {need:.0f})")
            placed.append((b.title, x, y, max(w, hw) + 5.0, need))
            x += max(w, hw) + 9.0
            rowh = max(rowh, need)
            continue
        if cols:
            if in_col >= cols[col_i]:
                new_col = True
        else:
            bottom = TBY if x + max(w, hw) > TBX else Y1
            if y + need > bottom and y > Y0:
                new_col = True
        if new_col and not cols and x + colw + 5.0 + max(w, hw) + 5.0 > X1:
            # no room for another column: under the column it fits (a small block such as the ERC flags)
            for cx in sorted({p[1] for p in placed}):
                inc = [p for p in placed if abs(p[1] - cx) < 0.01]
                cw = max(p[3] for p in inc)
                cy = max(p[2] + p[4] for p in inc) + 3.0
                if max(w, hw) + 5.0 <= cw + 0.01 and cy + need <= (TBY if cx + max(w, hw) > TBX else Y1):
                    items.append([b, head, hh, bb, cx, cy, max(w, hw) + 5.0, need])
                    placed.append((b.title, cx, cy, max(w, hw) + 5.0, need))
                    break
            else:
                cx = None
            if cx is not None:
                continue
        if new_col:
            x, y = x + colw + 5.0, Y0
            colw = 0.0
            col_i += 1
            in_col = 0
        items.append([b, head, hh, bb, x, y, max(w, hw) + 5.0, need])
        if x + max(w, hw) + 5.0 > X1 or y + need > Y1 + 1 or (x + max(w, hw) > TBX and y + need > TBY):
            print(f"  {name}: block '{b.title[:40]}' does not fit ({x:.0f},{y:.0f} {max(w, hw):.0f} x {need:.0f})")
        placed.append((b.title, x, y, max(w, hw) + 5.0, need))
        import os
        if os.environ.get("SCH_SIZES"):
            print(f"    size {name}: {b.title[:45]:45s} {w:6.0f} x {h:5.0f} at {x:5.0f},{y:5.0f}")
        y += need + 3.0
        colw = max(colw, max(w, hw) + 5.0)
        in_col += 1
    _align(items, rows)
    for b, head, hh, bb, fx, fy, fw, fh in items:
        # the heading at the frame's top left, the circuit under it (centred across the frame's width)
        cw, ch = bb[2] - bb[0], bb[3] - bb[1]
        bx, by = D.sn(fx + 2.5), D.sn(fy + 2.0)
        page.merge(head, bx, by)
        top = by + hh + 2.0
        cx = fx + 2.5 + max(0.0, (fw - 5.0 - cw) / 2)
        cy = top
        page.merge(b.cv, D.sn(cx) - bb[0], D.sn(cy) - bb[1])
        if b.frame:
            page.frame(fx, fy, fx + fw, fy + fh - 1.0)
    page.placed = placed
    return page


GAP_X, GAP_Y = 5.0, 3.0


def _align(items, rows):
    """Frames fit their circuits (owner review 2026-12-10: no small circuit floating in a page-sized box): the blocks
    of a column share the column's width, the blocks of a row the row's height, so the frames line up; nothing is
    stretched to fill the page (sparse pages are merged in plan.py instead)."""
    key = 5 if rows else 4
    lines = {}
    for it in items:
        lines.setdefault(round(it[key], 2), []).append(it)
    # a page a little too wide: frames shrink to their circuits (1 mm each side) and the gaps close up
    tight = lambda it: max(it[3][2] - it[3][0], it[1].bbox()[2] - it[1].bbox()[0] if it[1].texts else 0.0) + 1.0
    if rows:
        for line in lines.values():
            line.sort(key=lambda it: it[4])
            if line[-1][4] + line[-1][6] > X1:
                x = X0
                for it in line:
                    it[4], it[6] = x, min(it[6], tight(it))
                    x += it[6] + 2.0
    else:
        cols = [lines[k] for k in sorted(lines)]
        if cols and cols[-1][0][4] + max(it[6] for it in cols[-1]) > X1:
            x = X0
            for col in cols:
                w = max(min(it[6], tight(it)) for it in col)
                for it in col:
                    it[4], it[6] = x, w
                x += w + 1.5
    for line in lines.values():
        if rows:
            h = max(it[7] for it in line)
            for it in line:
                it[7] = h
        else:
            w = max(it[6] for it in line)
            for it in line:
                # (a block beside the title block keeps its own width)
                it[6] = w if it[4] + w <= TBX or it[5] + it[7] <= TBY else it[6]


# ------------------------------------------------------------------ callouts
CALLOUT_W = 48.0        # mm, the width a callout wraps at
NOTE_SIZE = 1.5         # notes and callouts a little larger than the 1.27 mm fields: plain to read on a screen


def place_callout(cv, ref, text):
    """A short note next to part ref of a block: the closest place (to the part's outline) where the wrapped text
    keeps 0.8 mm from every body, pin, text, label, power symbol, port room and wire of the block."""
    it = next((i for i in cv.insts if i.rec["ref"] == ref), None)
    if it is None:
        raise SystemExit(f"callout: no part {ref} in its block")
    ob = it.outline()
    for t, x, y, j in it.fields:
        fb = D.text_box(t, x, y, j, valign="center")
        ob = (min(ob[0], fb[0]), min(ob[1], fb[1]), max(ob[2], fb[2]), max(ob[3], fb[3]))
    probe = D.Canvas()
    h = probe.note(text, 0, 0, CALLOUT_W, NOTE_SIZE)
    w = max(D.text_box(s, x, y, j, z)[2] for s, x, y, z, bd, j in probe.texts)
    obst = [b for k, b, o in cv.boxes(with_wires=True)]
    bb = cv.bbox()

    def clear(x, y):
        tb = (x, y - 0.2, x + w, y + h)
        return not any(D.overlap(tb, b, -0.8) for b in obst)

    def gap(x, y):
        dx = max(ob[0] - (x + w), x - ob[2], 0.0)
        dy = max(ob[1] - (y + h), y - ob[3], 0.0)
        return dx + dy + (0.0 if bb[0] <= x and x + w <= bb[2] and bb[1] <= y and y + h <= bb[3] else 4.0)
    cands = []
    for gx in range(int((bb[0] - w - 8) // G), int((bb[2] + 8) // G) + 1):
        for gy in range(int((bb[1] - h - 6) // G), int((bb[3] + 8) // G) + 1):
            cands.append((gap(gx * G, gy * G), gx * G, gy * G))
    cands.sort()
    for g, x, y in cands:
        if clear(x, y):
            cv.note(text, x, y, CALLOUT_W, NOTE_SIZE)
            return
    raise SystemExit(f"callout: no room next to {ref}")


# ------------------------------------------------------------------ generic drawing of a group
def ic_recs(recs):
    return [r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 2]


ROW_W = 370.0           # mm: ICs of a group side by side up to this width, then a new row


def generic(recs, stack=False, **kw):
    """ICs of the records each with its two-pin parts (a part goes with the first IC that has one of its nets on a
    pin), the ICs side by side; the parts left over in rows under them."""
    ics = ic_recs(recs)
    if not ics:                 # passive parts only: drawn as a line (recipes.chain), not as islands of symbols
        return R.chain(recs, route=kw.get("port_route", True))
    cv = D.Canvas()
    rest = [r for r in recs if r not in ics]
    x, y0 = 0.0, 0.0
    loose = []
    owner = {}
    for k, ic in enumerate(ics):
        for n in ic["nets"].values():
            if n and n != "GND":
                owner.setdefault(n, set()).add(k)
    for k, ic in enumerate(ics):
        icn = {n for n in ic["nets"].values() if n and n != "GND"}
        mine = []
        grow = True
        while grow:
            grow = False
            for r in list(rest):
                rn = {n for n in r["nets"].values() if n and n != "GND"}
                if rn & icn:
                    mine.append(r)
                    rest.remove(r)
                    # the part's other nets join, unless another IC of the group has them
                    via = r["sym"].lib_id.split(":")[1] in ("L", "FerriteBead", "NetTie_2")
                    icn |= {n for n in rn if not (owner.get(n, set()) - {k}) and (via or not K.is_power(n))}
                    grow = True
        blk = R.IcBlock(ic, mine, **kw)
        loose += blk.loose
        bb = blk.cv.bbox()
        if stack:
            cb = cv.bbox() if cv.insts else (0, 0, 0, -6.0)
            cv.merge(blk.cv, -bb[0], cb[3] + 6.0 - bb[1])
        else:
            if x > 0 and x + bb[2] - bb[0] > ROW_W:      # the row is full: the next IC starts a row under it
                cb = cv.bbox()
                x, y0 = 0.0, cb[3] + 6.0
            cv.merge(blk.cv, x - bb[0], y0 - bb[1])
            x += bb[2] - bb[0] + 8.0
    loose += rest
    if loose and kw.get("pulls_apart"):
        pulls = [r for r in loose if len(r["sym"].unit_pins(r["unit"])) == 2 and r["sym"].lib_id == "Device:R"
                 and sum(1 for n in r["nets"].values() if n and K.is_power(n)) == 1]
        if pulls:
            loose = [r for r in loose if r not in pulls]
            pa = R.pull_array(pulls)
            bb, pb = cv.bbox(), pa.bbox()
            cv.merge(pa, bb[0] - pb[0], bb[3] + 6.0 - pb[1])
    if loose:
        # the parts left over (between nets of several ICs, or rail to rail) drawn as lines too, not as islands
        bb = cv.bbox() if cv.insts else (0, 0, 0, -6)
        lc = R.chain(loose, route=kw.get("port_route", True))
        lb = lc.bbox()
        cv.merge(lc, bb[0] - lb[0], bb[3] + 6.0 - lb[1])
    return cv


def by_group(groups, topic, start):
    hit = [g for g in groups if g.topic == topic and (g.title or "").startswith(start)]
    if len(hit) != 1:
        raise SystemExit(f"group {topic}/{start}: {len(hit)} matches")
    return hit[0]


# ------------------------------------------------------------------ building every page
def rec_nets(r):
    return {n for n in r["nets"].values() if n}


def bulk(recs):
    """Capacitors of rails to GND: one bank per rail."""
    cv = D.Canvas()
    by = {}
    other = []
    for r in recs:
        ns = rec_nets(r)
        if len(r["sym"].unit_pins(r["unit"])) == 2 and "GND" in ns and len(ns) == 2:
            # (to GND from a rail, or from a plain net such as CHASSIS: a bank with the net's label)
            by.setdefault((ns - {"GND"}).pop(), []).append(r)
        else:
            other.append(r)
    y = 0.0
    for rail, caps in by.items():
        w, h = R.bank(cv, rail, caps, 0, y, cols=6 if K.is_power(rail) else 5)
        y += h + 2 * GRID
    if other:
        R.loose(cv, other, 0, y)
    return cv


def pads(recs):
    cv = D.Canvas()
    R.loose(cv, recs, 0, 0, maxw=60)
    return cv


def conn_series(recs):
    """A connector with its in-line parts (AC capacitors) as an array beside it, joined by wires."""
    cv = D.Canvas()
    conn = [r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 3]
    rest = [r for r in recs if r not in conn]
    blk = R.IcBlock(conn[0], [])
    sa = R.series_array(rest, rows_per_col=8)
    sb = sa.bbox()
    cv.merge(sa, -sb[0], 0)
    bb = blk.cv.bbox()
    cv.merge(blk.cv, (sb[2] - sb[0]) + 20.0 - bb[0], -bb[1])
    return cv


def buck_1v0(recs):
    """TPS62870-Q1 core buck (generic drawing) with its compensation drawn as TI SLVSFJ3E Fig. 9-1 shows it: from COMP
    the CC2 capacitor up to GOSNS, the RZ + CC series to GOSNS beside it, and the GOSNS line ending in the net tie
    to GND at the load."""
    ic = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 3)
    nets = set(ic["nets"].values())
    comp = next(n for n in nets if n and n.startswith("COMP_"))
    gos = next(n for n in nets if n and n.startswith("GOSNS"))
    mine = [r for r in recs if r is not ic and len(r["sym"].unit_pins(r["unit"])) == 2
            and (set(r["nets"].values()) & {gos} or (comp in r["nets"].values()))]
    rest = [r for r in recs if r not in mine]
    cv = generic(rest, bank_pos="below", skip={comp, gos})
    it = next(i for i in cv.insts if i.rec is ic)
    xg, yg, _ = it.p("GOSNS")
    xc, yc, _ = it.p("COMP")
    cc2 = next(r for r in mine if set(r["nets"].values()) == {comp, gos})
    rz = next(r for r in mine if comp in r["nets"].values() and r is not cc2)
    rc = R.other(rz, comp)
    cc = next(r for r in mine if set(r["nets"].values()) == {rc, gos})
    nt = next(r for r in mine if set(r["nets"].values()) == {gos, "GND"})
    xa = xc + 3 * GRID
    _, f = R.place2(cv, cc2, R.pin_of(cc2, comp), xa, yc, (0, -1), "right")
    cv.wire(gos, f, (xa, yg))
    cv.wire(comp, (xc, yc), (xa, yc))
    xb = xa + 9 * GRID
    _, fr = R.place2(cv, rz, R.pin_of(rz, comp), xb, yc, (1, 0), "hz")
    cv.wire(comp, (xa, yc), (xb, yc))
    xcc = fr[0] + 7 * GRID
    cv.wire(rc, fr, (xcc, yc))
    _, fc = R.place2(cv, cc, R.pin_of(cc, rc), xcc, yc, (0, -1), "right")
    cv.wire(gos, fc, (xcc, yg))
    xn = xcc + 8 * GRID
    cv.wire(gos, (xg, yg), (xn, yg))
    _, fn = R.place2(cv, nt, R.pin_of(nt, gos), xn, yg, (0, 1), "right")
    cv.power("GND", fn[0], fn[1], (0, 1))
    return cv


def boost(recs):
    """Non-synchronous boost (LM5156-Q1, TI SNVSBI7B typical application) drawn as a power stage to the
    right of the controller: VBUS input -> inductor -> switch node -> Schottky -> output line with the output
    capacitors and the feedback divider; the low-side FET on the switch node with its current-sense resistor to GND.
    GATE, CS and FB reach the controller as ports, which the page router wires. Parts are found by their nets: the
    inductor joins the input rail and the switch node, the FET drives the switch node, the diode joins the switch node
    and the output rail."""
    ic = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 3)
    by = {}
    for n in ("GATE", "CS", "FB"):
        by[n] = next(v for k, v in ic["nets"].items() if ic["sym"].pins[k][0] == n)
    gate, cs, fb = by["GATE"], by["CS"], by["FB"]
    fet = next(r for r in recs if r is not ic and gate in r["nets"].values())
    sw = next(n for k, n in fet["nets"].items() if fet["sym"].pins[k][0] == "D")
    ind = next(r for r in recs if r is not fet and sw in r["nets"].values() and re.match(r"Device:L", r["sym"].lib_id))
    vin = R.other(ind, sw)
    dio = next(r for r in recs if r not in (fet, ind) and sw in r["nets"].values())
    vout = R.other(dio, sw)
    rsense = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 2 and set(r["nets"].values()) == {cs, "GND"})
    rtop = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 2 and set(r["nets"].values()) == {vout, fb})
    rbot = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 2 and set(r["nets"].values()) == {fb, "GND"})
    couts = [r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 2 and re.match(r"Device:C", r["sym"].lib_id)
             and set(r["nets"].values()) == {vout, "GND"}]
    stage = [fet, ind, dio, rsense, rtop, rbot] + couts
    rest = [r for r in recs if r not in stage]
    cv = generic(rest, bank_pos="below", skip={gate, cs, fb})
    it = next(i for i in cv.insts if i.rec is ic)
    for n in (gate, cs, fb):
        x, y, _ = it.p(next(ic["sym"].pins[k][0] for k, v in ic["nets"].items() if v == n))
        cv.wire(n, (x, y), (x + 2 * GRID, y))
        cv.port(n, x + 2 * GRID, y, (1, 0))
    bb = cv.bbox()
    xg, yg, _ = it.p("GATE")
    # the FET: gate 14 grid right of the controller, at the GATE row
    probe = cv.sym(fet, 0, 0)
    gx, gy, _ = probe.p("G")
    dx, dy, _ = probe.p("D")
    sx, sy, _ = probe.p("S")
    cv.insts.remove(probe)
    ox, oy = D.sn(bb[2] + 14 * GRID - gx), D.sn(yg - gy)
    cv.sym(fet, ox, oy)
    gx, gy, dx, dy, sx, sy = gx + ox, gy + oy, dx + ox, dy + oy, sx + ox, sy + oy
    cv.port(gate, gx, gy, (-1, 0))
    # switch node line above the drain
    ysw = D.sn(dy - 3 * GRID)
    cv.wire(sw, (dx, dy), (dx, ysw))
    _, fl = R.place2(cv, ind, R.pin_of(ind, sw), dx - 3 * GRID, ysw, (-1, 0), "hz")
    cv.wire(sw, (dx - 3 * GRID, ysw), (dx, ysw))
    cv.power(vin, fl[0], fl[1], (0, -1))
    _, fd = R.place2(cv, dio, R.pin_of(dio, sw), dx + 3 * GRID, ysw, (1, 0), "hz")
    cv.wire(sw, (dx, ysw), (dx + 3 * GRID, ysw))
    # output line: capacitors, then the feedback divider, then the rail symbol
    x = fd[0]
    for c in couts:
        x += 5 * GRID
        cv.wire(vout, (x - 5 * GRID, ysw), (x, ysw))
        _, fc = R.place2(cv, c, R.pin_of(c, vout), x, ysw, (0, 1), "right")
        cv.power("GND", fc[0], fc[1], (0, 1))
    x += 6 * GRID
    cv.wire(vout, (x - 6 * GRID, ysw), (x, ysw))
    _, ft = R.place2(cv, rtop, R.pin_of(rtop, vout), x, ysw, (0, 1), "right")
    _, fbb = R.place2(cv, rbot, R.pin_of(rbot, fb), ft[0], ft[1] + 2 * GRID, (0, 1), "right")
    cv.wire(fb, ft, (ft[0], ft[1] + 2 * GRID))
    cv.power("GND", fbb[0], fbb[1], (0, 1))
    cv.wire(fb, (ft[0], ft[1] + GRID), (ft[0] - 2 * GRID, ft[1] + GRID))
    cv.port(fb, ft[0] - 2 * GRID, ft[1] + GRID, (-1, 0))
    cv.wire(vout, (x, ysw), (x + 4 * GRID, ysw))
    cv.power(vout, x + 4 * GRID, ysw, (0, -1))
    # current sense: source -> sense resistor to GND, CS taken off the source node
    _, fs = R.place2(cv, rsense, R.pin_of(rsense, cs), sx, sy + 2 * GRID, (0, 1), "right")
    cv.wire(cs, (sx, sy), (sx, sy + 2 * GRID))
    cv.power("GND", fs[0], fs[1], (0, 1))
    cv.wire(cs, (sx, sy + GRID), (sx - 3 * GRID, sy + GRID))
    cv.port(cs, sx - 3 * GRID, sy + GRID, (-1, 0))
    return cv


def rfports(recs):
    """RF ports with population links. Per port net: the SMP on the right (centre pin from the node,
    shield to GND), a vertical node bus, and each 0 ohm link as a row into the bus from its source net, which is
    labelled at the row's left end (the links pick the build: B, B-split or H)."""
    cv = D.Canvas()
    smps = [r for r in recs if r["ref"].startswith("J")]
    links = [r for r in recs if r not in smps]
    y = 0.0
    for j in sorted(smps, key=lambda r: r["ref"]):
        pins = list(j["sym"].unit_pins(j["unit"]))
        centre = next(p for p in pins if j["nets"][p] != "GND")
        node = j["nets"][centre]
        shield = next(p for p in pins if p != centre)
        mine = [r for r in links if node in r["nets"].values()]
        x0 = 30 * GRID
        _, fj = R.place2(cv, j, centre, x0 + 4 * GRID, y, (1, 0), "hz")
        cv.wire(node, (x0, y), (x0 + 4 * GRID, y))
        cv.wire("GND", fj, (fj[0] + 2 * GRID, fj[1]))
        cv.power("GND", fj[0] + 2 * GRID, fj[1], (0, 1))
        yy = y
        for k, r in enumerate(mine):
            if k:
                yy = y + k * 5 * GRID
                cv.wire(node, (x0, yy - 5 * GRID), (x0, yy))
            src = R.other(r, node)
            _, fr = R.place2(cv, r, R.pin_of(r, node), x0 - 2 * GRID, yy, (-1, 0), "hz")
            cv.wire(node, (x0 - 2 * GRID, yy), (x0, yy))
            cv.wire(src, fr, (fr[0] - 2 * GRID, fr[1]))
            cv.port(src, fr[0] - 2 * GRID, fr[1], (-1, 0))
        y = yy + 9 * GRID
    return cv


def idiode(recs):
    """Ideal-diode controller (LM74700-Q1, TI SNOSD17 typical application) with its N-FET in the power
    path: the FET on a horizontal line above the controller, source to the input rail on the left, drain to the
    protected rail on the right, gate straight down to the controller's GATE pin."""
    ic = next(r for r in recs if any(p[0] == "GATE" for p in r["sym"].unit_pins(r["unit"]).values()))
    gate = next(v for k, v in ic["nets"].items() if ic["sym"].pins[k][0] == "GATE")
    fet = next(r for r in recs if r is not ic and gate in r["nets"].values())
    pn = {fet["sym"].pins[k][0]: k for k in fet["nets"]}
    src, drn = fet["nets"][pn["S"]], fet["nets"][pn["D"]]
    rest = [r for r in recs if r is not fet]
    cv = generic(rest, skip={gate})
    it = next(i for i in cv.insts if i.rec is ic)
    xg, yg, _ = it.p("GATE")
    pick = None
    for rot in (0, 90, 180, 270):
        for mir in (None, "x", "y"):
            probe = cv.sym(fet, 0, 0, rot, mirror=mir)
            g, sp, dp = probe.p(pn["G"]), probe.p(pn["S"]), probe.p(pn["D"])
            cv.insts.remove(probe)
            if g[2] == (0, 1) and sp[2] == (-1, 0) and dp[2] == (1, 0):
                pick = (rot, mir, g, sp, dp)
                break
            if g[2] == (0, 1) and sp[0] < dp[0] and pick is None:
                pick = (rot, mir, g, sp, dp)
        if pick and pick[3][2] == (-1, 0):
            break
    rot, mir, g, sp, dp = pick
    bb = cv.bbox()
    ytop = min(bb[1], yg) - 8 * GRID
    # the FET stands right of the controller's reference text (centred over GATE); its gate wire comes down there
    # and jogs to the GATE pin just above it
    xq = D.sn(xg + 12 * GRID)
    ox, oy = D.sn(xq - g[0]), D.sn(ytop - g[1])
    cv.sym(fet, ox, oy, rot, mirror=mir, fields="right")
    gx, gy = g[0] + ox, g[1] + oy
    sx, sy = sp[0] + ox, sp[1] + oy
    dx, dy = dp[0] + ox, dp[1] + oy
    yj = D.sn(yg - 2 * GRID)
    cv.wire(gate, (gx, gy), (gx, yj), (xg, yj), (xg, yg))
    ys = D.sn(min(sy, dy))
    if sy != ys:
        cv.wire(src, (sx, sy), (sx, ys))
    if dy != ys:
        cv.wire(drn, (dx, dy), (dx, ys))
    cv.wire(src, (sx, ys), (sx - 6 * GRID, ys))
    cv.port(src, sx - 6 * GRID, ys, (-1, 0))
    cv.wire(drn, (dx, ys), (dx + 6 * GRID, ys))
    cv.port(drn, dx + 6 * GRID, ys, (1, 0))
    return cv


RECIPES = {None: generic, "entry": generic, "chain": R.chain, "buck1v0": buck_1v0, "connseries": conn_series, "bulk": bulk, "pads": pads, "trip": R.trip, "socpwr": lambda recs: generic(recs, bank_by_note=True, bank_pos="right", side_cols=3), "right": lambda recs: generic(recs, bank_pos="right"), "line": R.line_iface, "cmc": R.cmc, "line_r": lambda recs: R.line_iface(recs, bank_pos="right"),
           "labels": lambda recs: generic(recs, port_route=False), "pulls": R.pull_array, "pulls14": lambda recs: R.pull_array(recs, rows_per_col=14), "series": R.series_array,
           "adc": lambda recs: generic(recs, rail_series=True), "stack": lambda recs: generic(recs, stack=True), "pullsapart": lambda recs: generic(recs, pulls_apart=True),
           "stackpulls": lambda recs: generic(recs, stack=True, pulls_apart=True),
           "buck": lambda recs: generic(recs, bank_pos="below"), "boost": boost,
           "rfports": rfports, "idiode": idiode, "socpwr_wide": lambda recs: generic(recs, bank_by_note=True, bank_pos="right", side_cols=8)}


# PWR_FLAG where each rail is really sourced (owner 2026-12-09): the connector pin that brings it in, or the part
# after which it is passive-fed (ferrite, shunt, inductor, series resistor). Only nets with power inputs (or power
# symbols, whose pins KiCad counts as power inputs) and no power output need one: every rail below. (page, net, part,
# pin): the flag stands on a short stub off the rail's wire next to that pin.
FLAG_SOURCES = []      # the unit's plan gives its own FLAG_SOURCES (see build)


def build(groups, plan):
    """Pages from the groups as plan.PLAN lays them out. plan: the unit's page plan (module or namespace): PLAN and
    optional LABEL_NETS, FLAG_SOURCES, EXTRA_NET_PINS, KEEP_GLOBAL, TITLES, STYLES, SOC_STYLE and RECIPES (recipe
    name -> function(recs) returning a Canvas, added to or replacing RECIPES)."""
    styles.apply(groups, getattr(plan, "STYLES", None), getattr(plan, "SOC_STYLE", ()))
    recipes = dict(RECIPES)
    recipes.update(getattr(plan, "RECIPES", {}))
    np = {}
    for g in groups:
        for r in g.recs:
            for p, n in r["nets"].items():
                if n:
                    np.setdefault(n, set()).add((r["ref"], p))
    # when only some pages are drawn, the nets' pins on the pages not drawn yet still count (a net that
    # goes on to another page keeps its label)
    for n, pins in getattr(plan, "EXTRA_NET_PINS", {}).items():
        np.setdefault(n, set()).update(pins)
    R.NET_PINS.clear()
    R.NET_PINS.update(np)
    used = {}
    pages = []
    page_recs = []
    for name, title, blocks in plan.PLAN:
        bl = []
        for blk in blocks:
            if blk == "|":
                bl.append(None)
                continue
            if blk == "=":
                bl.append("=")
                continue
            head, note, src, recipe, callouts = blk
            recs = []
            for s in src.split(" + "):
                topic, start = s.split("/", 1)
                g = by_group(groups, topic, start)
                if id(g) in used:
                    raise SystemExit(f"group {s} on two pages")
                used[id(g)] = name
                recs += g.recs
            bl.append((head, note, recs, recipe, callouts))
        page_recs.append((name, title, bl))
    missing = [g for g in groups if id(g) not in used]
    if missing:
        raise SystemExit(f"groups on no page: {missing}")
    # nets per page (from the parts) -> global nets
    net_pages = {}
    for name, title, bl in page_recs:
        ns = set()
        for b_ in bl:
            if b_ is None or b_ == "=":
                continue
            head, note, recs, recipe, callouts = b_
            for r in recs:
                ns |= rec_nets(r)
        for n in ns:
            net_pages.setdefault(n, set()).add(name)
    multi = {n for n, ps in net_pages.items() if len(ps) > 1 and not K.is_power(n)} | set(getattr(plan, "KEEP_GLOBAL", ()))
    D.GLOBAL_PAGES.clear()
    D.GLOBAL_PAGES.update({n: len(ps) for n, ps in net_pages.items()})
    for name, title, bl in page_recs:
        blocks = []
        for b_ in bl:
            if b_ is None or b_ == "=":
                blocks.append(b_)
                continue
            head, note, recs, recipe, callouts = b_
            fn = recipes.get(recipe, generic)
            bcv = fn(recs)
            for ref, text in callouts:
                place_callout(bcv, ref, text)
            blocks.append(Block(head, bcv, note))
        pg = compose(name, title, blocks)
        pg.display = getattr(plan, "TITLES", {}).get(name, title)     # title block only; the sheet name stays
        pg.flag_sources = [(n, ref, pin) for page, n, ref, pin in getattr(plan, "FLAG_SOURCES", FLAG_SOURCES)
                           if page == name]
        pg.label_nets = set(getattr(plan, "LABEL_NETS", {}).get(name, ()))
        pages.append(pg)
    return pages, multi


# ------------------------------------------------------------------ the project
def sheet_symbol(pg, x, y, w, h, page_no, show=True):
    u = K.uid("sheet", pg.name)
    return (f'\t(sheet (at {D.fmt(x)} {D.fmt(y)}) (size {D.fmt(w)} {D.fmt(h)}) (exclude_from_sim no) (in_bom yes) (on_board yes)'
            f' (dnp no) (stroke (width 0.3) (type solid)) (fill (color 255 255 225 1.0000)) (uuid {K.q(u)})\n'
            f'\t\t(property "Sheetname" {K.q(pg.title)} (at {D.fmt(x)} {D.fmt(y - 0.7)} 0){"" if show else " (hide yes)"}'
            f' (effects (font (size 1.5 1.5) (bold yes)) (justify left bottom)))\n'
            f'\t\t(property "Sheetfile" {K.q(pg.name + ".kicad_sch")} (at {D.fmt(x)} {D.fmt(y + h + 0.6)} 0) (hide yes)'
            f' (effects (font (size 1.27 1.27)) (justify left top)))\n'
            f'\t\t(instances (project {K.q(K.PROJECT)} (path {K.q("/" + K.uid("root"))} (page {K.q(str(page_no))}))))\n\t)\n')


def write_project(outdir, pages, root_items, title):
    import json
    outdir.mkdir(parents=True, exist_ok=True)
    for f in outdir.glob("*.kicad_sch"):
        f.unlink()
    D.TOTAL_PAGES[0] = len(pages) + 1
    for i, pg in enumerate(pages, start=2):
        (outdir / f"{pg.name}.kicad_sch").write_text(D.render(pg, None, i), encoding="utf-8")
    root = [f'(kicad_sch\n\t(version 20250610)\n\t(generator {K.q(K.GENERATOR)})\n\t(generator_version "1")\n'
            f'\t(uuid {K.q(K.uid("root"))})\n\t(paper "A3")\n\t(title_block\n\t\t(title {K.q(title)})\n'
            f'\t\t(date {K.q(D.DATE)})\n\t\t(rev {K.q(D.REV)})\n\t\t(company {K.q(K.COMPANY)})\n'
            f'{D.title_comments(1)}\t\t(comment 4 "Block diagram: each block is a page of the schematic")\n\t)\n'
            "\t(lib_symbols)\n"]
    root += root_items
    root.append('\t(sheet_instances (path "/" (page "1")))\n\t(embedded_fonts no)\n)\n')
    (outdir / f"{K.PROJECT}.kicad_sch").write_text("".join(root), encoding="utf-8")
    syms = {}
    for pg in pages:
        for it in pg.insts:
            syms[it.sym.lib_id] = it.sym
    syms[K.rail_symbol().lib_id] = K.rail_symbol()
    libs = sorted({s.split(":")[0] for s in syms} | {"power"})
    lib_txt = f'(kicad_symbol_lib\n\t(version 20241209)\n\t(generator {K.q(K.GENERATOR)})\n'
    for s in sorted((s for s in syms.values() if s.lib_id.startswith(K.LIB + ":")), key=lambda s: s.lib_id):
        lib_txt += "\t" + s.block.replace(f'(symbol "{K.LIB}:', '(symbol "', 1) + "\n"
    (outdir / K.lib_file()).write_text(lib_txt + ")\n", encoding="utf-8")
    rows = []
    for lib in libs:
        uri = "${KIPRJMOD}/" + K.lib_file() if lib == K.LIB else "${KICAD10_SYMBOL_DIR}/" + lib + ".kicad_sym"
        rows.append(f'\t(lib (name "{lib}") (type "KiCad") (uri "{uri}") (options "") (descr ""))')
    (outdir / "sym-lib-table").write_text("(sym_lib_table\n\t(version 7)\n" + "\n".join(rows) + "\n)\n", encoding="utf-8")
    fps = sorted({it.rec["footprint"].split(":")[0] for pg in pages for it in pg.insts if it.rec["footprint"]})
    rows = []
    for lib in fps:
        uri = K.FP_LIBS.get(lib, "${KICAD10_FOOTPRINT_DIR}/" + lib + ".pretty")
        rows.append(f'\t(lib (name "{lib}") (type "KiCad") (uri "{uri}") (options "") (descr ""))')
    (outdir / "fp-lib-table").write_text("(fp_lib_table\n\t(version 7)\n" + "\n".join(rows) + "\n)\n", encoding="utf-8")
    pro = outdir / f"{K.PROJECT}.kicad_pro"
    cfg = json.loads(pro.read_text(encoding="utf-8")) if pro.exists() else {
        "meta": {"filename": f"{K.PROJECT}.kicad_pro", "version": 3}, "schematic": {}, "boards": [], "sheets": []}
    dr = cfg.setdefault("schematic", {}).setdefault("drawing", {})
    dr.update({"intersheets_ref_show": True, "intersheets_ref_own_page": False, "intersheets_ref_short": False,
               "intersheets_ref_prefix": "[", "intersheets_ref_suffix": "]"})
    pro.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def finish_all(pages, multi, strict=True):
    """Route, label and check every page; returns {page: [problems]}."""
    report = {}
    for pg in pages:
        D.finish(pg, multi)
        report[pg.name] = D.check(pg)
    return report
