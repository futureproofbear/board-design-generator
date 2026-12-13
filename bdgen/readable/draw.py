"""Drawing engine of the readable schematic (bdgen.readable): pages drawn as integrated and readable as a person
would draw them (knowledge/schematic_generation.md).

A page is a Canvas: symbols placed at explicit positions, wires between their pins, power symbols for supplies,
labels only where a signal leaves the page (or where a wire would be unreadable). Circuits are drawn by the
recipes in recipes.py into a Canvas of their own (a block, at its own origin) and merged onto the
page; the page then routes the open ends ("ports") of a net that more than one block of the page carries with
real wires (a maze router on the 1.27 mm grid that never runs over a symbol, a text or another net's wire, and
crosses other wires only at right angles), and labels the ends it cannot route. Every net keeps its name: a net on
one page gets one local label per wired piece, a net on several pages a global label at each end (KiCad's own
intersheet references show the pages).

Geometry is checked before a page is written: no wire end, pin or label anchor of one net on another net's wire,
no two nets on one wire run, no symbol body over another or over a text, and every pin reaches its own net.
"""
import heapq
import math
import re
import textwrap
from pathlib import Path

from . import kisch as K

G = 1.27            # connection grid
GRID = 2.54
CH = 1.2            # width of a 1.27 mm character (KiCad stroke font as the PDF export measures it, 2026-12-09)
PAGE_W, PAGE_H = 420.0, 297.0
FRAME = 10.0        # KiCad's page frame inset
TB_W, TB_H = 112.0, 34.0    # title block (bottom right)
INNER = FRAME + 2.6        # KiCad frame's inner line (2 mm zone strip) and 0.6 mm clearance: text stays inside


def sn(v):
    return round(v / G) * G


def tw(s, size=1.27):
    return len(str(s)) * CH * size / 1.27


# ------------------------------------------------------------------ symbol geometry
_GEO = {}


def _nums(node, key):
    out = []
    for x in K.find(node, key):
        out.append((float(x[1]), float(x[2])))
    return out


def sym_geo(sym):
    """Per unit: pin lengths and the body box (library coordinates, Y up) of a symbol."""
    if sym.lib_id in _GEO:
        return _GEO[sym.lib_id]
    node = K.parse(sym.block)
    lens, boxes = {}, {}
    for sub in K.find(node, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
        u = int(m.group(1))
        pts = []
        for r in K.find(sub, "rectangle"):
            pts += _nums(r, "start") + _nums(r, "end")
        for pl in K.find(sub, "polyline"):
            for p in K.find(pl, "pts"):
                pts += _nums(p, "xy")
        for c in K.find(sub, "circle"):
            (cx, cy), = _nums(c, "center")
            rad = float(K.find(c, "radius")[0][1])
            pts += [(cx - rad, cy - rad), (cx + rad, cy + rad)]
        for a in K.find(sub, "arc"):
            pts += _nums(a, "start") + _nums(a, "end") + _nums(a, "mid")
        for p in K.find(sub, "pin"):
            at = K.find(p, "at")[0]
            ln = float(K.find(p, "length")[0][1]) if K.find(p, "length") else 2.54
            num = str(K.find(p, "number")[0][1])
            lens[(u, num)] = ln
            ang = math.radians(float(at[3]))
            pts.append((float(at[1]) + math.cos(ang) * ln, float(at[2]) + math.sin(ang) * ln))
        boxes.setdefault(u, []).extend(pts)
    out = {"len": lens, "pts": boxes}
    _GEO[sym.lib_id] = out
    return out


def xf(x, y, rot, mirror):
    """Library point -> sheet offset (KiCad: Y flipped, rotated counter-clockwise, then mirrored)."""
    sx, sy = x, -y
    for _ in range((rot // 90) % 4):
        sx, sy = sy, -sx
    if mirror == "x":
        sy = -sy
    elif mirror == "y":
        sx = -sx
    return sx, sy


DIRV = {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}     # library pin angle -> outward direction (rot 0)


class Inst:
    """A placed symbol unit."""

    def __init__(self, rec, x, y, rot=0, mirror=None):
        self.rec, self.x, self.y, self.rot, self.mirror = rec, x, y, rot, mirror
        sym, unit = rec["sym"], rec["unit"]
        self.sym, self.unit = sym, unit
        self.pins = {}
        for num, (pname, et, pu, px, py, ang) in sym.unit_pins(unit).items():
            dx, dy = DIRV[ang]
            ox, oy = xf(px, py, rot, mirror)
            # outward direction: the rot-0 sheet direction transformed like a point (no translation)
            vx, vy = xf(dx, -dy, rot, mirror)
            self.pins[num] = (sn(x + ox), sn(y + oy), (round(vx), round(vy)))
        g = sym_geo(sym)
        pts = g["pts"].get(0, []) + g["pts"].get(unit, [])
        if not pts:
            pts = [(0, 0)]
        tp = [xf(px, py, rot, mirror) for px, py in pts]
        self.body = (x + min(p[0] for p in tp), y + min(p[1] for p in tp),
                     x + max(p[0] for p in tp), y + max(p[1] for p in tp))
        self.fields = None          # [(text, x, y, justify)] for reference and value
        self.small = len(self.pins) <= 3

    def outline(self):
        """The body with its pins out to their connection points."""
        xs = [p[0] for p in self.pins.values()] + [self.body[0], self.body[2]]
        ys = [p[1] for p in self.pins.values()] + [self.body[1], self.body[3]]
        return (min(xs), min(ys), max(xs), max(ys))

    def p(self, key):
        """Position and outward direction of a pin, by number or (first) name."""
        if key in self.pins:
            return self.pins[key]
        for num, pp in self.sym.unit_pins(self.unit).items():
            if pp[0] == key:
                return self.pins[num]
        raise KeyError(f"{self.rec['ref']}: no pin {key}")

    def nums(self, name):
        return [n for n, pp in self.sym.unit_pins(self.unit).items() if pp[0] == name]

    def net(self, key):
        if key in self.rec["nets"]:
            return self.rec["nets"][key]
        return self.rec["nets"][self.nums(key)[0]]


# ------------------------------------------------------------------ canvas
class Canvas:
    def __init__(self, name="", title=""):
        self.name, self.title = name, title
        self.insts, self.wires, self.labels, self.powers = [], [], [], []
        self.ncs, self.texts, self.ports, self.frames = [], [], [], []
        self.keepout = []           # extra rectangles nothing may be routed through
        self.flags = []             # PWR_FLAG: (net, x, y)
        self.rects = []             # solid graphic boxes: (x0, y0, x1, y1, fill "r g b a" or None)
        self.lines = []             # graphic polylines: ([(x, y), ...], width)
        self.rects = []             # solid graphic boxes: (x0, y0, x1, y1, fill)
        self.lines = []             # graphic polylines: ([(x, y)...], width)

    # --- content
    def sym(self, rec, x, y, rot=0, mirror=None, fields="auto"):
        """Place a symbol unit with its origin at (x, y); fields: where reference and value go ('right', 'left',
        'above', 'below', 'hz' (above and below a horizontal two-pin part), 'none' or 'auto')."""
        it = Inst(rec, sn(x), sn(y), rot, mirror)
        self.insts.append(it)
        self.set_fields(it, fields)
        return it

    def set_fields(self, it, mode="auto"):
        ref, val = it.rec["ref"], str(it.rec["value"])
        x0, y0, x1, y1 = it.body
        if mode == "auto":
            if it.small and len(it.pins) == 2:
                (a, b) = list(it.pins.values())
                mode = "right" if abs(a[0] - b[0]) < 0.01 else "hz"
            else:
                mode = "above"
        if mode == "none":
            it.fields = []
        elif mode == "right":
            cy = (y0 + y1) / 2
            it.fields = [(ref, x1 + 1.0, cy - 0.5, "left"), (val, x1 + 1.0, cy + 1.7, "left")]
        elif mode == "left":
            cy = (y0 + y1) / 2
            it.fields = [(ref, x0 - 1.0, cy - 0.5, "right"), (val, x0 - 1.0, cy + 1.7, "right")]
        elif mode == "hz":       # a part in line: reference and value on one line above it (rows 2.54 mm apart stay clear)
            cx = (x0 + x1) / 2
            it.fields = [(ref, cx - 0.6, y0 - 1.2, "right"), (val, cx + 0.6, y0 - 1.2, "left")]
        elif mode == "above":
            cx = (x0 + x1) / 2
            top = any(p[2] == (0, -1) for p in it.pins.values())
            up = 11.0 if top else 0.0
            if top:
                it.fields = [(ref, x0, y0 - up - 2.6, "left"), (val, x0, y0 - up - 0.4, "left")]
            else:
                it.fields = [(ref, cx, y0 - 3.6, "center"), (val, cx, y0 - 1.4, "center")]
        elif mode == "below":
            cx = (x0 + x1) / 2
            it.fields = [(ref, cx, y1 + 1.6, "center"), (val, cx, y1 + 3.8, "center")]
        elif mode == "aboveleft":
            it.fields = [(ref, x0, y0 - 3.6, "left"), (val, x0, y0 - 1.4, "left")]
        elif mode == "hzbelow":  # a part in line: reference and value on one line below it
            cx = (x0 + x1) / 2
            it.fields = [(ref, cx - 0.6, y1 + 1.2, "right"), (val, cx + 0.6, y1 + 1.2, "left")]
        elif mode in ("stackbelow_r", "stackbelow_l", "stackabove_r", "stackabove_l"):
            # reference over value, both under (or over) the part, flush with its right (or left) end
            xa, j = (x1, "right") if mode.endswith("_r") else (x0, "left")
            ya = y1 + 1.2 if "below" in mode else y0 - 3.4
            it.fields = [(ref, xa, ya, j), (val, xa, ya + 2.2, j)]
        elif mode in ("split_l", "split_r", "split_lb", "split_rb"):
            # a part in line with no room above or under it: the reference beside one end over the wire, the value
            # beside the other end under it (or both over / both under the wire, one each side)
            cy = (y0 + y1) / 2
            up, dn = cy - 1.9, cy + 1.9
            ya, yb = {"split_l": (up, dn), "split_r": (dn, up), "split_lb": (up, up), "split_rb": (dn, dn)}[mode]
            it.fields = [(ref, x0 - 0.5, ya, "right"), (val, x1 + 0.5, yb, "left")]
        elif mode in ("under_l", "under_r", "over_l", "over_r"):
            # reference over value beside one end of a part in line, both under (or over) the wire
            cy = (y0 + y1) / 2
            ya = cy + 1.9 if mode.startswith("under") else cy - 4.1
            xa, j = (x0 - 0.5, "right") if mode.endswith("_l") else (x1 + 0.5, "left")
            it.fields = [(ref, xa, ya, j), (val, xa, ya + 2.2, j)]
        else:
            raise ValueError(mode)

    def wire(self, net, *pts):
        pts = [(sn(a), sn(b)) for a, b in pts]
        for (a, b), (c, d) in zip(pts, pts[1:]):
            if abs(a - c) > 0.01 and abs(b - d) > 0.01:
                raise ValueError(f"{self.name}: diagonal wire {net} {(a, b)}-{(c, d)}")
            if abs(a - c) < 0.01 and abs(b - d) < 0.01:
                continue
            self.wires.append([a, b, c, d, net])

    def power(self, net, x, y, d=None):
        """Power symbol with its pin at (x, y) pointing d (screen direction; rails up, GND down by default)."""
        if d is None:
            d = (0, 1) if net == "GND" else (0, -1)
        self.powers.append([net, sn(x), sn(y), tuple(d)])

    def label(self, net, x, y, d=(1, 0), kind=None):
        self.labels.append([net, sn(x), sn(y), tuple(d), kind])

    def port(self, net, x, y, d=(1, 0), route=True):
        """An open end of net at (x, y), the wire leaving in direction d: routed to the other ends of the net on
        the page, else labelled."""
        if net is None:
            return
        if K.is_power(net):
            self.power(net, x, y, None if d[0] == 0 else (0, -1) if net != "GND" else (0, 1))
            return
        self.ports.append([net, sn(x), sn(y), tuple(d), route])

    def nc(self, x, y):
        self.ncs.append((sn(x), sn(y)))

    def text(self, s, x, y, size=1.27, bold=False, just="left"):
        self.texts.append((s, x, y, size, bold, just))

    def note(self, s, x, y, width, size=1.27, bold=False):
        """Wrapped text from (x, y) (top left); returns the height used."""
        per = max(10, int(width / (CH * size / 1.27)))
        lines = []
        for para in str(s).split("\n"):
            lines += textwrap.wrap(para, per) or [""]
        step = size * 1.8       # lines clear of each other as the PDF measures text (ascent + descent)
        for k, ln in enumerate(lines):
            self.text(ln, x, y + size + k * step, size, bold)
        return len(lines) * step

    def frame(self, x0, y0, x1, y1):
        self.frames.append((x0, y0, x1, y1))

    def flag(self, net, x, y):
        """PWR_FLAG on net with its pin at (x, y) (a wire or a power symbol of net must reach the point)."""
        self.flags.append((net, sn(x), sn(y)))

    # --- composition
    def merge(self, o, dx, dy):
        dx, dy = sn(dx), sn(dy)
        for it in o.insts:
            it.x += dx
            it.y += dy
            it.pins = {n: (p[0] + dx, p[1] + dy, p[2]) for n, p in it.pins.items()}
            it.body = (it.body[0] + dx, it.body[1] + dy, it.body[2] + dx, it.body[3] + dy)
            it.fields = [(t, a + dx, b + dy, j) for t, a, b, j in it.fields]
            self.insts.append(it)
        self.wires += [[a + dx, b + dy, c + dx, d + dy, n] for a, b, c, d, n in o.wires]
        self.labels += [[n, a + dx, b + dy, d, k] for n, a, b, d, k in o.labels]
        self.powers += [[n, a + dx, b + dy, d] for n, a, b, d in o.powers]
        self.ports += [[n, a + dx, b + dy, d, r] for n, a, b, d, r in o.ports]
        self.ncs += [(a + dx, b + dy) for a, b in o.ncs]
        self.texts += [(s, a + dx, b + dy, z, bd, j) for s, a, b, z, bd, j in o.texts]
        self.frames += [(a + dx, b + dy, c + dx, d + dy) for a, b, c, d in o.frames]
        self.keepout += [(a + dx, b + dy, c + dx, d + dy) for a, b, c, d in o.keepout]
        self.flags += [(n, a + dx, b + dy) for n, a, b in o.flags]

    # --- extents
    def boxes(self, with_wires=True):
        """Rectangles of everything drawn (for the block size and the overlap checks): (kind, box, owner)."""
        out = []
        for it in self.insts:
            out.append(("body", it.body, it))
            for t, x, y, j in it.fields:
                out.append(("text", text_box(t, x, y, j, valign="center"), it))
            if len(it.pins) > 2:    # the pins with their numbers and names: no text of another item on them
                out.append(("pins", it.outline(), it))
        for n, x, y, d, k in self.labels:
            out.append(("label", label_box(n, x, y, d, k == "global"), n))
        for n, x, y, d in self.powers:
            out.append(("power", power_box(n, x, y, d), n))
        for s, x, y, z, bd, j in self.texts:
            out.append(("text", text_box(s, x, y, j, z), None))
        for n, x, y, d, r in self.ports:
            # a port may end as a global label: room for it
            out.append(("port", label_box(n, x, y, d if d[1] == 0 else (1, 0), True), n))
        if with_wires:
            for a, b, c, d, n in self.wires:
                out.append(("wire", (min(a, c), min(b, d), max(a, c), max(b, d)), n))
        for a, b in self.ncs:
            out.append(("nc", (a - 0.8, b - 0.8, a + 0.8, b + 0.8), None))
        for n, a, b in self.flags:
            out.append(("power", (a - 1.3, b - 4.0, a + 1.3, b), n))
        if getattr(self, "is_page", False):     # the title block: nothing of the drawing on it
            out.append(("keep", (PAGE_W - FRAME - TB_W - 1.0, PAGE_H - FRAME - TB_H - 1.0, PAGE_W, PAGE_H), None))
        return out

    def bbox(self):
        bs = [b for _, b, _ in self.boxes()]
        if not bs:
            return (0, 0, 0, 0)
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def text_box(s, x, y, just="left", size=1.27, valign="bottom"):
    """Box of a text as the exported PDF measures it (ascent and descent included): a free text sits on its
    baseline (KiCad justify bottom), a symbol field is centred on its anchor."""
    w = tw(s, size)
    x0 = x if just == "left" else x - w if just == "right" else x - w / 2
    if valign == "center":
        return (x0, y - size * 0.92, x0 + w, y + size * 0.92)
    return (x0, y - size * 1.7, x0 + w, y + size * 0.2)


GLOBAL_PAGES = {}       # net -> number of pages with a label of it (for the room the intersheet refs take)


def label_len(n, glob=False):
    if not glob:
        return tw(n) + 0.6
    k = GLOBAL_PAGES.get(n, 2)
    # KiCad sets the page list about 1.7 mm further out than its field position (PDF export measured 2026-12-09)
    return tw(n) + 3.2 + 1.0 + 1.7 + tw("[" + ",".join(["99"] * max(1, k - 1)) + "]")


def label_box(n, x, y, d, glob=False):
    L = label_len(n, glob)
    t, b = (1.15, 1.25) if glob else (2.35, 0.15)    # a local label's text stands on its wire
    if d == (1, 0):
        return (x, y - t, x + L, y + b)
    if d == (-1, 0):
        return (x - L, y - t, x, y + b)
    if d == (0, -1):
        return (x - t, y - L, x + b, y)
    return (x - t, y, x + b, y + L)


def power_box(n, x, y, d):
    if n == "GND":
        if d == (0, 1):
            return (x - 1.4, y, x + 1.4, y + 2.8)
        if d == (0, -1):
            return (x - 1.4, y - 2.8, x + 1.4, y)
        if d == (1, 0):
            return (x, y - 1.4, x + 2.8, y + 1.4)
        return (x - 2.8, y - 1.4, x, y + 1.4)
    w = tw(n)
    if d == (0, -1):
        return (min(x - 1.0, x - w / 2), y - 5.4, max(x + 1.0, x + w / 2), y)
    if d == (0, 1):
        return (min(x - 1.0, x - w / 2), y, max(x + 1.0, x + w / 2), y + 5.4)
    if d == (1, 0):
        return (x, y - 1.2, x + 3.5 + w, y + 1.2)
    return (x - 3.5 - w, y - 1.2, x, y + 1.2)


def overlap(a, b, m=0.0):
    return a[0] < b[2] - m and b[0] < a[2] - m and a[1] < b[3] - m and b[1] < a[3] - m


# ------------------------------------------------------------------ page finishing: routing, labels, checks
def _key(x, y):
    return (round(x / G), round(y / G))


class Router:
    """Maze router on the 1.27 mm grid of one page."""

    def __init__(self, cv, x0=FRAME + 2, y0=FRAME + 2, x1=PAGE_W - FRAME - 2, y1=PAGE_H - FRAME - 2):
        self.cv = cv
        self.gx0, self.gy0 = round(x0 / G), round(y0 / G)
        self.gx1, self.gy1 = round(x1 / G), round(y1 / G)
        self.block = set()
        self.portcells = {}     # grid cell -> nets whose open end may end in a label there
        self.occ = {}       # grid point -> {(net, 'h'|'v'|'p')}  ('p' = an end, pin, label anchor or junction)
        for kind, b, own in cv.boxes(with_wires=False):
            if kind == "pins":      # never along the pins (over their numbers and names); their ends stay free
                self._block_box(b, -0.3)
                continue
            if kind in ("port",):
                for gx in range(math.floor(b[0] / G), math.ceil(b[2] / G) + 1):
                    for gy in range(math.floor((b[1] - 0.2) / G), math.ceil((b[3] + 0.2) / G) + 1):
                        if b[0] - 0.01 <= gx * G <= b[2] + 0.4 and b[1] - 0.4 < gy * G < b[3] + 0.4:
                            self.portcells.setdefault((gx, gy), set()).add(own)
                continue
            m = 0.4 if kind in ("text", "label", "power") else 0.6
            self._block_box(b, m)
        for b in cv.keepout:
            self._block_box(b, 0)
        # the title block
        self._block_box((PAGE_W - FRAME - TB_W, PAGE_H - FRAME - TB_H, PAGE_W, PAGE_H), 0)
        for a, b, c, d, n in cv.wires:
            self.add_wire(a, b, c, d, n)
        # block frames (dashed): a wire may cross one but never run along it (it would read as one line)
        for x0, y0, x1, y1 in cv.frames:
            for yy in (y0, y1):
                for gy in {math.floor(yy / G), math.ceil(yy / G)}:
                    if abs(gy * G - yy) < 0.8:
                        for gx in range(math.floor(x0 / G), math.ceil(x1 / G) + 1):
                            self.occ.setdefault((gx, gy), set()).add(("#frame", "h"))
            for xx in (x0, x1):
                for gx in {math.floor(xx / G), math.ceil(xx / G)}:
                    if abs(gx * G - xx) < 0.8:
                        for gy in range(math.floor(y0 / G), math.ceil(y1 / G) + 1):
                            self.occ.setdefault((gx, gy), set()).add(("#frame", "v"))
        for it in cv.insts:
            for num, (x, y, dv) in it.pins.items():
                self.occ.setdefault(_key(x, y), set()).add((it.rec["nets"].get(num) or "#nc", "p"))
        for n, x, y, d, k in cv.labels:
            self.occ.setdefault(_key(x, y), set()).add((n, "p"))
        for n, x, y, d, r in cv.ports:
            self.occ.setdefault(_key(x, y), set()).add((n, "p"))
        for n, x, y, d in cv.powers:
            self.occ.setdefault(_key(x, y), set()).add((n, "p"))
        self._fixed_p = {}
        for q, s in self.occ.items():
            for n, k in s:
                if k == "p":
                    self._fixed_p.setdefault(n, set()).add(q)

    def _block_box(self, b, m):
        for gx in range(math.floor((b[0] - m) / G), math.ceil((b[2] + m) / G) + 1):
            for gy in range(math.floor((b[1] - m) / G), math.ceil((b[3] + m) / G) + 1):
                if b[0] - m < gx * G < b[2] + m and b[1] - m < gy * G < b[3] + m:
                    self.block.add((gx, gy))

    def add_wire(self, a, b, c, d, n):
        ka, kc = _key(a, b), _key(c, d)
        if ka[1] == kc[1]:
            for gx in range(min(ka[0], kc[0]), max(ka[0], kc[0]) + 1):
                self.occ.setdefault((gx, ka[1]), set()).add((n, "h"))
        else:
            for gy in range(min(ka[1], kc[1]), max(ka[1], kc[1]) + 1):
                self.occ.setdefault((ka[0], gy), set()).add((n, "v"))
        self.occ.setdefault(ka, set()).add((n, "p"))
        self.occ.setdefault(kc, set()).add((n, "p"))

    mine = set()

    def remove_net(self, net, wires):
        for a, b, c, d_, n in wires:
            ka, kc = _key(a, b), _key(c, d_)
            cells = ([(gx, ka[1]) for gx in range(min(ka[0], kc[0]), max(ka[0], kc[0]) + 1)] if ka[1] == kc[1] else
                     [(ka[0], gy) for gy in range(min(ka[1], kc[1]), max(ka[1], kc[1]) + 1)])
            for q in cells:
                s = self.occ.get(q)
                if s:
                    s.discard((net, "h"))
                    s.discard((net, "v"))
                    if q not in self._fixed_p.get(net, ()):
                        s.discard((net, "p"))

    def route(self, net, start, sdir, targets, maxlen=400, bend=3.0, cross=None, own=()):
        """cross: the cost of crossing another net's wire, None: never (2026-12-09, owner: no wire crossings; the
        ends of a net that cannot be joined without one get labels)."""
        tset = set(targets)
        if not tset:
            return None
        self.mine = set(own)
        tx0 = min(t[0] for t in tset)
        tx1 = max(t[0] for t in tset)
        ty0 = min(t[1] for t in tset)
        ty1 = max(t[1] for t in tset)

        def h(p):
            dx = 0 if tx0 <= p[0] <= tx1 else min(abs(p[0] - tx0), abs(p[0] - tx1))
            dy = 0 if ty0 <= p[1] <= ty1 else min(abs(p[1] - ty0), abs(p[1] - ty1))
            return dx + dy

        start = tuple(start)
        dirs = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        best = {}
        heap = [(h(start), 0.0, start, tuple(sdir), None)]
        prev = {}
        n_exp = 0
        while heap:
            f, g, p, d, par = heapq.heappop(heap)
            st = (p, d)
            if st in best and best[st] <= g:
                continue
            best[st] = g
            prev[st] = par
            if p in tset and p != start:
                path = [p]
                s = par
                while s is not None:
                    path.append(s[0])
                    s = prev.get(s)
                return path[::-1]
            n_exp += 1
            if n_exp > 60000 or g > maxlen:
                continue
            for nd in dirs:
                if nd == (-d[0], -d[1]):
                    continue
                if p == start and nd != tuple(sdir):
                    continue
                q = (p[0] + nd[0], p[1] + nd[1])
                if not (self.gx0 <= q[0] <= self.gx1 and self.gy0 <= q[1] <= self.gy1):
                    continue
                if q in self.block and q not in tset:
                    continue
                pc = self.portcells.get(q)
                if pc and q not in tset and ((pc - {net}) or net in pc and q not in self.mine):
                    continue
                turn = nd != d
                # turning at p: p must be free of other nets
                if turn and p != start:
                    if any(o[0] != net for o in self.occ.get(p, ()) if o[0] != "#frame"):
                        continue
                occ = self.occ.get(q, ())
                ori = "h" if nd[1] == 0 else "v"
                bad, cx = False, 0.0
                for on, ok in occ:
                    if on == net:
                        continue
                    if on == "#frame":
                        if ok == ori:
                            bad = True
                            break
                        continue
                    if ok == "p" or ok == ori or cross is None:
                        bad = True
                        break
                    cx = cross
                if bad:
                    continue
                if q in tset:
                    # arriving on a target: never along an existing run of the own net
                    if (net, ori) in occ:
                        continue
                ng = g + 1.0 + (bend if turn else 0.0) + cx
                heapq.heappush(heap, (ng + h(q), ng, q, nd, st))
        return None


def finish(cv, multi_page_nets, route=True):
    """Route the ports of each net with more than one end on the page, label the rest, name every wired piece,
    split wires at tees and add junctions. multi_page_nets: nets with labels on more than one page (global)."""
    cv.is_page = True
    _lift_crossing_wires(cv)
    groups = {}
    for p in cv.ports:
        groups.setdefault(p[0], []).append(p)
    rt = Router(cv) if route else None
    routed_pts = {}
    # short nets first
    order = sorted(groups, key=lambda n: _span(groups[n]))
    for net in order:
        ps = groups[net]
        if len(ps) < 2 or not route or not all(p[4] for p in ps) or net in getattr(cv, "label_nets", ()):
            continue
        # connect the ports one by one to the growing tree (the first port is the seed)
        tree_pts = {_key(ps[0][1], ps[0][2])}
        done = [ps[0]]
        rest = sorted(ps[1:], key=lambda p: abs(p[1] - ps[0][1]) + abs(p[2] - ps[0][2]))
        new_wires = []
        ok = True
        for p in rest:
            st = _key(p[1], p[2])
            own = set()
            for q in ps:        # the ends of this net being joined never keep their label boxes
                lb = label_box(net, q[1], q[2], q[3] if q[3][1] == 0 else (1, 0), True)
                for gx in range(math.floor(lb[0] / G), math.ceil(lb[2] / G) + 1):
                    for gy in range(math.floor((lb[1] - 0.2) / G), math.ceil((lb[3] + 0.2) / G) + 1):
                        own.add((gx, gy))
            path = rt.route(net, st, p[3], list(tree_pts), maxlen=min(500, 3 * _span([p, ps[0]]) / G + 120), own=own)
            if path is not None:
                segs = _segments(path)
                length = (len(path) - 1) * G
                if length > 170.0 or len(segs) > 6:     # a long, winding wire reads worse than two labels
                    path = None
            if path is None:
                ok = False
                break
            segs = _segments(path)
            for a, b in segs:
                rt.add_wire(a[0] * G, a[1] * G, b[0] * G, b[1] * G, net)
                new_wires.append([a[0] * G, a[1] * G, b[0] * G, b[1] * G, net])
            for q in path:
                tree_pts.add(q)
            done.append(p)
        if ok:
            cv.wires += new_wires
            for p in ps:
                p[4] = "done"
            routed_pts[net] = True
        else:
            # an end that cannot be joined: the net keeps labels at all its ends (no half-wired net, whose wires
            # would run through its own labels); the wires laid for it are taken up again
            rt.remove_net(net, new_wires)
            routed_pts[net] = False
    # every end not routed gets its label
    for p in cv.ports:
        net, x, y, d, st = p
        if st != "done":
            cv.labels.append([net, x, y, d if d[1] == 0 else (1, 0), None])
    cv.ports = []
    _normalise(cv)
    _name_pieces(cv, multi_page_nets)
    for lb in cv.labels:
        lb[4] = "global" if lb[0] in multi_page_nets else "local"
    _stagger_labels(cv)
    _split_four_way(cv)
    _nudge_fields(cv)
    _trim_dangling(cv)
    _place_flags(cv)


def _lift_crossing_wires(cv):
    """A straight wire a recipe drew across another part's body (a pin row run to a part further along) reads as a
    connection to that part: take it up and give its two ends ports, so the router joins them around the part or
    the ends get labels."""
    bodies = [((it.body[0] + 0.5, it.body[1] + 0.5, it.body[2] - 0.5, it.body[3] - 0.5), None) for it in cv.insts]
    # another net's power symbol on the wire reads as a connection too
    for pn, px, py, pd in cv.powers:
        pb = power_box(pn, px, py, pd)
        bodies.append(((pb[0] + 0.3, pb[1] + 0.3, pb[2] - 0.3, pb[3] - 0.3), pn))
    keep = []
    for wr in cv.wires:
        a, b, c, d, n = wr
        w = (min(a, c), min(b, d), max(a, c), max(b, d))
        if any(_seg_hits(w, bb) for bb, owner in bodies if owner != n):
            dx, dy = (c > a) - (c < a), (d > b) - (d < b)
            cv.ports.append([n, a, b, (dx, dy), True])
            cv.ports.append([n, c, d, (-dx, -dy), True])
        else:
            keep.append(wr)
    cv.wires[:] = keep


import os
_DBG = os.environ.get("SCH_DBG")


def _stagger_labels(cv):
    """A label whose text lands on another label, text, power name or body (a local label stands above its wire, a
    global one is centred on it, so labels on neighbouring rows 2.54 mm apart can meet) moves out along its own
    direction on a longer wire until it is clear, if the way out is free."""
    def box(lb, x):
        return label_box(lb[0], x, lb[2], lb[3], lb[4] == "global")

    def clash(lb, b):
        if b[0] < INNER or b[2] > PAGE_W - INNER:
            return True
        inner = (b[0] + 0.3, b[1] + 0.3, b[2] - 0.3, b[3] - 0.3)
        if any(_seg_hits((min(a, c), min(e, f), max(a, c), max(e, f)), inner) for a, e, c, f, wn in cv.wires):
            return True
        for k, ob, o in cv.boxes(with_wires=False):
            if k == "label" and ob == box(lb, lb[1]) and o == lb[0]:
                continue
            if k in ("text", "label", "power", "body", "pins", "nc", "keep") and overlap(b, ob, 0.25):
                return True
        return False
    for lb in cv.labels:
        n, x, y, d, k = lb
        if d[1] != 0 or not clash(lb, box(lb, x)):
            continue
        # a label lying on a run of its own wire goes to the run's end first (then out from there)
        while True:
            hx = x + d[0] * G / 2
            run = [w for w in cv.wires if abs(w[1] - y) < 0.01 and abs(w[3] - y) < 0.01
                   and min(w[0], w[2]) <= hx <= max(w[0], w[2])]
            if not run:
                break
            if any(wr[4] != n for wr in run):
                x = None
                break
            x = (max if d[0] > 0 else min)(v for wr in run for v in (wr[0], wr[2]))
        if x is None:
            if _DBG: print("  stagger: on another net", cv.name, n)
            continue
        x0 = lb[1]
        if x != x0:
            lb[1] = x
            if not clash(lb, box(lb, x)):
                continue
        moved = False
        for steps in range(1, 25):
            nx = sn(x + d[0] * steps * G)
            far = nx + d[0] * 0.6       # the new end too: never onto another net's wire, pin or end
            seg = (min(x + d[0] * 0.01, far), y - 0.3, max(x + d[0] * 0.01, far), y + 0.3)
            thin = (min(x, nx) + 0.01, y - 0.05, max(x, nx) - 0.01, y + 0.05)
            blocked = any(_seg_hits((min(a, c), min(b, e), max(a, c), max(b, e)), seg)
                          for a, b, c, e, wn in cv.wires if wn != n)
            blocked = blocked or any(overlap(thin, (ob[0] + 0.3, ob[1] + 0.3, ob[2] - 0.3, ob[3] - 0.3))
                                     for kk, ob, o in cv.boxes(with_wires=False)
                                     if kk in ("body", "pins", "power", "nc", "text") or
                                     kk == "label" and not (o == n and ob == box(lb, x)))
            blocked = blocked or any(min(x + d[0] * 0.01, far) < px < max(x + d[0] * 0.01, far) and abs(py - y) < 0.7
                                     for px, py, pn, kk in _conn_points(cv))
            if blocked:
                if _DBG: print("  stagger: blocked", cv.name, n, steps)
                break
            if not clash(lb, box(lb, nx)):
                cv.wires.append([x, y, nx, y, n])
                lb[1] = nx
                moved = True
                break
        if not moved:
            moved = _dogleg_label(cv, lb, x, clash, box)
        if not moved:
            lb[1] = x0             # no clear place: where it was
    _normalise(cv)          # (reports any new wire end on another net's wire)


def _place_flags(cv):
    """Each PWR_FLAG of the page (cv.flag_sources: net, part, pin) on a short stub off the rail's wire at the pin
    where the rail is sourced: the nearest point of that wired piece where the stub and the flag are clear."""
    for net, ref, pin in getattr(cv, "flag_sources", ()):
        it = next((i for i in cv.insts if i.rec["ref"] == ref and pin in i.pins), None)
        if it is None:
            cv.errors = getattr(cv, "errors", []) + [f"flag of {net}: no {ref}.{pin} on this page"]
            continue
        px, py, pd = it.pins[pin]
        f = _components(cv)
        root = f(_key(px, py))
        pts = {(px, py)}
        for a, b, c, d, n in cv.wires:
            if n != net or f(_key(a, b)) != root:
                continue
            ka, kc = _key(a, b), _key(c, d)
            if ka[1] == kc[1]:
                pts |= {(g * G, ka[1] * G) for g in range(min(ka[0], kc[0]), max(ka[0], kc[0]) + 1)}
            else:
                pts |= {(ka[0] * G, g * G) for g in range(min(ka[1], kc[1]), max(ka[1], kc[1]) + 1)}
        allb = cv.boxes(with_wires=False)
        obst = [b for k, b, o in allb if k in ("body", "pins", "text", "label", "power", "nc", "keep")]
        # the stub itself may run beside its own rail's power symbol and along a connector's pin ends
        obst_s = [b for k, b, o in allb if k in ("body", "text", "label", "nc", "keep") or k == "power" and o != net]
        deg = {}
        for x, y, n, k in _conn_points(cv):
            if k in ("w", "power") or k.startswith("pin"):
                deg[_key(x, y)] = deg.get(_key(x, y), 0) + 1
        others = [w for w in cv.wires]
        conn = [(x, y) for x, y, n, k in _conn_points(cv)]
        done = False
        for qx, qy in sorted(pts, key=lambda q: abs(q[0] - px) + abs(q[1] - py)):
            if deg.get(_key(qx, qy), 0) >= 3:
                continue                    # (a fourth branch would make a four-way join)
            for L in (2, 1, 3, 4, 5, 6, 7, 8):
                for sx, sy in ((0, -1), (1, 0), (-1, 0)):     # (the flag stands up from its pin: never on its stub)
                    ex, ey = sn(qx + sx * L * G), sn(qy + sy * L * G)
                    fb = (ex - 1.6, ey - 4.3, ex + 1.6, ey + 0.3)
                    seg = (min(qx, ex) - 0.3, min(qy, ey) - 0.3, max(qx, ex) + 0.3, max(qy, ey) + 0.3)
                    inner = (min(qx, ex) + (0.3 if sx else -0.1), min(qy, ey) + (0.3 if sy else -0.1),
                             max(qx, ex) - (0.3 if sx else -0.1), max(qy, ey) - (0.3 if sy else -0.1))
                    if ex < INNER or ey - 4.5 < INNER:
                        continue
                    if any(overlap(fb, b, -0.3) for b in obst) or                             any(overlap(inner, b) for b in (obst_s if sx else obst)):
                        continue
                    if any(_seg_hits((min(w[0], w[2]), min(w[1], w[3]), max(w[0], w[2]), max(w[1], w[3])),
                                     fb if w[4] != net else (fb[0], fb[1], fb[2], fb[3] - 0.6)) for w in others):
                        continue
                    if any(_seg_hits((min(w[0], w[2]), min(w[1], w[3]), max(w[0], w[2]), max(w[1], w[3])), inner)
                           for w in others):
                        continue
                    if any(min(qx, ex) - 0.01 <= x <= max(qx, ex) + 0.01 and min(qy, ey) - 0.01 <= y <= max(qy, ey) + 0.01
                           and (abs(x - qx) > 0.01 or abs(y - qy) > 0.01) for x, y in conn):
                        continue
                    cv.wires.append([qx, qy, ex, ey, net])
                    cv.flags.append((net, ex, ey))
                    done = True
                    break
                if done:
                    break
            if done:
                break
        if not done:
            cv.errors = getattr(cv, "errors", []) + [f"no room for the flag of {net} at {ref}.{pin}"]
    _normalise(cv)


def _trim_dangling(cv):
    """A wire end that reaches nothing (a stub left where a route joined the net further along) is taken up, run by
    run, until every end meets a pin, a label, a power symbol, another wire or a no-connect."""
    for _ in range(10):
        cnt = {}
        for x, y, n, k in _conn_points(cv):
            cnt[_key(x, y)] = cnt.get(_key(x, y), 0) + 1
        for a, b, c, d, n in cv.wires:      # the inside of another wire also holds an end
            ka, kc = _key(a, b), _key(c, d)
            if ka[1] == kc[1]:
                for gx in range(min(ka[0], kc[0]) + 1, max(ka[0], kc[0])):
                    if (gx, ka[1]) in cnt:
                        cnt[(gx, ka[1])] += 1
            else:
                for gy in range(min(ka[1], kc[1]) + 1, max(ka[1], kc[1])):
                    if (ka[0], gy) in cnt:
                        cnt[(ka[0], gy)] += 1
        ncs = {_key(a, b) for a, b in cv.ncs}
        loose = [w for w in cv.wires if any(cnt.get(_key(x, y), 0) < 2 and _key(x, y) not in ncs
                                            for x, y in ((w[0], w[1]), (w[2], w[3])))]
        if not loose:
            return
        for w in loose:
            cv.wires.remove(w)


def _split_four_way(cv):
    """No four-way joins (a dot where four lines meet reads as a crossing): one branch steps one grid step along a
    through line, so the join becomes two tees."""
    for _ in range(3):
        _normalise(cv)
        cnt = {}
        for w in cv.wires:
            for k in (_key(w[0], w[1]), _key(w[2], w[3])):
                cnt[k] = cnt.get(k, 0) + 1
        for it in cv.insts:
            for x, y, d in it.pins.values():
                k = _key(x, y)
                if k in cnt:
                    cnt[k] += 1
        for n_, x, y, d in cv.powers:
            k = _key(x, y)
            if k in cnt:
                cnt[k] += 1
        bad = [k for k, c in cnt.items() if c >= 4]
        if not bad:
            return
        for k in bad:
            _jog(cv, k[0] * G, k[1] * G)
    cv.errors = getattr(cv, "errors", []) + [f"four-way join left at {k[0] * G:.2f},{k[1] * G:.2f}" for k in bad]


def _jog(cv, px, py):
    """At the join (px, py): move one wire branch one grid step along another wire of its net (see above)."""
    at = [w for w in cv.wires if (abs(w[0] - px) < 0.01 and abs(w[1] - py) < 0.01) or (abs(w[2] - px) < 0.01 and abs(w[3] - py) < 0.01)]

    def far(w):
        return (w[2], w[3]) if abs(w[0] - px) < 0.01 and abs(w[1] - py) < 0.01 else (w[0], w[1])

    def dirn(w):
        fx, fy = far(w)
        return ((fx > px) - (fx < px), (fy > py) - (fy < py))
    pts = {_key(x, y): n for x, y, n, k in _conn_points(cv)}
    for line in at:                        # the wire to step along: at least two grid steps long
        s = dirn(line)
        fx, fy = far(line)
        if abs(fx - px) + abs(fy - py) < 2 * G - 0.01:
            continue
        for br in at:
            u = dirn(br)
            if br is line or u[0] * s[0] + u[1] * s[1] != 0:
                continue                   # the branch must leave at right angles to the line
            bx, by = far(br)
            lb = abs(bx - px) + abs(by - py)
            p1 = (px + s[0] * G, py + s[1] * G)
            p2 = (p1[0] + u[0] * G, p1[1] + u[1] * G)
            p3 = (px + u[0] * G, py + u[1] * G)
            new = [[p1[0], p1[1], p2[0], p2[1], br[4]], [p2[0], p2[1], p3[0], p3[1], br[4]]]
            if lb > G + 0.01:
                new.append([p3[0], p3[1], bx, by, br[4]])
            # the new corner points and runs must be free of anything else
            ok = _key(*p2) not in pts and (lb > G + 0.01 or True)
            for a, b, c, d, n in new:
                seg = (min(a, c) - 0.3, min(b, d) - 0.3, max(a, c) + 0.3, max(b, d) + 0.3)
                for w in cv.wires:
                    if w is br or w[4] == br[4]:
                        continue
                    if _seg_hits((min(w[0], w[2]), min(w[1], w[3]), max(w[0], w[2]), max(w[1], w[3])), seg):
                        ok = False
                for kk, ob, o in cv.boxes(with_wires=False):
                    if kk in ("body", "pins", "text", "label", "power", "nc") and                             _seg_hits((min(a, c), min(b, d), max(a, c), max(b, d)),
                                      (ob[0] + 0.3, ob[1] + 0.3, ob[2] - 0.3, ob[3] - 0.3)):
                        ok = False
            if not ok:
                continue
            cv.wires.remove(br)
            cv.wires.extend(new)
            return True
    return False


def _dogleg_label(cv, lb, x, clash, box):
    """No room straight out (the page edge): the label steps off its row on a short dog-leg (out one or two grid
    steps, then up or down) to the first place where it is clear and the way there touches nothing else."""
    n, _, y, d, k = lb
    others = [w for w in cv.wires if w[4] != n]
    pts = [(px, py) for px, py, pn, kk in _conn_points(cv) if pn != n]
    obst = [(ob[0] + 0.3, ob[1] + 0.3, ob[2] - 0.3, ob[3] - 0.3) for kk, ob, o in cv.boxes(with_wires=False)
            if kk in ("body", "pins", "power", "nc", "text") or kk == "label" and not (o == n and ob == box(lb, lb[1]))]

    def free(a, b, c, e):
        sb = (min(a, c) - 0.3, min(b, e) - 0.3, max(a, c) + 0.3, max(b, e) + 0.3)
        thin = (min(a, c) - 0.05, min(b, e) - 0.05, max(a, c) + 0.05, max(b, e) + 0.05)
        if any(_seg_hits((min(w[0], w[2]), min(w[1], w[3]), max(w[0], w[2]), max(w[1], w[3])), sb) for w in others):
            return False
        if any(sb[0] < px < sb[2] and sb[1] < py < sb[3] for px, py in pts):
            return False
        return not any(overlap(thin, ob) for ob in obst)
    for kx in (1, 2, 3):
        xk = sn(x + d[0] * kx * G)
        if not free(x + d[0] * 0.01, y, xk, y):
            break
        for j in (2, -2, 3, -3, 4, -4):
            yj = sn(y + j * G)
            if not free(xk, y + (0.01 if j > 0 else -0.01), xk, yj):
                continue
            lb[1], lb[2] = xk, yj
            if clash(lb, box(lb, xk)):
                lb[2] = y
                continue
            cv.wires.append([x, y, xk, y, n])
            cv.wires.append([xk, y, xk, yj, n])
            return True
    lb[2] = y
    return False


FIELD_MODES = ("right", "left", "above", "below", "hz", "hzbelow", "aboveleft", "stackbelow_r", "stackbelow_l",
               "stackabove_r", "stackabove_l", "split_l", "split_r", "split_lb", "split_rb",
               "under_l", "under_r", "over_l", "over_r")


def _nudge_fields(cv):
    """A part whose reference or value text lands on a wire, label, power symbol, body or other text after routing
    tries the other field positions and keeps the one with the fewest hits (only if it is better)."""
    def hits(it, fields, others, wires):
        n = 0
        for t, x, y, j in fields:
            b = text_box(t, x, y, j, valign="center")
            if b[0] < INNER or b[1] < INNER or b[2] > PAGE_W - INNER or b[3] > PAGE_H - INNER:
                n += 10
            for k, ob, o in others:
                if o is it and k == "text":
                    continue
                if overlap(b, ob, 0.25 if k not in ("body", "pins") else 0.3):
                    n += 1
            tt = (b[0] + 0.3, b[1] + 0.3, b[2] - 0.3, b[3] - 0.3)
            n += sum(1 for w in wires if _seg_hits(w, tt))
        return n
    wires = [(min(a, c), min(b, d), max(a, c), max(b, d)) for a, b, c, d, _ in cv.wires]
    for it in cv.insts:
        if not it.fields:
            continue
        others = [x for x in cv.boxes(with_wires=False) if x[0] in ("body", "pins", "text", "label", "power", "nc", "keep")]
        base = hits(it, it.fields, others, wires)
        if base == 0:
            continue
        best, keep = base, it.fields
        for m in FIELD_MODES:
            try:
                cv.set_fields(it, m)
            except Exception:
                continue
            h = hits(it, it.fields, others, wires)
            if h < best:
                best, keep = h, it.fields
        it.fields = keep
    _power_dirs(cv)
    _lift_powers(cv)


def _power_dirs(cv):
    """A power symbol never stands on a wire: one whose own net's wire leaves its point in the direction it points
    turns to a free direction (rails up first, GND down first); a second symbol of a net on one wired piece whose
    name or body lands on something, or a second rail symbol, is dropped (the piece keeps its first one)."""
    def leaves(x, y, d):
        for a, b, c, e, wn in cv.wires:
            for (px, py), (qx, qy) in (((a, b), (c, e)), ((c, e), (a, b))):
                if abs(px - x) < 0.01 and abs(py - y) < 0.01:
                    if ((qx > px) - (qx < px), (qy > py) - (qy < py)) == tuple(d):
                        return True
        return False
    def bad(pw, d):
        n, x, y = pw[0], pw[1], pw[2]
        if leaves(x, y, d):
            return 2
        b = power_box(n, x, y, d)
        if b[0] < INNER or b[1] < INNER or b[2] > PAGE_W - INNER or b[3] > PAGE_H - INNER:
            return 1
        inner = (b[0] + 0.3, b[1] + 0.3, b[2] - 0.3, b[3] - 0.3)
        for a, e, c, f, wn in cv.wires:
            if (abs(a - x) < 0.01 and abs(e - y) < 0.01) or (abs(c - x) < 0.01 and abs(f - y) < 0.01):
                continue
            if _seg_hits((min(a, c), min(e, f), max(a, c), max(e, f)), inner):
                return 1
        for k, ob, o in cv.boxes(with_wires=False):
            if k == "power" and ob == power_box(n, x, y, tuple(pw[3])):
                continue
            if k in ("text", "label", "power", "body", "keep") and overlap(b, ob, 0.25):
                return 1
        return 0
    for pw in cv.powers:
        n, x, y, d = pw
        now = bad(pw, tuple(d))
        if not now:
            continue
        pref = [(0, 1), (-1, 0), (1, 0), (0, -1)] if n == "GND" else [(0, -1), (-1, 0), (1, 0), (0, 1)]
        for nd in pref:
            if nd != tuple(d) and bad(pw, nd) == 0:
                pw[3] = nd
                break
        else:
            if now == 2:
                for nd in pref:
                    if nd != tuple(d) and not leaves(x, y, nd):
                        pw[3] = nd
                        break
    f = _components(cv)
    seen = {}
    others = None
    keep = []
    for pw in cv.powers:
        n, x, y, d = pw
        r = (n, f(_key(x, y)))
        if r not in seen:
            seen[r] = pw
            keep.append(pw)
            continue
        if others is None:
            others = [(k, b) for k, b, o in cv.boxes(with_wires=False) if k in ("text", "label", "power", "body", "pins")]
        pb = power_box(n, x, y, d)
        n_at = sum(1 for px, py, pn, k in _conn_points(cv) if _key(px, py) == _key(x, y) and k != "power")
        busy = sum(1 for k, b in others if overlap(pb, b, 0.25)) > 1      # (its own box is one of them)
        if n_at >= 2 and (busy or n != "GND"):      # one rail symbol per wired piece
            continue
        keep.append(pw)
    cv.powers[:] = keep


def _lift_powers(cv):
    """A power symbol whose name lands on another text, label or power name moves out along its own direction by one
    or two grid steps on a new stub wire, when the new place is clear."""
    for pw in cv.powers:
        n, x, y, d = pw
        def bad(px, py, stub):
            b = power_box(n, px, py, d)
            for k, ob, o in cv.boxes(with_wires=False):
                if k == "power" and (o == n and ob == power_box(n, x, y, d) or o == n and stub is None):
                    continue
                if k in ("text", "label", "power", "body", "pins", "nc", "keep") and overlap(b, ob, 0.25):
                    return True
            for a, b2, c, e, wn in cv.wires:
                w = (min(a, c), min(b2, e), max(a, c), max(b2, e))
                if wn != n and (_seg_hits(w, (b[0] + 0.3, b[1] + 0.3, b[2] - 0.3, b[3] - 0.3)) or
                                stub and _seg_hits(w, stub)):
                    return True
            return False
        if not bad(x, y, None):
            continue
        for steps in (2, 3, 4):
            nx, ny = sn(x + d[0] * steps * G), sn(y + d[1] * steps * G)
            stub = (min(x, nx) - 0.1, min(y, ny) - 0.1, max(x, nx) + 0.1, max(y, ny) + 0.1)
            if not bad(nx, ny, stub):
                cv.wires.append([x, y, nx, ny, n])
                pw[1], pw[2] = nx, ny
                break


def _span(ps):
    xs = [p[1] for p in ps]
    ys = [p[2] for p in ps]
    return (max(xs) - min(xs)) + (max(ys) - min(ys))


def _segments(path):
    out = []
    a = path[0]
    for i in range(1, len(path)):
        if i == len(path) - 1 or (path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1]) != \
                (path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]):
            out.append((a, path[i]))
            a = path[i]
    return out


class PageError(Exception):
    pass


def _conn_points(cv):
    """Connection points with their net: wire ends, pins, label anchors, power pins, port points."""
    pts = []
    for a, b, c, d, n in cv.wires:
        pts.append((a, b, n, "w"))
        pts.append((c, d, n, "w"))
    for it in cv.insts:
        for num, (x, y, dv) in it.pins.items():
            pts.append((x, y, it.rec["nets"].get(num), "pin:" + it.rec["ref"] + "." + num))
    for n, x, y, d, k in cv.labels:
        pts.append((x, y, n, "label"))
    for n, x, y, d in cv.powers:
        pts.append((x, y, n, "power"))
    for n, x, y, d, r in cv.ports:
        pts.append((x, y, n, "port"))
    for n, x, y in cv.flags:
        pts.append((x, y, n, "flag"))
    return pts


def _merge_overlaps(cv):
    """Same-net wires on one line that share a length (drawn twice, or a stub along a bus) merge into one."""
    lines, rest = {}, []
    for w in cv.wires:
        a, b, c, d, n = w
        if abs(b - d) < 0.01:
            lines.setdefault((n, "h", round(b / G)), []).append([min(a, c), max(a, c)])
        elif abs(a - c) < 0.01:
            lines.setdefault((n, "v", round(a / G)), []).append([min(b, d), max(b, d)])
        else:
            rest.append(w)
    out = []
    for (n, o, k), iv in lines.items():
        iv.sort()
        cur = [iv[0]]
        for lo, hi in iv[1:]:
            if lo < cur[-1][1] - 0.01:          # a shared length: one wire
                cur[-1][1] = max(cur[-1][1], hi)
            else:
                cur.append([lo, hi])
        for lo, hi in cur:
            out.append([lo, k * G, hi, k * G, n] if o == "h" else [k * G, lo, k * G, hi, n])
    cv.wires[:] = out + rest


def _normalise(cv):
    """Split every wire at the connection points of its own net inside it; an inner point of another net is an
    error (it would join the two nets). Runs of one net drawn over each other become one wire first; two wires of
    one net that cross are split there (a junction, not a crossing that reads as two signals)."""
    _merge_overlaps(cv)
    hs = [w for w in cv.wires if abs(w[1] - w[3]) < 0.01]
    vs = [w for w in cv.wires if abs(w[0] - w[2]) < 0.01]
    cuts = set()
    for h in hs:
        for v in vs:
            if h[4] == v[4] and min(h[0], h[2]) + 0.01 < v[0] < max(h[0], h[2]) - 0.01 and                     min(v[1], v[3]) + 0.01 < h[1] < max(v[1], v[3]) - 0.01:
                cuts.add((v[0], h[1]))
    if cuts:
        out = []
        for w in cv.wires:
            pts = sorted({(x, y) for x, y in cuts if (abs(w[1] - w[3]) < 0.01 and abs(y - w[1]) < 0.01 and
                                                      min(w[0], w[2]) < x < max(w[0], w[2])) or
                          (abs(w[0] - w[2]) < 0.01 and abs(x - w[0]) < 0.01 and min(w[1], w[3]) < y < max(w[1], w[3]))},
                         key=lambda p: abs(p[0] - w[0]) + abs(p[1] - w[1]))
            cur = (w[0], w[1])
            for q in pts + [(w[2], w[3])]:
                out.append([cur[0], cur[1], q[0], q[1], w[4]])
                cur = q
        cv.wires[:] = out
    pts = _conn_points(cv)
    bykey = {}
    for x, y, n, k in pts:
        bykey.setdefault(_key(x, y), []).append((n, k))
    errs = []
    out = []
    for a, b, c, d, n in cv.wires:
        ka, kc = _key(a, b), _key(c, d)
        inner = []
        if ka[1] == kc[1]:
            rng = [(gx, ka[1]) for gx in range(min(ka[0], kc[0]) + 1, max(ka[0], kc[0]))]
        else:
            rng = [(ka[0], gy) for gy in range(min(ka[1], kc[1]) + 1, max(ka[1], kc[1]))]
        for q in rng:
            for on, k in bykey.get(q, ()):
                if on == n:
                    inner.append(q)
                elif on is not None or k.startswith("pin"):
                    errs.append(f"{cv.name}: {k} of {on} at {q[0] * G:.2f},{q[1] * G:.2f} on a wire of {n}")
        if not inner:
            out.append([a, b, c, d, n])
            continue
        seq = sorted(set(inner), key=lambda q: (q[0] - ka[0]) ** 2 + (q[1] - ka[1]) ** 2)
        cur = ka
        for q in seq + [kc]:
            out.append([cur[0] * G, cur[1] * G, q[0] * G, q[1] * G, n])
            cur = q
    # collinear overlap of different nets
    hs, vs = {}, {}
    for a, b, c, d, n in out:
        ka, kc = _key(a, b), _key(c, d)
        if ka[1] == kc[1]:
            hs.setdefault(ka[1], []).append((min(ka[0], kc[0]), max(ka[0], kc[0]), n))
        else:
            vs.setdefault(ka[0], []).append((min(ka[1], kc[1]), max(ka[1], kc[1]), n))
    for dct, nm in ((hs, "horizontal"), (vs, "vertical")):
        for line, segs in dct.items():
            segs.sort()
            for i in range(len(segs)):
                for j in range(i + 1, len(segs)):
                    if segs[j][0] >= segs[i][1]:
                        break
                    if segs[i][2] != segs[j][2]:
                        errs.append(f"{cv.name}: {nm} wires of {segs[i][2]} and {segs[j][2]} overlap at {line * G:.2f}")
    cv.errors = getattr(cv, "errors", []) + errs
    cv.wires = out


def _components(cv):
    """Union-find over connection points joined by wires: point key -> root."""
    par = {}

    def f(k):
        while par.setdefault(k, k) != k:
            par[k] = par[par[k]]
            k = par[k]
        return k

    def u(a, b):
        ra, rb = f(a), f(b)
        if ra != rb:
            par[ra] = rb
    for a, b, c, d, n in cv.wires:
        u(_key(a, b), _key(c, d))
    for x, y, n, k in _conn_points(cv):
        f(_key(x, y))
    return f


def _name_pieces(cv, glob=()):
    """Every wired piece of a signal net carries a label (its name); a piece without one gets a local label on its
    longest horizontal wire (or its longest wire). A net on several pages gets a global label, whose outline never
    sits across a wire: it goes at the end of a short stub."""
    f = _components(cv)
    have = set()
    for n, x, y, d, k in cv.labels:
        have.add((n, f(_key(x, y))))
    for n, x, y, d in cv.powers:
        have.add((n, f(_key(x, y))))
    pieces = {}
    for w in cv.wires:
        n = w[4]
        if n is None:
            continue
        r = f(_key(w[0], w[1]))
        pieces.setdefault((n, r), []).append(w)
    allb = cv.boxes(with_wires=False)
    boxes = [b for _, b, _ in allb]
    # the same without the reference and value of two-pin parts: they move off a label afterwards (_nudge_fields)
    relaxed = [b for k, b, o in allb if not (k == "text" and isinstance(o, Inst) and len(o.pins) == 2)]
    wires = [w for w in cv.wires]
    for (n, r), ws in pieces.items():
        others = [(min(w[0], w[2]) - 0.3, min(w[1], w[3]) - 0.3, max(w[0], w[2]) + 0.3, max(w[1], w[3]) + 0.3)
                  for w in wires if w[4] != n]
        mine = [w for w in wires if w[4] == n]
        if (n, r) in have:
            continue
        gl = n in glob
        if K.is_power(n):
            _power_piece(cv, n, ws, boxes, others)
            continue
        best = None
        stub = None
        allw = sorted(ws, key=lambda w: -(abs(w[2] - w[0]) * 3 + abs(w[3] - w[1])))

        B = [boxes]

        def fits(x0, y0, dd, extra=None):
            boxes = B[0]
            if any(ow[0] <= x0 <= ow[2] and ow[1] <= y0 <= ow[3] for ow in others):
                return False        # never on another net's wire
            lb = label_box(n, x0, y0, dd, gl)
            inner = (lb[0] + 0.4, lb[1] + 0.4, lb[2] - 0.4, lb[3] - 0.4)
            for w in mine:      # nor across the net's own wires (other than the one it sits on)
                wb = (min(w[0], w[2]), min(w[1], w[3]), max(w[0], w[2]), max(w[1], w[3]))
                if wb[0] - 0.01 <= x0 <= wb[2] + 0.01 and wb[1] - 0.01 <= y0 <= wb[3] + 0.01:
                    continue
                if overlap(inner, (wb[0] - 0.01, wb[1] - 0.01, wb[2] + 0.01, wb[3] + 0.01)):
                    return False
            shrink = (lb[0] + 0.3, lb[1] + 0.3, lb[2] - 0.3, lb[3] - 0.3)
            if any(overlap(lb, bb, 0.2) for bb in boxes) or any(overlap(shrink, ow) for ow in others):
                return False
            if extra and (any(overlap(extra, bb, 0.0) for bb in boxes) or any(overlap(extra, ow) for ow in others)):
                return False
            return True
        for B[0], lens in ((boxes, (1, 2, 3)), (relaxed, (1, 2, 3, 4, 5))):
            if best is not None:
                break
            # 1. on a horizontal wire, text along it
            for a, b, c, d_, _ in ([] if gl else allw):
                if abs(b - d_) < 0.01:
                    for x0, dd in ((min(a, c) + G, (1, 0)), (max(a, c) - G, (-1, 0))):
                        if min(a, c) < x0 < max(a, c) and fits(x0, b, dd):
                            best = (x0, b, dd)
                            break
                if best:
                    break
            # 2. a short stub off a wire, the label horizontal at its end
            if best is None:
                for a, b, c, d_, _ in allw:
                    hz = abs(b - d_) < 0.01
                    L = abs(c - a) + abs(d_ - b)
                    k = int(round(L / G))
                    for t in range(1, k):
                        px = sn(min(a, c) + t * G) if hz else a
                        py = b if hz else sn(min(b, d_) + t * G)
                        for L, (sx, sy) in [(L, v) for L in lens for v in (((0, -1), (0, 1)) if hz else ((1, 0), (-1, 0)))]:
                            ex, ey = px + sx * GRID * L, py + sy * GRID * L
                            seg = (min(px, ex) - 0.2, min(py, ey) - 0.2, max(px, ex) + 0.2, max(py, ey) + 0.2)
                            segi = (min(px, ex) + (0.3 if sx else -0.2), min(py, ey) + (0.3 if sy else -0.2),
                                    max(px, ex) - (0.3 if sx else -0.2), max(py, ey) - (0.3 if sy else -0.2))
                            for dd in (((1, 0), (-1, 0)) if hz else ((sx, sy),)):
                                if fits(ex, ey, dd, segi):
                                    best, stub = (ex, ey, dd), ((px, py), (ex, ey))
                                    break
                            if best:
                                break
                        if best:
                            break
                    if best:
                        break
            # 3. on a vertical wire, text up along it
            if best is None:
                for a, b, c, d_, _ in ([] if gl else allw):
                    if abs(a - c) < 0.01:
                        for y0, dd in ((max(b, d_) - G, (0, -1)), (min(b, d_) + G, (0, 1))):
                            if min(b, d_) < y0 < max(b, d_) and fits(a, y0, dd):
                                best = (a, y0, dd)
                                break
                    if best:
                        break
        if best is None:
            # no clear place: on the longest horizontal wire from its start (the fields of the parts move off it
            # afterwards, _nudge_fields), else up a vertical one
            a, b, c, d_, _ = allw[0]
            best = (min(a, c) + G if abs(b - d_) < 0.01 else a, b if abs(b - d_) < 0.01 else max(b, d_) - G,
                    (1, 0) if abs(b - d_) < 0.01 else (0, -1))
            best = (sn(best[0]), sn(best[1]), best[2])
            cv.errors = getattr(cv, "errors", []) + [f"no room for the label of {n}"]
        if stub:
            cv.wires.append([stub[0][0], stub[0][1], stub[1][0], stub[1][1], n])
            others.append((min(stub[0][0], stub[1][0]) - 0.3, min(stub[0][1], stub[1][1]) - 0.3,
                           max(stub[0][0], stub[1][0]) + 0.3, max(stub[0][1], stub[1][1]) + 0.3))
        cv.labels.append([n, best[0], best[1], best[2], None])
        boxes.append(label_box(n, best[0], best[1], best[2], gl))
        relaxed.append(boxes[-1])
    _normalise(cv)


def _power_piece(cv, n, ws, boxes, others):
    """A wired piece of a supply without a power symbol: one on a short stub off its longest wire."""
    gnd = n == "GND"
    for a, b, c, d_, _ in sorted(ws, key=lambda w: -(abs(w[2] - w[0]) + abs(w[3] - w[1]))):
        hz = abs(b - d_) < 0.01
        k = int(round((abs(c - a) + abs(d_ - b)) / G))
        for t in range(1, k):
            px = sn(min(a, c) + t * G) if hz else a
            py = b if hz else sn(min(b, d_) + t * G)
            for L, (sx, sy) in [(L, v) for L in (1, 2, 3, 4, 5) for v in ((0, 1) if gnd else (0, -1), (1, 0), (-1, 0),
                                                                          (0, -1) if gnd else (0, 1))]:
                if hz == (sx == 0) or True:
                    pass
                if (hz and sy == 0) or (not hz and sx == 0):
                    continue
                ex, ey = px + sx * GRID * L, py + sy * GRID * L
                dd = (0, 1) if gnd else (0, -1)
                if sy != 0 and (sy > 0) != gnd:
                    dd = (sx, sy)
                pb = power_box(n, ex, ey, dd)
                seg = (min(px, ex) + (0.3 if sx else -0.2), min(py, ey) + (0.3 if sy else -0.2),
                       max(px, ex) - (0.3 if sx else -0.2), max(py, ey) - (0.3 if sy else -0.2))
                if any(overlap(pb, bb, 0.1) for bb in boxes) or any(overlap(pb, ow) for ow in others) or                         any(overlap(seg, bb) for bb in boxes) or any(overlap(seg, ow) for ow in others):
                    continue
                cv.wires.append([px, py, ex, ey, n])
                cv.powers.append([n, ex, ey, dd])
                boxes.append(pb)
                return
    # no clear place: the symbol still goes on (a piece without it would be a separate net), at the middle of the
    # longest wire, pointing its usual way
    a, b, c, d_, _ = max(ws, key=lambda w: abs(w[2] - w[0]) + abs(w[3] - w[1]))
    x, y = sn((a + c) / 2), sn((b + d_) / 2)
    cv.powers.append([n, x, y, (0, 1) if gnd else (0, -1)])
    cv.errors = getattr(cv, "errors", []) + [f"no room for a power symbol of {n}"]


def check(cv):
    """Geometry checks of a finished page; returns a list of problems (empty = clean)."""
    probs = list(dict.fromkeys(getattr(cv, "errors", [])))
    f = _components(cv)
    # 1. each piece one net
    comp_net = {}
    for x, y, n, k in _conn_points(cv):
        if n is None:
            continue
        r = f(_key(x, y))
        if r in comp_net and comp_net[r][0] != n:
            probs.append(f"short: {comp_net[r][0]} ({comp_net[r][1]}) and {n} ({k}) at {x:.2f},{y:.2f}")
        comp_net.setdefault(r, (n, k))
    # 2. every pin connected: a wire end, label, power symbol or NC at it, or another pin of its net
    cnt = {}
    for x, y, n, k in _conn_points(cv):
        cnt.setdefault(_key(x, y), []).append(k)
    ncs = {_key(a, b) for a, b in cv.ncs}
    for it in cv.insts:
        for num, (x, y, dv) in it.pins.items():
            n = it.rec["nets"].get(num)
            kk = _key(x, y)
            if n is None:
                if kk not in ncs and len(cnt[kk]) < 2:
                    probs.append(f"{it.rec['ref']}.{num}: no-connect without its flag")
                continue
            if len(cnt[kk]) < 2:
                probs.append(f"{it.rec['ref']}.{num} ({n}): not connected")
    # 2b. no dangling wire end
    for a, b, c, d_, n in cv.wires:
        for x, y in ((a, b), (c, d_)):
            if len(cnt.get(_key(x, y), [])) < 2:
                probs.append(f"dangling wire end of {n} at {x:.2f},{y:.2f}")
    # 3. overlaps: bodies against bodies and texts; texts against texts; wires through bodies
    bx = cv.boxes(with_wires=False)
    bodies = [(b, o) for k, b, o in bx if k == "body"]
    pinz = [(b, o) for k, b, o in bx if k == "pins"]
    texts = [(k, b, o) for k, b, o in bx if k in ("text", "label", "power")]
    for i, (b, o) in enumerate(bodies):
        for b2, o2 in bodies[i + 1:]:
            if overlap(b, b2, 0.3):
                probs.append(f"bodies overlap: {o.rec['ref']} {o2.rec['ref']}")
        for k, t, o2 in texts:
            if o2 is o:
                continue
            if overlap(b, t, 0.3):
                probs.append(f"{k} over body {o.rec['ref']}: {getattr(o2, 'rec', {}).get('ref', o2)}")
    for b, o in pinz:
        for k, t, o2 in texts:
            if k != "power" and overlap(b, t, 0.3):     # (a power symbol stands at a pin end)
                probs.append(f"{k} over the pins of {o.rec['ref']}: {_nm(o2)}")
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            if overlap(texts[i][1], texts[j][1], 0.25):
                a, b = texts[i], texts[j]
                if a[0] == "power" and b[0] == "power" and a[2] == b[2]:
                    continue
                probs.append(f"texts overlap: {a[0]} {_nm(a[2])} / {b[0]} {_nm(b[2])} at {a[1][0]:.1f},{a[1][1]:.1f}")
    for a, b, c, d, n in cv.wires:
        w = (min(a, c), min(b, d), max(a, c), max(b, d))
        for bb, o in bodies:
            inner = (bb[0] + 0.5, bb[1] + 0.5, bb[2] - 0.5, bb[3] - 0.5)
            if _seg_hits(w, inner):
                probs.append(f"wire {n} through {o.rec['ref']}")
        for bb, o in pinz:      # along the pins of an IC (over their numbers and names), not just to a pin end
            inner = (bb[0] + 0.5, bb[1] + 0.5, bb[2] - 0.5, bb[3] - 0.5)
            if _seg_hits(w, inner) and not any(_seg_hits(w, (bd[0] + 0.5, bd[1] + 0.5, bd[2] - 0.5, bd[3] - 0.5))
                                               for bd, o2 in bodies if o2 is o):
                probs.append(f"wire {n} along the pins of {o.rec['ref']}")
        for k, t, o in texts:
            if k == "power" and o == n and (abs(a - c) < 0.01 and abs(a - (t[0] + t[2]) / 2) < 0.2 or
                                            abs(b - d) < 0.01 and abs(b - (t[1] + t[3]) / 2) < 0.2):
                continue        # the wire to the symbol's own stem
            if k == "label" and o == n and (abs(b - d) < 0.01 and t[1] < b <= t[3] + 0.01 and t[2] - t[0] > t[3] - t[1] or
                                            abs(a - c) < 0.01 and t[0] <= a < t[2] and t[3] - t[1] > t[2] - t[0]):
                continue        # a label sitting along its own wire
            tt = (t[0] + 0.3, t[1] + 0.3, t[2] - 0.3, t[3] - 0.3)
            if _seg_hits(w, tt):
                probs.append(f"wire {n} through {k} {_nm(o)}")
    # 4. inside the frame, clear of the title block
    for k, b, o in bx:
        if k == "keep":
            continue
        if b[0] < INNER or b[1] < INNER or b[2] > PAGE_W - INNER or b[3] > PAGE_H - INNER:
            probs.append(f"{k} {_nm(o)} outside the frame")
        elif overlap(b, (PAGE_W - FRAME - TB_W, PAGE_H - FRAME - TB_H, PAGE_W, PAGE_H)):
            probs.append(f"{k} {_nm(o)} over the title block")
    return probs


def _nm(o):
    if isinstance(o, Inst):
        return o.rec["ref"]
    return str(o)


def _seg_hits(w, b):
    if b[0] >= b[2] or b[1] >= b[3]:
        return False
    return w[0] <= b[2] and b[0] <= w[2] and w[1] <= b[3] and b[1] <= w[3]


# ------------------------------------------------------------------ writing
def junctions(cv):
    cnt = {}
    for a, b, c, d, n in cv.wires:
        cnt[_key(a, b)] = cnt.get(_key(a, b), 0) + 1
        cnt[_key(c, d)] = cnt.get(_key(c, d), 0) + 1
    for it in cv.insts:
        for num, (x, y, dv) in it.pins.items():
            k = _key(x, y)
            if k in cnt:
                cnt[k] += 1
    for n, x, y, d in cv.powers:
        k = _key(x, y)
        if k in cnt:
            cnt[k] += 1
    return [(k[0] * G, k[1] * G) for k, c in cnt.items() if c >= 3]


def fmt(v):
    return K.fmt(round(v, 4))


DATE, REV = "", ""      # title block of every sheet (set through bdgen.readable.configure)
TOTAL_PAGES = [0]        # set by pages.write_project before the pages are written


def title_comments(page_no):
    """Title block lines on every sheet: the sheet count, drawn by, checked by (left blank for the reviewer)."""
    return (f'\t\t(comment 1 "Sheet {page_no} of {TOTAL_PAGES[0]}")\n\t\t(comment 2 {K.q("Drawn: " + K.DRAWN)})\n'
            '\t\t(comment 3 "Checked:")\n')


def short_title(t, most=58):
    """The title as it fits KiCad's title block (the sheet name keeps the whole title): cut at the last comma or
    "and" before the limit."""
    if len(t) <= most:
        return t
    cut = max(t.rfind(", ", 0, most), t.rfind(" and ", 0, most))
    return t[:cut] if cut > 20 else t[:most]


def render(cv, path, page_no):
    """The page's .kicad_sch text."""
    u0 = K.uid("sheet", cv.name)
    out = [f'(kicad_sch\n\t(version 20250610)\n\t(generator {K.q(K.GENERATOR)})\n\t(generator_version "1")\n'
           f'\t(uuid {K.q(u0)})\n\t(paper "A3")\n'
           f'\t(title_block\n\t\t(title {K.q(short_title(getattr(cv, "display", cv.title)))})\n\t\t(date {K.q(DATE)})\n\t\t(rev {K.q(REV)})\n'
           f'\t\t(company {K.q(K.COMPANY)})\n{title_comments(page_no)}\t)\n'
           "\t(lib_symbols\n"]
    syms = {it.sym.lib_id: it.sym for it in cv.insts}
    if any(n != "GND" for n, *_ in cv.powers):
        r = K.rail_symbol()
        syms[r.lib_id] = r
    if any(n == "GND" for n, *_ in cv.powers):
        g = K.lib_symbol("power", "GND")
        syms[g.lib_id] = g
    if cv.flags:
        fl = K.lib_symbol("power", "PWR_FLAG")
        syms[fl.lib_id] = fl
    for s in sorted(syms.values(), key=lambda s: s.lib_id):
        out.append("\t\t" + s.block + "\n")
    out.append("\t)\n")
    spath = K.q("/" + K.uid("root") + "/" + u0)
    seen = {}
    for it in cv.insts:
        ref, unit = it.rec["ref"], it.rec["unit"]
        key = (ref, unit)
        seen[key] = seen.get(key, 0) + 1
        u = K.uid(cv.name, ref, unit, seen[key])
        mir = f"\t\t(mirror {it.mirror})\n" if it.mirror else ""
        out.append(f'\t(symbol\n\t\t(lib_id {K.q(it.sym.lib_id)})\n\t\t(at {fmt(it.x)} {fmt(it.y)} {it.rot})\n{mir}'
                   f'\t\t(unit {unit})\n\t\t(exclude_from_sim no)\n\t\t(in_bom {"no" if (it.rec.get("nobom") or (it.sym.lib_id == "Mechanical:MountingHole_Pad" and str(it.rec["value"]) == "MountingHole_Pad")) else "yes"})\n'
                   f'\t\t(on_board yes)\n'
                   f'\t\t(dnp {"yes" if it.rec["dnp"] else "no"})\n\t\t(uuid {K.q(u)})\n')
        # KiCad draws a field at (field angle + symbol rotation) and keeps it readable by turning the justification:
        # horizontal text needs field angle 0 on a symbol at 0 or 180 degrees, 90 at 90 or 270; at 90 and 180 the
        # left/right justification comes out mirrored
        fa = 0 if it.rot in (0, 180) else 90
        flip = it.rot in (90, 180)
        flds = it.fields or []
        shown = {0: flds[0] if len(flds) > 0 else None, 1: flds[1] if len(flds) > 1 else None}
        props = [("Reference", ref), ("Value", it.rec["value"]), ("Footprint", it.rec["footprint"]),
                 ("Datasheet", ""), ("Description", it.rec["note"]),
                 ("MPN", K.resolve_pn(it.rec["pn"], it.rec["value"], ref)),
                 ("Manufacturer", it.rec["mfr"])]
        for i, (k, v) in enumerate(props):
            f = shown.get(i)
            if f is None:
                out.append(f'\t\t(property {K.q(k)} {K.q(v)} (at {fmt(it.x)} {fmt(it.y)} 0) (hide yes)'
                           f' (effects (font (size 1.27 1.27))))\n')
            else:
                _, x, y, j = f
                if flip and j != "center":
                    j = {"left": "right", "right": "left"}[j]
                jj = "" if j == "center" else f" (justify {j})"
                out.append(f'\t\t(property {K.q(k)} {K.q(v)} (at {fmt(x)} {fmt(y - 0.0)} {fa})'
                           f' (effects (font (size 1.27 1.27)){jj}))\n')
        for n in it.sym.unit_pins(unit):
            out.append(f'\t\t(pin {K.q(n)} (uuid {K.q(K.uid(u, "pin", n))}))\n')
        out.append(f'\t\t(instances\n\t\t\t(project {K.q(K.PROJECT)}\n\t\t\t\t(path {spath}\n\t\t\t\t\t(reference {K.q(ref)})'
                   f'\n\t\t\t\t\t(unit {unit})\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n')
    for i, (n, x, y, d) in enumerate(cv.powers):
        out.append(_power_item(n, x, y, d, K.uid(cv.name, "pwr", i), spath))
    for i, (n, x, y) in enumerate(cv.flags):
        out.append(_flag_item(n, x, y, K.uid(cv.name, "flg", i), spath))
    for i, (a, b, c, d, n) in enumerate(cv.wires):
        out.append(f'\t(wire (pts (xy {fmt(a)} {fmt(b)}) (xy {fmt(c)} {fmt(d)})) (stroke (width 0) (type default))'
                   f' (uuid {K.q(K.uid(cv.name, "w", i))}))\n')
    for i, (x, y) in enumerate(junctions(cv)):
        out.append(f'\t(junction (at {fmt(x)} {fmt(y)}) (diameter 0) (color 0 0 0 0) (uuid {K.q(K.uid(cv.name, "j", i))}))\n')
    for i, (x, y) in enumerate(cv.ncs):
        out.append(f'\t(no_connect (at {fmt(x)} {fmt(y)}) (uuid {K.q(K.uid(cv.name, "nc", i))}))\n')
    LANG = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
    for i, (n, x, y, d, kind) in enumerate(cv.labels):
        ang = LANG[tuple(d)]
        just = "left" if ang in (0, 90) else "right"
        u = K.uid(cv.name, "lab", i)
        if kind == "global":
            out.append(f'\t(global_label {K.q(n)} (shape bidirectional) (at {fmt(x)} {fmt(y)} {ang})'
                       f' (effects (font (size 1.27 1.27)) (justify {just})) (uuid {K.q(u)})'
                       f' (property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at {fmt(x + d[0] * (tw(n) + 4.2))} {fmt(y)} 0)'
                       f' (effects (font (size 1.27 1.27)) (justify {just}))))\n')
        else:
            out.append(f'\t(label {K.q(n)} (at {fmt(x)} {fmt(y)} {ang}) (effects (font (size 1.27 1.27))'
                       f' (justify {just} bottom)) (uuid {K.q(u)}))\n')
    for i, (s, x, y, z, bd, j) in enumerate(cv.texts):
        jj = {"left": "left bottom", "right": "right bottom", "center": "bottom"}[j]
        out.append(f'\t(text {K.q(s)} (exclude_from_sim no) (at {fmt(x)} {fmt(y)} 0)'
                   f' (effects (font (size {z} {z}){" (bold yes)" if bd else ""}) (justify {jj}))'
                   f' (uuid {K.q(K.uid(cv.name, "t", i))}))\n')
    for i, (a, b, c, d) in enumerate(cv.frames):
        out.append(f'\t(rectangle (start {fmt(a)} {fmt(b)}) (end {fmt(c)} {fmt(d)})'
                   f' (stroke (width 0.2) (type dash) (color 120 120 120 1)) (fill (type none))'
                   f' (uuid {K.q(K.uid(cv.name, "fr", i))}))\n')
    out += graphics(cv)
    out.append("\t(embedded_fonts no)\n)\n")
    return "".join(out)


def graphics(cv):
    """Solid boxes and polylines (block diagrams)."""
    out = []
    for i, (a, b, c, d_, fill) in enumerate(getattr(cv, "rects", [])):
        fl = f"(fill (type color) (color {fill}))" if fill else "(fill (type none))"
        out.append(f'\t(rectangle (start {fmt(a)} {fmt(b)}) (end {fmt(c)} {fmt(d_)}) (stroke (width 0.3) (type solid))'
                   f' {fl} (uuid {K.q(K.uid(cv.name, "rc", i))}))\n')
    for i, (pts, wd) in enumerate(getattr(cv, "lines", [])):
        pp = " ".join(f"(xy {fmt(x)} {fmt(y)})" for x, y in pts)
        out.append(f'\t(polyline (pts {pp}) (stroke (width {wd}) (type solid)) (fill (type none))'
                   f' (uuid {K.q(K.uid(cv.name, "pl", i))}))\n')
    return out


def _power_item(net, x, y, d, u, spath):
    gnd = net == "GND"
    sym = "power:GND" if gnd else f"{K.LIB}:RAIL"
    rot = (K.GND_ROT if gnd else K.RAIL_ROT)[tuple(d)]
    ref = K.power_ref("#PWR")
    tip = 3.2 if gnd else 2.54
    if d[0] == 0:
        vx, vy, just = x, y + d[1] * (tip + 1.6), ""
    else:
        vx, vy = x + d[0] * (tip + 0.8), y
        want = "left" if d[0] > 0 else "right"
        if rot == 90:
            want = {"left": "right", "right": "left"}[want]
        just = f" (justify {want})"
    return (f'\t(symbol\n\t\t(lib_id {K.q(sym)})\n\t\t(at {fmt(x)} {fmt(y)} {rot})\n\t\t(unit 1)\n'
            f'\t\t(exclude_from_sim no)\n\t\t(in_bom no)\n\t\t(on_board no)\n\t\t(dnp no)\n\t\t(uuid {K.q(u)})\n'
            f'\t\t(property "Reference" {K.q(ref)} (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Value" {K.q(net)} (at {fmt(vx)} {fmt(vy)} {90 if rot in (90, 270) else 0})'
            f'{" (hide yes)" if gnd else ""} (effects (font (size 1.27 1.27)){just}))\n'
            f'\t\t(property "Footprint" "" (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Datasheet" "" (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(pin "1" (uuid {K.q(K.uid(u, "pin", "1"))}))\n'
            f'\t\t(instances\n\t\t\t(project {K.q(K.PROJECT)}\n\t\t\t\t(path {spath}'
            f'\n\t\t\t\t\t(reference {K.q(ref)})\n\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n')


def _flag_item(net, x, y, u, spath):
    ref = K.power_ref("#FLG")
    return (f'\t(symbol\n\t\t(lib_id "power:PWR_FLAG")\n\t\t(at {fmt(x)} {fmt(y)} 0)\n\t\t(unit 1)\n'
            f'\t\t(exclude_from_sim no)\n\t\t(in_bom no)\n\t\t(on_board no)\n\t\t(dnp no)\n\t\t(uuid {K.q(u)})\n'
            f'\t\t(property "Reference" {K.q(ref)} (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Value" "PWR_FLAG" (at {fmt(x)} {fmt(y - 3.8)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Footprint" "" (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Datasheet" "" (at {fmt(x)} {fmt(y)} 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(pin "1" (uuid {K.q(K.uid(u, "pin", "1"))}))\n'
            f'\t\t(instances\n\t\t\t(project {K.q(K.PROJECT)}\n\t\t\t\t(path {spath}'
            f'\n\t\t\t\t\t(reference {K.q(ref)})\n\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n')
