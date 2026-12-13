"""Drawing recipes: how a circuit is drawn on a Canvas (draw.py).

- gsym: a generated IC symbol with its pins arranged as the data sheet's application circuit wants them (sides, order,
  empty rows where a pin's parts hang or stand). The pins, names, types and units do not change.
- IcBlock: an IC with the two-pin parts that serve its pins drawn at those pins: a part to GND hangs below the pin's
  wire, a part to a supply stands above it, a part between two pins of one side bridges them, a series part sits in
  line and the net goes on past it; decoupling capacitors of the IC's supply pins in a bank under it.
- bank / column / grid: arrays of identical parts drawn compactly with one rail wire and a note.
Every open end becomes a port (draw.Canvas.port): routed to the net's other ends on the page, or labelled.
"""
import math
import re

from . import draw as D
from . import kisch as K

G, GRID = D.G, D.GRID
sn = D.sn
NET_PINS = {}           # net -> set of (ref, pin): the whole design (set by pages.build)


# ------------------------------------------------------------------ symbols with arranged pins
def _descr(sym):
    m = re.search(r'\(property "Description" "((?:\\.|[^"\\])*)"', sym.block)
    return m.group(1).replace('\\"', '"') if m else ""


def gsym(base, units):
    """Re-arranged generated symbol: units = [dict(L=[...], R=[...], T=[...], B=[...])], entries pin numbers or pin
    names (a name takes every pin of that name, in pin-number order) or an int (that many empty rows / columns).
    Every pin of the base symbol must be placed exactly once."""
    lib, name = base.lib_id.split(":")
    pins_by_unit = {}
    for num, p in base.pins.items():
        pins_by_unit.setdefault(p[2], []).append((num, p[0], p[1]))
    rows = []
    for ui, spec in enumerate(units, start=1):
        avail = {n: (n, nm, et) for n, nm, et in pins_by_unit.get(ui, [])}
        used = set()

        def expand(lst):
            out = []
            for e in lst:
                if isinstance(e, int):
                    out += [None] * e
                    continue
                e = str(e)
                hit = sorted((n for n, (_, nm, _) in avail.items() if nm == e and n not in used),
                             key=lambda s: (len(s), s))
                if not hit and e in avail and e not in used:
                    hit = [e]
                if not hit:
                    raise SystemExit(f"gsym {name}: pin {e} not found or used twice")
                for h in hit:
                    used.add(h)
                    out.append(avail[h])
            return out
        L, R = expand(spec.get("L", [])), expand(spec.get("R", []))
        T, B = expand(spec.get("T", [])), expand(spec.get("B", []))
        left = set(avail) - used
        if left:
            raise SystemExit(f"gsym {name} unit {ui}: pins not placed {sorted(left)}")
        rows.append((spec.get("title", f"{name} ({ui})"), L, R, T, B))
    return make_symbol(name, rows, base.ref_prefix, lib, _descr(base))


def make_symbol(name, units, ref_prefix, lib, descr):
    """As kisch.make_symbol, but None entries are empty rows on any side (also top and bottom: an empty column)."""
    pins, subs = {}, []
    nums = [len(str(p[0])) for u in units for side in u[1:] for p in side if p]
    plen = GRID if max(nums + [1]) <= 2 else 2 * GRID
    for ui, (title, left, right, top, bottom) in enumerate(units, start=1):
        n = max(len(left), len(right), 1)
        wl = max([len(p[1]) for p in left if p] + [3]) * 1.27 * 0.75
        wr = max([len(p[1]) for p in right if p] + [3]) * 1.27 * 0.75
        # a left and a right pin name on one row never meet (KiCad pin names: about 1.15 mm a character)
        pair = max([(len(a[1]) + len(b[1])) * 1.15 + 3.5 for a, b in zip(left, right) if a and b] + [0])
        th = math.ceil((max([len(p[1]) for p in top if p] + [0]) * 1.27 * 0.75 + 1.27) / GRID) * GRID if top else 0
        bh = math.ceil((max([len(p[1]) for p in bottom if p] + [0]) * 1.27 * 0.75 + 1.27) / GRID) * GRID if bottom else 0
        tspan = (len(top) - 1) * GRID if top else 0
        bspan = (len(bottom) - 1) * GRID if bottom else 0
        w = K.snap(max(wl + wr + 5.08, pair, 10.16, max(tspan, bspan) + 2 * GRID))
        w = math.ceil(w / (2 * GRID)) * 2 * GRID
        h = n * GRID + GRID + th + bh
        h = math.ceil(h / GRID) * GRID
        x0, x1 = -w / 2, w / 2
        y0 = h / 2
        body = (f'(symbol {K.q(f"{name}_{ui}_1")}\n\t\t\t\t(rectangle (start {K.fmt(x0)} {K.fmt(y0)}) (end {K.fmt(x1)} {K.fmt(-y0)})'
                f' (stroke (width 0.254) (type default)) (fill (type background)))')
        for side, plist in enumerate((left, right, top, bottom)):
            span = tspan if side == 2 else bspan
            for i, pin in enumerate(plist):
                if pin is None:
                    continue
                num, pname, et = pin
                if side < 2:
                    y = K.snap(y0 - th - GRID - i * GRID)
                    x = x0 - plen if side == 0 else x1 + plen
                    ang = 0 if side == 0 else 180
                else:
                    x = K.snap(i * GRID - span / 2)
                    x = round(x / GRID) * GRID if (span / GRID) % 2 == 0 else x
                    y = K.snap(y0 + plen) if side == 2 else K.snap(-y0 - plen)
                    ang = 270 if side == 2 else 90
                pins[str(num)] = (pname, et, ui, x, y, ang)
                body += (f'\n\t\t\t\t(pin {et} line (at {K.fmt(x)} {K.fmt(y)} {ang}) (length {K.fmt(plen)})'
                         f' (name {K.q(pname)} (effects (font (size 1.27 1.27))))'
                         f' (number {K.q(num)} (effects (font (size 1.27 1.27)))))')
        subs.append(body + "\n\t\t\t)")
    lib_id = f"{lib}:{name}"
    block = (f'(symbol {K.q(lib_id)}\n\t\t\t(pin_names (offset 0.508))\n\t\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)\n'
             f'\t\t\t(property "Reference" {K.q(ref_prefix)} (at 0 0 0) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Value" {K.q(name)} (at 0 0 0) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Footprint" "" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Datasheet" "" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Description" {K.q(descr)} (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             + "\t\t\t" + "\n\t\t\t".join(subs) + "\n\t\t)")
    return K.Symbol(lib_id, block, pins, list(range(1, len(units) + 1)), ref_prefix)


# ------------------------------------------------------------------ two-pin parts
def two_pins(rec):
    return [n for n in rec["sym"].unit_pins(rec["unit"])]


def other(rec, net):
    a, b = two_pins(rec)
    na, nb = rec["nets"][a], rec["nets"][b]
    return nb if na == net else na


def pin_of(rec, net):
    a, b = two_pins(rec)
    return a if rec["nets"][a] == net else b


def orient(rec, near, d):
    """Rotation that puts pin near of a two-pin part at the end facing d (screen direction of the far pin as seen from
    near: (0, 1) = far pin below, (0, -1) above, (1, 0) right, (-1, 0) left). Returns (rot, offset of near from
    origin, offset of far from origin)."""
    a, b = two_pins(rec)
    far = b if near == a else a
    for rot in (0, 180, 90, 270):
        it = D.Inst(rec, 0, 0, rot)
        pn, pf = it.pins[near], it.pins[far]
        v = (pf[0] - pn[0], pf[1] - pn[1])
        if (v[0] == 0 and d[0] == 0 and v[1] * d[1] > 0) or (v[1] == 0 and d[1] == 0 and v[0] * d[0] > 0):
            return rot, (pn[0], pn[1]), (pf[0], pf[1])
    raise SystemExit(f"cannot orient {rec['ref']}")


def place2(cv, rec, near, x, y, d, fields="auto"):
    """Two-pin part with pin near at (x, y), its far pin in direction d. Returns (inst, far point)."""
    rot, pn, pf = orient(rec, near, d)
    if fields == "auto":
        fields = "right" if d[0] == 0 else "hz"
    it = cv.sym(rec, x - pn[0], y - pn[1], rot, fields=fields)
    return it, (x - pn[0] + pf[0], y - pn[1] + pf[1])


def text_w(rec):
    return max(D.tw(rec["ref"]), D.tw(str(rec["value"])))


def pitch(rec, extra=0.0):
    return math.ceil((text_w(rec) + 6.0 + extra) / GRID) * GRID


def end(cv, net, x, y, d, local_pins=(), route=True):
    """The far end of a wire on net at (x, y), leaving in d: a power symbol for a supply (rail up, GND down), nothing
    when every pin of the net is drawn here (local_pins), else a port."""
    if net is None:
        cv.nc(x, y)
        return
    if K.is_power(net):
        cv.power(net, x, y)
        return
    if NET_PINS.get(net) and NET_PINS[net] <= set(local_pins):
        return
    cv.port(net, x, y, d, route)


# ------------------------------------------------------------------ IC with its parts
class IcBlock:
    """An IC unit and the two-pin parts that serve it, drawn on a new Canvas with the IC origin at (0, 0)."""

    def __init__(self, ic, parts, caps_below=True, bank_cols=6, keep_labels=(), port_route=True, note=None,
                 side_room=None, fields="above", bank_by_note=False, rail_series=False, at_pins=(), skip=(), bank_pos="below", side_cols=4, pulls_apart=False):
        self.pulls_apart = pulls_apart
        self.side_cols = side_cols
        self.bank_pos = bank_pos
        self.skip = set(skip)               # pin nets the caller draws itself
        self.bank_by_note = bank_by_note
        self.rail_series = rail_series      # True or a set of pin nets: parts fed from a supply drawn in line
        self.at_pins = set(at_pins)         # supplies whose capacitors hang at the side pin instead of the bank
        self.ic, self.parts = ic, list(parts)
        self.cv = D.Canvas()
        self.caps_below, self.bank_cols = caps_below, bank_cols
        self.keep_labels = set(keep_labels)      # nets that end in a label even if routable
        self.port_route = port_route
        self.loose = []
        self.fields = fields
        self.draw()

    # classification of the parts
    def classify(self, it):
        nets = it.rec["nets"]
        side_net = {}           # net -> [(pin, side d)]
        top_nets = set()
        for num, (x, y, dv) in it.pins.items():
            n = nets[num]
            if n is None:
                continue
            if dv[1] == 0:
                side_net.setdefault(n, []).append((num, dv[0]))
            else:
                top_nets.add(n)
        att = {}        # pin group key (net, side) -> {"stand": [], "hang": [], "series": [], "bridge": []}
        decaps = {}     # rail -> [recs]
        ncap = {}       # rail -> capacitors from it to GND
        for r in self.parts:
            if len(r["sym"].unit_pins(r["unit"])) == 2 and re.match(r"Device:C", r["sym"].lib_id):
                ns = {v for v in r["nets"].values() if v}
                if "GND" in ns and len(ns) == 2:
                    ncap[(ns - {"GND"}).pop()] = ncap.get((ns - {"GND"}).pop(), 0) + 1
        for r in self.parts:
            pins = two_pins(r) if len(r["sym"].unit_pins(r["unit"])) == 2 else None
            if pins is None:
                ns = [v for v in r["nets"].values() if v]
                if len(r["sym"].unit_pins(r["unit"])) == 1 and ns and ns[0] in side_net and not K.is_power(ns[0]):
                    s = side_net[ns[0]][0][1]
                    att.setdefault((ns[0], s), {}).setdefault("stand", []).append(r)
                else:
                    self.loose.append(r)
                continue
            na, nb = r["nets"][pins[0]], r["nets"][pins[1]]
            nets2 = {na, nb}
            # decoupling of a supply the IC has on its top or bottom edge (or nowhere on a side)
            if "GND" in nets2 and len(nets2) == 2:
                rail = (nets2 - {"GND"}).pop()
                if rail and K.is_power(rail) and re.match(r"Device:C", r["sym"].lib_id) and \
                        rail not in self.at_pins and (rail not in side_net or ncap.get(rail, 0) > 2 or
                                                      self.bank_by_note or not re.search(
                                                          r"TPS2594|TPS2291|TPS22941|LM66200|TPS709|TPS7A5", self.ic["sym"].lib_id)):
                    # (one or two caps on the IN or OUT pin of an eFuse, load switch or LDO hang at that pin, as drawn
                    # in the data sheet's application circuit; more make a bank)
                    decaps.setdefault((rail, r["note"]) if self.bank_by_note else (rail, None), []).append(r)
                    continue
            # both ends on side pins of one side: a bridge
            if na in side_net and nb in side_net and "GND" not in nets2 and na != nb:
                sa = {s for _, s in side_net[na]}
                sb = {s for _, s in side_net[nb]}
                common = sa & sb
                if common and not (K.is_power(na) and K.is_power(nb)):
                    s = common.pop()
                    ya = min(it.pins[p][1] for p, ss in side_net[na] if ss == s)
                    yb = min(it.pins[p][1] for p, ss in side_net[nb] if ss == s)
                    top, bot = (na, nb) if ya < yb else (nb, na)
                    between = any(min(ya, yb) + 0.1 < py < max(ya, yb) - 0.1 and dv[0] == s
                                  for _, (px, py, dv) in it.pins.items())
                    if abs(yb - ya) >= 7.6 and not between:
                        att.setdefault((top, s), {}).setdefault("bridge", []).append((r, bot))
                        continue
            hit = None
            for n in sorted((x for x in nets2 if x and x in side_net and x != "GND"), key=lambda x: (K.is_power(x), x)):
                if K.is_power(n) and other(r, n) and K.is_power(other(r, n)) and other(r, n) != "GND":
                    continue        # a part between two supplies is not a pin's part
                hit = n
                break
            if hit is None:
                self.loose.append(r)
                continue
            far = other(r, hit)
            s = side_net[hit][0][1]
            if K.is_power(hit) and far is not None and not K.is_power(far) and not self.rail_series and                     re.match(r"Device:R", r["sym"].lib_id):
                # a pull-up from the IC's supply to a signal belongs on that signal's line, standing to the rail
                # (recipes.chain), not in line on the supply pin's stub
                self.loose.append(r)
                continue
            if self.pulls_apart and re.match(r"Device:R", r["sym"].lib_id) and far and K.is_power(far):
                self.loose.append(r)
                continue
            inline = re.match(r"Device:(L|FerriteBead|NetTie)", r["sym"].lib_id) or (
                far is not None and K.is_power(far) and far != "GND" and re.match(r"Device:R", r["sym"].lib_id)
                and (self.rail_series is True or hit in (self.rail_series or ())))
            if inline:
                kind = "series"
            elif far == "GND":
                kind = "hang"
            elif far is not None and K.is_power(far):
                kind = "stand"
            else:
                kind = "series"
            att.setdefault((hit, s), {}).setdefault(kind, []).append(r)
        return att, decaps

    def draw(self):
        cv, ic = self.cv, self.ic
        it = cv.sym(ic, 0, 0, fields=self.fields)
        self.inst = it
        att, decaps = self.classify(it)
        nets = ic["nets"]
        local = {(ic["ref"], n) for n in nets}
        for r in self.parts:
            for n in r["nets"]:
                local.add((r["ref"], n))
        self.local = local
        # side pins grouped: consecutive pins of one net on one side
        sides = {}
        for num, (x, y, dv) in it.pins.items():
            if dv[1] == 0:
                sides.setdefault(dv[0], []).append((y, num))
        for s, lst in sides.items():
            lst.sort()
            groups = []
            for y, num in lst:
                n = nets[num]
                if groups and n is not None and groups[-1][0] == n and abs(y - groups[-1][1][-1][0]) < 2 * GRID + 0.01:
                    groups[-1][1].append((y, num))
                else:
                    groups.append([n, [(y, num)]])
            groups = [g for g in groups if g[0] not in self.skip or g[0] is None]
            plans = self.plan_side(s, groups, att)
            self.emit_side(s, groups, plans)
        # top and bottom pins
        runs = {}
        for num, (x, y, dv) in it.pins.items():
            if dv[1] != 0:
                n = nets[num]
                if n is None:
                    cv.nc(x, y)
                    continue
                if K.is_power(n):
                    runs.setdefault((y, dv[1]), []).append((x, num, n))
                else:
                    cv.wire(n, (x, y), (x, y + dv[1] * GRID))
                    end(cv, n, x, y + dv[1] * GRID, (0, dv[1]), local, self.port_route)
        for (y, dy), lst in runs.items():
            lst.sort()
            grp = []
            for x, num, n in lst:
                if grp and grp[-1][-1][2] == n and abs(x - grp[-1][-1][0]) < 3 * GRID:
                    grp[-1].append((x, num, n))
                else:
                    grp.append([(x, num, n)])
            prev = []           # text extents of the symbols already on this edge (neighbours staggered)
            for g in grp:
                ye = y + dy * GRID
                # the symbol at a pin's drop when there are one or two pins; with three or more, on the bus between
                # two drops (at a drop it would make a four-way join)
                if len(g) <= 2:
                    xm = g[0][0]
                else:
                    k = (len(g) - 1) // 2
                    xm = D.sn((g[k][0] + g[k + 1][0]) / 2)
                    if any(abs(xm - x) < 0.01 for x, _, _ in g):
                        xm = g[0][0]
                net = g[0][2]
                tw2 = 0.0 if net == "GND" else D.tw(net) / 2 + 0.5
                while any(abs(ye - py) < 4.5 and xm - tw2 < px1 and px0 < xm + tw2 for px0, px1, py in prev):
                    ye += dy * 2 * GRID
                prev.append((xm - tw2, xm + tw2, ye))
                for x, num, n in g:
                    cv.wire(n, (x, y), (x, ye))
                if len(g) > 1:
                    cv.wire(net, (g[0][0], ye), (g[-1][0], ye))
                cv.power(net, xm, ye, (0, dy) if net != "GND" or dy > 0 else (0, 1))
        # reference and value above whatever sits on the top edge
        tops = [D.power_box(n, x, y, d)[1] for n, x, y, d in cv.powers if d == (0, -1) and y < it.body[1] - 0.1
                and it.body[0] - 3 < x < it.body[2] + 3]
        if tops and it.fields:
            ytop = min(tops)
            x0 = it.body[0]
            it.fields = [(it.rec["ref"], x0, ytop - 3.1, "left"), (str(it.rec["value"]), x0, ytop - 0.9, "left")]
        # decoupling under the IC (or right of it)
        self.decaps = decaps
        if decaps:
            bb = cv.bbox()
            body = it.body
            side = self.bank_pos == "right" or (self.bank_pos == "auto" and body[3] - body[1] > 30)
            if side:      # a tall IC: its decoupling beside it, banks one under the other
                y = bb[1]
                x = sn(bb[2] + 3 * GRID)
                for (rail, note), caps in decaps.items():
                    w, h = bank(cv, rail, caps, x, y, cols=self.side_cols, note=note)
                    y += h + GRID
                decaps = {}
            y = bb[3] + 4 * GRID
            x = sn(bb[0] + GRID)
            x0 = x
            rowh = 0.0
            for (rail, note), caps in decaps.items():
                cols = min(self.bank_cols, len(caps))
                pw = max(max(pitch(c) for c in caps), 3 * GRID)
                bw = cols * pw + GRID
                if x > x0 and x + bw > x0 + max(bb[2] - bb[0], 120):
                    x, y = x0, y + rowh + GRID
                    rowh = 0.0
                w, h = bank(cv, rail, caps, x, y, cols=self.bank_cols, note=note)
                x = sn(x + max(w, D.tw(note or "") + 2) + 2 * GRID)
                rowh = max(rowh, h)

    # ---- side pins: plan the parts along each pin's wire, push them out until nothing collides, then draw
    def plan_side(self, s, groups, att):
        """groups: [(net, [(y, num)])] of one side, top to bottom. Returns per group a list of elements
        [kind, rec, offset, width, extra] (offset from the stub end, outward)."""
        plans = []
        ref = self.ic["ref"]
        bb_pins = {}        # bridge bottom nets -> the bridges' far pins
        for (tn, ts), a in att.items():
            if ts == s:
                for r, bot in a.get("bridge", []):
                    bb_pins.setdefault(bot, set()).add((r["ref"], pin_of(r, bot)))

        def needs_port(net, wired):
            return not (NET_PINS.get(net) and NET_PINS[net] <= wired)
        for n, plist in groups:
            a = att.get((n, s), {}) if n is not None else {}
            el = []
            wired = {(ref, num) for _, num in plist} | bb_pins.get(n, set())
            for kind in ("stand", "hang", "series"):
                for r in a.get(kind, []):
                    for k2, v2 in r["nets"].items():
                        if v2 == n:
                            wired.add((r["ref"], k2))
            for r, bot in a.get("bridge", []):
                wired.add((r["ref"], pin_of(r, n)))
            if a.get("series") and n is not None and not K.is_power(n):
                # the pin's own net goes on elsewhere too: the series part cannot sit in line; it hangs from the pin's
                # wire with its far net's label under it (a feed from another circuit joining the pin's node), not
                # drawn apart from the pin it serves
                ser_pins = {(r["ref"], pin_of(r, n)) for r in a["series"]}
                if needs_port(n, wired - ser_pins | ser_pins) and needs_port(n, wired):
                    drops = [r for r in a["series"] if other(r, n) is not None
                             and not re.match(r"Device:(L|FerriteBead|NetTie)", r["sym"].lib_id)]
                    self.loose += [r for r in a["series"] if r not in drops]
                    a = dict(a, series=[], hang=list(a.get("hang", [])) + drops)
                    self.drop_w = getattr(self, "drop_w", {})
                    self.drop_tail = getattr(self, "drop_tail", {})
                    for r in drops:
                        far = other(r, n)
                        # a part from the far node to ground continues the drop straight down (a two-part pull-down,
                        # a series RC to ground); the far node keeps its label when it has pins drawn elsewhere
                        tail = None if K.is_power(far) else next(
                            (q for q in self.loose if len(q["sym"].unit_pins(q["unit"])) == 2
                             and far in q["nets"].values() and other(q, far) and K.is_power(other(q, far))), None)
                        if tail is not None:
                            self.loose.remove(tail)
                        self.drop_tail[r["ref"]] = (far, tail)
                        # (a tail to a rail runs right from the node, its rail symbol standing at its end)
                        tw_ = (7.62 + 3 * GRID + D.tw(other(tail, far)) / 2) if tail and other(tail, far) != "GND" else 0.0
                        self.drop_w[r["ref"]] = max(pitch(r), pitch(tail) if tail else 0.0, tw_ + GRID,
                                                    math.ceil((D.label_len(far, True) + 2.0 * GRID + 2.0) / GRID) * GRID)
            for r, bot in a.get("bridge", []):
                # the bridge stands far enough out for the name of the lower pin's net on its wire
                lead = 0.0 if K.is_power(bot) else math.ceil((D.tw(bot) + 2.0) / GRID) * GRID
                el.append(["bridge", r, lead, pitch(r), bot])
            for r in a.get("stand", []):
                el.append(["stand1" if len(r["sym"].unit_pins(r["unit"])) == 1 else "stand", r, 0.0, pitch(r), None])
            for r in a.get("hang", []):
                tl = getattr(self, "drop_tail", {}).get(r["ref"])
                # (a drop stands clear of the IC by its own text width: its reference and value may go on that side)
                el.append(["hang", r, math.ceil((text_w(r) + 2.0) / GRID) * GRID if tl else 0.0,
                           getattr(self, "drop_w", {}).get(r["ref"], pitch(r)), tl])
            ser = a.get("series", [])
            if len(ser) > 1:
                self.loose += ser[1:]
                ser = ser[:1]
            for r in ser:
                far = other(r, n)
                fparts = [] if far is None or K.is_power(far) else [q for q in self.loose if len(q["sym"].unit_pins(q["unit"])) == 2 and far in q["nets"].values()
                          and (other(q, far) == "GND" or (other(q, far) and K.is_power(other(q, far))))]
                for q in fparts:
                    self.loose.remove(q)
                over = max(0.0, text_w(r) + 0.6 - 3.81)
                w = GRID + 7.62 + over + sum(GRID + pitch(q) for q in fparts)
                # room for the pin net's name on the wire before the part
                lead = 0.0 if K.is_power(n) or el else math.ceil((D.tw(n) + 1.5) / GRID) * GRID
                el.append(["series", r, lead, w, (far, fparts)])
            # the end of the wire
            if n is None:
                pass
            elif ser:
                far = other(ser[0], n)
                fw = {(ser[0]["ref"], pin_of(ser[0], far))} | {(q["ref"], pin_of(q, far)) for q in el[-1][4][1]}
                if far is not None and K.is_power(far):
                    el.append(["power", far, 0.0, GRID + max(2.0, D.tw(far) / 2), None])
                elif needs_port(far, fw):
                    el.append(["port", far, 0.0, GRID + D.label_len(far, True), None])
            elif K.is_power(n):
                if not el:      # a pin tied to a supply: the symbol at the stub, pointing away from the part
                    el.append(["tie", n, 0.0, 3.0 if n == "GND" else 3.5 + D.tw(n), None])
                else:
                    el.append(["power", n, 0.0, GRID + max(2.0, D.tw(n) / 2), None])
            elif needs_port(n, wired):
                el.append(["port", n, 0.0, GRID + D.label_len(n, True), None])
            plans.append(el)
        rows = [[y for y, _ in plist] for n, plist in groups]
        VERT = ("stand", "hang", "bridge", "stand1", "power", "series")

        def vspan(e, y0):
            k = e[0]
            if k == "bridge":
                yb = min((y for y, _ in self._pins_of(e[4], s)), default=y0 + 7.62)
                return (y0 + 0.5, yb - 0.5)
            if k == "stand":
                return (y0 - 12.5, y0 - 0.5)
            if k == "stand1":
                return (y0 - 8.0, y0 - 0.5)
            if k == "hang":
                return (y0 + 0.5, y0 + (19.0 if e[4] and e[4][1] else 10.6))
            if k == "power":
                return (y0 - 5.0, y0 - 0.5)
            if k == "series":
                fp = e[4][1]
                if not fp:
                    return (y0 - 0.9, y0 + 0.9)
                lo = -13.0 if any(other(q, e[4][0]) != "GND" for q in fp) else -2.8
                hi = 11.0 if any(other(q, e[4][0]) == "GND" for q in fp) else 2.8
                return (y0 + lo, y0 + hi)
            return (y0 - 1.8, y0 + 0.6)

        def layout():
            for gi, el in enumerate(plans):
                o = 0.0
                n0 = groups[gi][0]
                if el and n0 and not K.is_power(n0) and not any(e[0] == "port" for e in el) and el[0][0] in (
                        "stand", "hang", "stand1"):
                    o = math.ceil((D.tw(n0) + 1.5) / GRID) * GRID - GRID
                for e in el:
                    gap = 0.0 if e[0] in ("port", "tie") else GRID
                    if e[0] == "power":
                        gap = math.ceil((D.tw(e[1]) / 2 + 1.0) / GRID) * GRID
                    e[2] = max(e[2], o + gap)
                    o = e[2] + (e[3] - GRID if e[0] in ("bridge", "stand", "stand1", "hang") else e[3])

        def ext(gi):
            return max([e[2] + e[3] for e in plans[gi]] + [GRID])
        layout()
        for _ in range(60):
            changed = False
            # a bridge's bottom group reaches the bridge (its first part continues the column)
            for gi, el in enumerate(plans):
                for e in el:
                    if e[0] == "bridge":
                        bi = next((k for k, (n, _) in enumerate(groups) if n == e[4]), None)
                        if bi is not None and plans[bi]:
                            first = plans[bi][0]
                            # one grid step beside it: the two parts meet the row at two tees, not a four-way join
                            if first[0] in ("hang", "bridge") and first[2] < e[2] + GRID - 0.01:
                                first[2] = e[2] + GRID
                                changed = True
            for gi, el in enumerate(plans):
                y0 = rows[gi][0]
                for e in el:
                    if e[0] == "tie":
                        continue
                    v = vspan(e, y0)
                    if e[0] == "series" and not e[4][1]:
                        # an in-line part (its text above it, a capacitor's plates 2 mm up and down) next to the
                        # labels and supply symbols of the neighbouring rows: their labels move out past it, a supply
                        # tie at the pin keeps the part out past the tie
                        tl = e[2] + 3.81 - 0.6 - D.tw(e[1]["ref"]) - 1.0
                        tr = e[2] + e[3]
                        for hi, hel in enumerate(plans):
                            if hi == gi or not any(-3.2 < yy - y0 < 3.2 for yy in rows[hi]):
                                continue
                            for he in hel:
                                if he[0] in ("port", "power") and he[2] < tr and tl < he[2] + he[3]:
                                    he[2] = math.ceil((tr + 0.5) / GRID) * GRID
                                    changed = True
                                elif he[0] == "tie" and tl < he[2] + he[3]:
                                    e[2] = math.ceil((he[3] + GRID + max(0.0, D.tw(e[1]["ref"]) + 0.6 - 3.81)) / GRID) * GRID
                                    changed = True
                        # in-line parts on neighbouring rows: staggered so their text (above them) is clear
                        for hi, hel in enumerate(plans):
                            if hi >= gi or abs(rows[hi][0] - y0) > 5.2:
                                continue
                            for he in hel:
                                if he[0] == "series" and he[2] - 1.0 < e[2] + e[3] and e[2] < he[2] + he[3] - 1.0:
                                    e[2] = he[2] + he[3]
                                    changed = True
                        continue
                    x0, x1 = e[2] - 1.5, e[2] + e[3]
                    for hi, hel in enumerate(plans):
                        if hi == gi or (e[0] == "bridge" and groups[hi][0] == e[4]):
                            continue
                        hy = rows[hi]
                        band = (min(hy) - 1.9, max(hy) + 0.7)
                        hx1 = ext(hi)
                        if e[0] in VERT and v[0] < band[1] and band[0] < v[1] and x0 < hx1:
                            # the other pin's wire and label run through this part's height: go past them
                            if hx1 < 200:
                                e[2] = math.ceil((hx1 + GRID) / GRID) * GRID
                                changed = True
                            x0, x1 = e[2] - 1.5, e[2] + e[3]
                        for he in hel:
                            if he[0] in VERT and e[0] in VERT:
                                hv = vspan(he, hy[0])
                                same_col = e[0] == "bridge" and he[0] in ("hang", "bridge") and abs(he[2] - e[2]) < 0.01
                                if v[0] < hv[1] and hv[0] < v[1] and abs(he[2] - e[2]) < max(he[3], e[3]) - 0.01 \
                                        and not same_col and (he[2], hi) < (e[2], gi):
                                    if he[2] + he[3] < 200:
                                        e[2] = he[2] + he[3]
                                        changed = True
                                    x0, x1 = e[2] - 1.5, e[2] + e[3]
            if not changed:
                break
            layout()
        return plans

    def emit_side(self, s, groups, plans):
        cv, it = self.cv, self.inst
        fields = "right" if s > 0 else "left"
        reach = {}          # bridge bottom net -> how far out its wire must run
        for el in plans:
            for e in el:
                if e[0] == "bridge":
                    reach[e[4]] = max(reach.get(e[4], 0.0), e[2])
        for (n, plist), el in zip(groups, plans):
            ys = [y for y, _ in plist]
            px = it.pins[plist[0][1]][0]
            xs = px + s * GRID
            if n is None:
                for y, num in plist:
                    cv.nc(px, y)
                continue
            for y, num in plist:
                cv.wire(n, (px, y), (xs, y))
            if len(plist) > 1:
                cv.wire(n, (xs, ys[0]), (xs, ys[-1]))
            y0 = ys[0]
            xcur = xs
            cur = n
            if n in reach and not any(e[0] in ("hang", "bridge", "stand", "series") and e[2] >= reach[n] - 0.01 for e in el):
                xr = xs + s * reach[n]
                cv.wire(n, (xs, y0), (xr, y0))
                if not el:
                    xcur = xs
            for e in el:
                k, r, o, w, extra = e
                x = xs + s * o
                if k == "tie":
                    cv.power(cur, xs, y0, (s, 0))
                    continue
                if abs(x - xcur) > 0.01:
                    cv.wire(cur, (xcur, y0), (x, y0))
                if k == "bridge":
                    inst, fp = place2(cv, r, pin_of(r, cur), x, y0, (0, 1), fields)
                    yb = min((y for y, _ in self._pins_of(extra, s)), default=None)
                    if yb is not None and abs(fp[1] - yb) > 0.01:
                        cv.wire(extra, fp, (fp[0], yb))
                    xcur = x
                elif k == "hang" and extra:
                    # a series part from a pin that goes on elsewhere: hanging, its tail to ground under it, the far
                    # node's label on a stub to the right when the node has pins drawn elsewhere
                    far, tail = extra
                    inst, fp = place2(cv, r, pin_of(r, cur), x, y0, (0, 1), fields)
                    wired = {(r["ref"], pin_of(r, far))}
                    if tail is not None and other(tail, far) == "GND":
                        _, ft = place2(cv, tail, pin_of(tail, far), fp[0], fp[1], (0, 1), fields)
                        end(cv, "GND", ft[0], ft[1], (0, 1))
                        wired.add((tail["ref"], pin_of(tail, far)))
                    elif tail is not None:
                        _, ft = place2(cv, tail, pin_of(tail, far), fp[0], fp[1] + GRID, (s, 0), "hzbelow")
                        cv.wire(far, fp, (fp[0], fp[1] + GRID))
                        rail_ = other(tail, far)
                        cv.wire(rail_, ft, (ft[0] + s * 2 * GRID, ft[1]))
                        cv.power(rail_, ft[0] + s * 2 * GRID, ft[1], (0, -1))
                        wired.add((tail["ref"], pin_of(tail, far)))
                    if K.is_power(far):
                        end(cv, far, fp[0], fp[1], (0, 1))
                    elif tail is not None or not (NET_PINS.get(far) and NET_PINS[far] <= wired):
                        # (the node between a drop and its tail always keeps its name: no wire there to carry one)
                        # a short stub away from the IC, so the label never runs back over its pins
                        cv.wire(far, fp, (fp[0] + s * 2 * GRID, fp[1]))
                        cv.port(far, fp[0] + s * 2 * GRID, fp[1], (s, 0), self.port_route)
                    xcur = x
                elif k in ("stand", "hang"):
                    far = other(r, cur)
                    d = (0, -1) if k == "stand" else (0, 1)
                    inst, fp = place2(cv, r, pin_of(r, cur), x, y0, d, fields)
                    end(cv, far, fp[0], fp[1], d, self.local, self.port_route)
                    xcur = x
                elif k == "stand1":
                    p = list(r["sym"].unit_pins(r["unit"]))[0]
                    for rot in (0, 180, 90, 270):
                        t = D.Inst(r, 0, 0, rot)
                        if t.pins[p][2] == (0, 1):
                            cv.sym(r, x - t.pins[p][0], y0 - t.pins[p][1], rot, fields=fields)
                            break
                    xcur = x
                elif k == "series":
                    far, fparts = extra
                    # rail-fed series parts (housekeeping ADC inputs): text under the part, clear of the filter capacitor
                    # hanging from the row above
                    inst, fp = place2(cv, r, pin_of(r, cur), x, y0, (s, 0), "below" if self.rail_series else "hz")
                    xe = fp[0]
                    last = xe
                    for q in fparts:
                        qf = other(q, far)
                        xe2 = xe + s * GRID
                        cv.wire(far, (last, y0), (xe2, y0))
                        inst, fp2 = place2(cv, q, pin_of(q, far), xe2, y0, (0, 1) if qf == "GND" else (0, -1), fields)
                        end(cv, qf, fp2[0], fp2[1], (0, 1) if qf == "GND" else (0, -1), self.local)
                        xe = xe2 + s * (pitch(q) - GRID)
                        last = xe2
                    xcur = last
                    cur = far
                elif k == "power":
                    if abs(x - xcur) < 0.01:
                        cv.wire(cur, (xcur, y0), (xcur + s * GRID, y0))
                        x = xcur + s * GRID
                    cv.power(cur, x, y0, (0, -1) if cur != "GND" else (0, 1))
                    xcur = x
                elif k == "port":
                    if abs(x - xcur) < 0.01:
                        cv.wire(cur, (xcur, y0), (xcur + s * GRID, y0))
                        x = xcur + s * GRID
                    cv.port(cur, x, y0, (s, 0), self.port_route and cur not in self.keep_labels)
                    xcur = x

    def _pins_of(self, net, s):
        return [(y, num) for num, (x, y, dv) in self.inst.pins.items() if self.ic["nets"][num] == net and dv[0] == s]


# ------------------------------------------------------------------ arrays
def bank(cv, rail, caps, x, y, cols=10, note=None, gnd="GND"):
    """Decoupling capacitors of one rail in rows of cols: the rail wire across their tops (a rail symbol at its left
    end), a ground wire across their bottoms (one GND symbol). Returns (width, height)."""
    if not caps:
        return 0, 0
    pw = max(pitch(c, 1.5) for c in caps)     # (a clear gap between a value and the next capacitor)
    pw = max(pw, 4 * GRID)
    cols = max(1, min(cols, int(130.0 // pw)))      # a row at most 130 mm wide (the M.2 bulk ran off the page)
    yy = y
    if note:
        if len(note.split()) > 12:      # a short label on the drawing (the part's description keeps the rest)
            note = re.sub(r"\s*\([^)]*\)", "", note)
        cv.text(note, x, yy + 1.27)
        yy += 2.54
    rows = [caps[i:i + cols] for i in range(0, len(caps), cols)]
    width = 0
    for k, row in enumerate(rows):
        yt = sn(yy + 6.35)
        x0 = sn(x + GRID)
        xs = []
        for i, c in enumerate(row):
            xc = sn(x0 + i * pw)
            near = pin_of(c, rail)
            inst, fp = place2(cv, c, near, xc, yt, (0, 1), "right")
            xs.append((xc, fp[1]))
        yb = xs[0][1]
        if len(xs) > 1:
            cv.wire(rail, (xs[0][0], yt), (xs[-1][0], yt))
            cv.wire(gnd, (xs[0][0], yb), (xs[-1][0], yb))
        if K.is_power(rail):
            cv.power(rail, xs[0][0], yt, (0, -1))
        else:                   # a plain net (CHASSIS): its label off the left end of the top wire
            cv.wire(rail, (xs[0][0], yt), (xs[0][0] - GRID, yt))
            cv.port(rail, xs[0][0] - GRID, yt, (-1, 0))
        cv.power(gnd, xs[0][0], yb, (0, 1))
        width = max(width, len(row) * pw + GRID)
        yy = yb + 4 * GRID
    return width, yy - y


def loose(cv, parts, x, y, maxw=150, local=(), fields="right", route=True):
    """Two-pin parts upright in a row (wrapping at maxw): each end a power symbol, or a port of its net. Returns the
    (width, height)."""
    xx, yy, rowh, width = x, y, 0, 0
    for r in parts:
        pins = list(r["sym"].unit_pins(r["unit"]))
        if len(pins) == 1:
            p = pins[0]
            net = r["nets"][p]
            up = bool(net) and K.is_power(net) and net != "GND"      # a rail pad: pin up to the rail symbol
            for rot in (0, 180, 90, 270):
                t = D.Inst(r, 0, 0, rot)
                if t.pins[p][2] == ((0, -1) if up else (0, 1)):
                    break
            lab = D.label_len(net, True) if net and not K.is_power(net) else D.tw(net or "") / 2
            pw = max(pitch(r), math.ceil((lab + 4) / GRID) * GRID)
            if xx + pw > x + maxw and xx > x:
                xx, yy, rowh = x, yy + rowh + 2 * GRID, 0
            if up:
                inst = cv.sym(r, xx + GRID, yy + 9.0 - t.pins[p][1], rot, fields=fields)
                px, py, _ = inst.pins[p]
                cv.power(net, px, py, (0, -1))
            else:
                inst = cv.sym(r, xx + GRID, yy + 6.35 - t.pins[p][1] - 2.54, rot, fields=fields)
                px, py, _ = inst.pins[p]
                if net and not K.is_power(net):
                    cv.wire(net, (px, py), (px, py + GRID))
                    py += GRID
                end(cv, net, px, py, (0, 1), local, route)
            xx += pw + GRID
            rowh = max(rowh, 14)
            width = max(width, xx - x)
            continue
        a, b = pins
        na, nb = r["nets"][a], r["nets"][b]
        # supply on top, ground (or the signal) below
        top = a
        if nb and K.is_power(nb) and nb != "GND" and not (na and K.is_power(na) and na != "GND"):
            top = b
        if na == "GND":
            top = b
        bot = b if top == a else a
        tn, bn = r["nets"][top], r["nets"][bot]
        lab = max(D.label_len(tn, True) if tn and not K.is_power(tn) else 0, D.label_len(bn, True) if bn and not K.is_power(bn) else 0)
        pw = max(pitch(r), math.ceil((lab + 3) / GRID) * GRID)
        if xx + pw > x + maxw and xx > x:
            xx, yy, rowh = x, yy + rowh + 2 * GRID, 0
        xc = sn(xx + GRID)
        yt = sn(yy + 6.35)
        inst, fp = place2(cv, r, top, xc, yt, (0, 1), fields)
        for net, (px, py), dd in ((tn, (xc, yt), (0, -1)), (bn, fp, (0, 1))):
            if net is None:
                cv.nc(px, py)
            elif K.is_power(net) and net != "GND" and dd == (0, 1):
                # a rail under a rail-to-rail part (a ferrite): down, aside, the rail symbol pointing up as usual
                cv.wire(net, (px, py), (px, py + 2 * GRID), (px - 5 * GRID, py + 2 * GRID))
                cv.power(net, px - 5 * GRID, py + 2 * GRID, (0, -1))
            elif K.is_power(net):
                cv.power(net, px, py, dd if net != "GND" else (0, 1)) if not (net == "GND" and dd == (0, -1)) else \
                    cv.power(net, px, py, (0, -1))
            else:
                cv.wire(net, (px, py), (px, py + dd[1] * GRID))
                cv.port(net, px, py + dd[1] * GRID, dd, route)
        xx += pw + GRID
        rowh = max(rowh, 6.35 + 7.62 + 7.0)
        width = max(width, xx - x)
    return width, yy + rowh - y


# ------------------------------------------------------------------ passive networks drawn as a line
ROW_GAP = 4 * GRID          # between the rows of a ladder (parallel parts, or parts joining at one node)
IN_LINE = 6                 # shunt parts on one node drawn along its line; more make a bank under the drawing


def chain(recs, route=True):
    """Two-pin parts with no IC (an input filter, a series shunt, a termination, a divider) drawn as a person draws
    them (owner review 2026-12-10: no islands of rail symbols): the signal or rail runs left to right as one wire, a
    series part sits in it, parallel series parts form a ladder, parts from a node to ground hang under the wire (GND
    below), parts to a rail stand on it (rail symbol on top); the line starts and ends in its rail symbol or label.
    Parts joining one node from separate signals (a diode-OR) are rows of a ladder into that node."""
    cv = D.Canvas()
    two = [r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 2]
    rest = [r for r in recs if r not in two]
    local = {(r["ref"], p) for r in recs for p in r["nets"]}
    rail = lambda n: n is not None and K.is_power(n)

    def is_series(r):
        a, b = (r["nets"][p] for p in two_pins(r))
        if a is None or b is None or "GND" in (a, b):
            return False
        return not (rail(a) != rail(b))         # signal-signal or rail-rail; signal-rail is a pull (shunt)
    series = [r for r in two if is_series(r)]
    on_line = {r["nets"][p] for r in series for p in two_pins(r)}
    shunt = {}                  # node net -> [parts to GND or to a rail]
    for r in two:
        if r in series:
            continue
        a, b = (r["nets"][p] for p in two_pins(r))
        node = b if (a == "GND" or (rail(a) and not rail(b)) or a is None) else a
        if rail(a) and a != "GND" and not rail(b) and a in on_line:
            node = a            # (a part from a rail on the line to a signal hangs from the line: a sense tap)
        elif rail(b) and b != "GND" and not rail(a) and b in on_line:
            node = b
        if node is None:
            rest.append(r)
            continue
        shunt.setdefault(node, []).append(r)
    for r in rest:              # one-pin parts (pads, mounting holes) on a node of the drawing hang from it
        ns = [v for v in r["nets"].values() if v]
        if len(r["sym"].unit_pins(r["unit"])) == 1 and ns and not rail(ns[0]):
            shunt.setdefault(ns[0], []).append(r)
    rest = [r for r in rest if not any(r in v for v in shunt.values())]
    if not series and len(shunt) >= 3 and all(len(v) == 1 for v in shunt.values()):
        return pull_array(recs)     # independent pulls, one per signal: a table of them reads best
    adj = {}
    for r in series:
        a, b = (r["nets"][p] for p in two_pins(r))
        adj.setdefault(a, {}).setdefault(b, []).append(r)
        adj.setdefault(b, {}).setdefault(a, []).append(r)
    done = set()                # refs drawn
    rows = []                   # canvases, one per line, stacked at the end

    def start_of(nodes):
        """The line starts at the first series part's pin 1 net, if that is an end of the network; else at an end;
        rail-to-rail parts first (the supply path is the line, the signals branch off it)."""
        own = [r for r in series if r["nets"][two_pins(r)[0]] in nodes]
        rr = [r for r in own if rail(r["nets"][two_pins(r)[0]]) and rail(r["nets"][two_pins(r)[1]])]
        for r in rr + own:
            n0 = r["nets"][two_pins(r)[0]]
            sub = {m for m in adj.get(n0, {}) if not rr or rail(m)}
            if len(sub) <= 1:
                return n0
        ends = [n for n in nodes if len(adj.get(n, {})) <= 1]
        return ends[0] if ends else sorted(nodes)[0]

    def hang(row, r, node, x, y):
        """A shunt part at (x, y) on node's line: to ground or a signal it hangs, to a rail it stands."""
        if len(r["sym"].unit_pins(r["unit"])) == 1:
            p = list(r["sym"].unit_pins(r["unit"]))[0]
            for rot in (0, 180, 90, 270):
                t = D.Inst(r, 0, 0, rot)
                if t.pins[p][2] == (0, -1):
                    row.sym(r, x - t.pins[p][0], y + GRID - t.pins[p][1], rot, fields="right")
                    row.wire(node, (x, y), (x, y + GRID))
                    break
            return max(pitch(r), 4 * GRID)
        far = other(r, node)
        up = rail(far) and far != "GND"
        d = (0, -1) if up else (0, 1)
        _, fp = place2(row, r, pin_of(r, node), x, y, d, "right")
        if far is not None and not rail(far) and not up and any(
                (q["ref"], q["unit"]) not in done for q in shunt.get(far, []) if q is not r):
            # a second-level shunt (a damping resistor to a node whose capacitors go to GND)
            # continues below the part as its own line, instead of an end the router may fail to reach
            y2 = sn(fp[1] + 3 * GRID)
            row.wire(far, fp, (fp[0], y2))
            done.add((r["ref"], r["unit"]))
            reach = node_run(row, far, fp[0], y2)
            return max(pitch(r), 4 * GRID, reach - x + 2 * GRID)
        end(row, far, fp[0], fp[1], d, local, route)
        lab = 0.0 if far is None or rail(far) else D.label_len(far, True) + 1.0
        return max(pitch(r), 4 * GRID, math.ceil((lab + 2.0) / GRID) * GRID)

    def node_run(row, node, x, y):
        """The shunt parts of node along its line from x; returns the x where the line has reached."""
        parts = [r for r in shunt.get(node, []) if r["ref"] not in done or False]
        parts = [r for r in parts if (r["ref"], r["unit"]) not in done]
        caps = [r for r in parts if re.match(r"Device:C", r["sym"].lib_id) and other(r, node) == "GND"]
        banked = caps[1:] if len(parts) > IN_LINE and len(caps) > 2 else []
        xx, last = x + 3 * GRID, x + 3 * GRID
        for r in parts:
            if r in banked:
                continue
            done.add((r["ref"], r["unit"]))
            last = xx
            xx += hang(row, r, node, xx, y)
        if banked:
            for r in banked:
                done.add((r["ref"], r["unit"]))
            bank_rows.append((node, banked))
        last = sn(last + 2 * GRID)
        row.wire(node, (x, y), (last, y))
        return last

    bank_rows = []
    nodes_all = list(dict.fromkeys([n for r in series for n in (r["nets"][p] for p in two_pins(r))] + list(shunt)))
    seen_nodes = set()
    while True:
        todo = [n for n in nodes_all if n not in seen_nodes]
        if not todo:
            break
        # the connected piece of the network holding the first node left
        comp, stack = set(), [todo[0]]
        while stack:
            n = stack.pop()
            if n in comp:
                continue
            comp.add(n)
            stack += [m for m in adj.get(n, {}) if m not in comp]
        seen_nodes |= comp
        if not any((q["ref"], q["unit"]) not in done for n in comp for q in shunt.get(n, [])) and not any(
                (q["ref"], q["unit"]) not in done for n in comp for ps in adj.get(n, {}).values() for q in ps):
            continue        # every part of this piece was drawn already (a second-level shunt node)
        row = D.Canvas()
        u = start_of(comp)
        x, y = 0.0, 0.0
        end(row, u, x, y, (-1, 0), local, route)
        visited = {u}
        while True:
            x = node_run(row, u, x, y)
            nxt = [(v, ps) for v, ps in adj.get(u, {}).items() if v not in visited and not all((q["ref"], q["unit"]) in done for q in ps)]
            if not nxt:
                break
            # continue along the one way on; at a hub (several ways on) the line goes to the hub first: the parts
            # from plain ends into the hub become ladder rows
            v, ps = nxt[0]
            if len(nxt) > 1:
                hubs = [(v2, ps2) for v2, ps2 in nxt if len([m for m in adj.get(v2, {}) if m != u]) > 0]
                v, ps = hubs[0] if hubs else nxt[0]
            rows_in = []        # (part, its left net) ladder rows into v besides the line's own parts ps
            for v2, ps2 in adj.get(v, {}).items():
                if v2 in visited or v2 == u:
                    continue
                if len(adj.get(v2, {})) == 1 and not shunt.get(v2):
                    rows_in += [(q, v2) for q in ps2]
            ladder = len(ps) > 1 or rows_in
            if ladder:          # room left of the ladder for the row labels
                lw = max([D.label_len(n2, True) + 2 * GRID for _, n2 in rows_in] + [0.0])
                if lw:
                    x2 = sn(x + lw + GRID)
                    row.wire(u, (x, y), (x2, y))
                    x = x2
            if not ladder:
                q0 = ps[0]
                ov_l = D.tw(q0["ref"]) + 0.6 - 3.81
                if ov_l > 0:
                    x2 = sn(x + math.ceil(ov_l / GRID) * GRID)
                    row.wire(u, (x, y), (x2, y))
                    x = x2
            xl = x
            rights = []
            for k, q in enumerate(ps):
                yk = y + k * ROW_GAP
                if k:
                    row.wire(u, (xl, y + (k - 1) * ROW_GAP), (xl, yk))
                _, fp = place2(row, q, pin_of(q, u), xl + (GRID if ladder else 0.0), yk, (1, 0), "hz")
                if ladder:
                    row.wire(u, (xl, yk), (xl + GRID, yk))
                rights.append((fp, yk))
                done.add((q["ref"], q["unit"]))
            for k, (q, v2) in enumerate(rows_in):
                yk = y + (len(ps) + k) * ROW_GAP
                xs = xl + GRID
                _, fp = place2(row, q, pin_of(q, v), xs + 7.62, yk, (-1, 0), "hz")
                # (placed from v's end: its left pin is fp)
                row.wire(v2, fp, (fp[0] - GRID, yk))
                end(row, v2, fp[0] - GRID, yk, (-1, 0), local, route)
                rights.append(((xs + 7.62, yk), yk))
                done.add((q["ref"], q["unit"]))
                visited.add(v2)
            xr = max(p[0] for p, _ in rights)
            if ladder:
                xr = sn(xr + GRID)
                for p, yk in rights:
                    if abs(p[0] - xr) > 0.01:
                        row.wire(v, p, (xr, yk))
                row.wire(v, (xr, y), (xr, rights[-1][1]))
            x = xr
            if not ladder:
                ov_r = D.tw(str(ps[0]["value"])) + 0.6 - 3.81
                if ov_r > 0:
                    x2 = sn(x + math.ceil(ov_r / GRID) * GRID)
                    row.wire(v, (x, y), (x2, y))
                    x = x2
            visited.add(v)
            u = v
        if (not (NET_PINS.get(u) and NET_PINS[u] <= local) or rail(u)) and len(visited) > 1:
            row.wire(u, (x, y), (x + 4 * GRID, y))
            end(row, u, x + 4 * GRID, y, (1, 0), local, route)
        rows.append(row)
    for node, caps in bank_rows:
        b = D.Canvas()
        bank(b, node, caps, 0, 0, cols=6)
        rows.append(b)
    yy = 0.0
    for row in rows:
        bb = row.bbox()
        cv.merge(row, -bb[0], yy - bb[1])
        yy += bb[3] - bb[1] + 2 * GRID
    if rest:
        bb = cv.bbox() if cv.insts else (0, 0, 0, -6.0)
        loose(cv, rest, 0, bb[3] + 2 * GRID)
    return cv


# ------------------------------------------------------------------ latch-up trip
def trip(recs):
    """INA381 latch-up trip as TI SBOS848B draws the high-side sense: the shunt in the supply path across the top, a
    10 Ω filter resistor down from each end to IN+ and IN-, the (DNP) filter capacitor between them; the threshold
    divider on CMPREF, the ALERT pull-up, VOUT joined to CMPIN. Each filter resistor
    starts at a Kelvin net tie on the shunt's pad (drawn between the shunt end and the filter resistor)."""
    ic = next(r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 3)
    n = ic["nets"]
    inst0 = D.Inst(ic, 0, 0)
    inp = next(v for k, v in n.items() if inst0.sym.unit_pins(1)[k][0] == "IN+")
    inn = next(v for k, v in n.items() if inst0.sym.unit_pins(1)[k][0] == "IN-")
    two = [r for r in recs if r is not ic]
    nts = [r for r in two if r["sym"].lib_id == "Device:NetTie_2"]
    ntmap = {}                      # shunt power net -> its Kelvin sense net
    for r in nts:
        a, b = list(r["nets"].values())
        if K.is_power(a):
            ntmap[a] = b
        else:
            ntmap[b] = a
    shunt = next(r for r in two if r not in nts and all(x and K.is_power(x) and x != "GND" for x in r["nets"].values()))
    hi = next(v for v in shunt["nets"].values()
              if any(ntmap.get(v, v) in r["nets"].values() and inp in r["nets"].values() for r in two))
    lo = other(shunt, hi)
    hs, ls = ntmap.get(hi, hi), ntmap.get(lo, lo)
    rfp = next(r for r in two if set(r["nets"].values()) == {hs, inp})
    rfn = next(r for r in two if set(r["nets"].values()) == {ls, inn})
    cf = next(r for r in two if set(r["nets"].values()) == {inp, inn})
    ntp = next((r for r in nts if hi in r["nets"].values()), None)
    ntn = next((r for r in nts if lo in r["nets"].values()), None)
    rest = [r for r in two if r not in (shunt, rfp, rfn, cf, ntp, ntn)]
    blk = IcBlock(ic, rest, skip={inp, inn})
    cv = blk.cv
    it = blk.inst
    xp, y1, _ = it.p("IN-")
    _, y2, _ = it.p("IN+")
    xs = xp - GRID
    xc = sn(xs - pitch(cf))
    xa = sn(xc - GRID)
    xb = sn(xa - max(pitch(rfn), 10.16))
    cv.wire(inn, (xp, y1), (xa, y1))
    cv.wire(inp, (xp, y2), (xb, y2))
    place2(cv, cf, pin_of(cf, inn), xc, y1, (0, 1), "right")
    if abs((y1 + 7.62) - y2) > 0.01:
        cv.wire(inp, (xc, y1 + 7.62), (xc, y2))
    yt = sn(y1 - 7.62)
    place2(cv, rfn, pin_of(rfn, inn), xa, y1, (0, -1), "left")
    i2, fpb = place2(cv, rfp, pin_of(rfp, inp), xb, y2, (0, -1), "left")
    if abs(fpb[1] - yt) > 0.01:
        cv.wire(hs, fpb, (xb, yt))
    if ntp is not None and ntn is not None:
        # the Kelvin net ties stand on the filter resistors; the shunt row moves up by their length
        _, fnt = place2(cv, ntn, pin_of(ntn, ls), xa, yt, (0, -1), "right")
        _, fpt = place2(cv, ntp, pin_of(ntp, hs), xb, yt, (0, -1), "left")
        yt = min(fnt[1], fpt[1])
        if abs(fnt[1] - yt) > 0.01:
            cv.wire(lo, fnt, (xa, yt))
        if abs(fpt[1] - yt) > 0.01:
            cv.wire(hi, fpt, (xb, yt))
    ys = sn(yt - 2 * GRID)
    # the shunt row and its rail symbols stay above the IC's reference and its supply symbol
    top = min([f[2] for f in (it.fields or [])] + [it.body[1]] + [p[1] for p in it.pins.values()])
    ys = sn(min(ys, top - 8.0))
    cv.wire(hi, (xb, yt), (xb, ys))
    cv.wire(lo, (xa, yt), (xa, ys))
    i3, fps = place2(cv, shunt, pin_of(shunt, hi), xb, ys, (1, 0), "hz")
    if abs(fps[0] - xa) > 0.01:
        cv.wire(lo, fps, (xa, ys))
    cx = xb + 3.81
    xh = sn(min(xb - 2 * GRID, cx - 0.6 - D.tw(shunt["ref"]) - D.tw(hi) / 2 - 1.5))
    xl = sn(max(xa + 3 * GRID, cx + 0.6 + D.tw(str(shunt["value"])) + D.tw(lo) / 2 + 1.5))
    cv.wire(hi, (xb, ys), (xh, ys))
    cv.power(hi, xh, ys, (0, -1))
    cv.wire(lo, (xa, ys), (xl, ys))
    cv.power(lo, xl, ys, (0, -1))
    if blk.loose:       # parts on a pin net that also leaves the page (the ALERT hardware-cut Schottky): under the
        # threshold divider, inside the block, so the trip block keeps its size
        xA, _, _ = it.p("~{ALERT}")
        _, yB, _ = it.p("CMPREF")
        loose(cv, blk.loose, sn(xA + 2 * GRID), sn(yB + 8 * GRID), maxw=60.0)
    return cv


# ------------------------------------------------------------------ line interfaces (CAN, RS-422/485)
def esd_libs():
    """lib_ids of the line TVS parts drawn between a pair's lines (the generated ones in the unit's library)."""
    return ("Diode:SM712_SOT23", f"{K.LIB}:ESD2CAN24DBZRQ1")


def line_iface(recs, **kw):
    """A line transceiver drawn as the data sheets show the bus side: each differential pair leaves the IC as two
    parallel lines; the termination bridges the lines (split termination: two resistors with the centre tap
    capacitor to GND), the TVS sits between the lines, and the lines go on to the connector."""
    esds = [r for r in recs if r["sym"].lib_id in esd_libs()]
    ics = [r for r in recs if len(r["sym"].unit_pins(r["unit"])) > 3]
    ic = max(ics, key=lambda r: len(r["sym"].unit_pins(r["unit"])))
    inst0 = D.Inst(ic, 0, 0)
    ypin = {}
    for num, (x, y, dv) in inst0.pins.items():
        n = ic["nets"][num]
        if n:
            ypin.setdefault(n, (x, y, dv))
    pairs = []
    for e in esds:
        ns = [v for k, v in e["nets"].items() if v and v != "GND"]
        a, b = sorted(ns, key=lambda n: ypin.get(n, (0, 1e9))[1])
        pairs.append((a, b, e))
    bus = {n for a, b, e in pairs for n in (a, b)}
    mids = set()
    terms = {}
    others = []
    for r in recs:
        if r is ic or r in esds:
            continue
        ns = {v for v in r["nets"].values() if v}
        if len(r["sym"].unit_pins(r["unit"])) == 2 and ns & bus:
            terms.setdefault(next(i for i, p in enumerate(pairs) if ns & {p[0], p[1]}), []).append(r)
            mids |= ns - bus - {"GND"}
        else:
            others.append(r)
    for r in list(others):
        ns = {v for v in r["nets"].values() if v}
        if len(r["sym"].unit_pins(r["unit"])) == 2 and ns & mids:
            p = next(i for i, lst in terms.items() if any(ns & set(q["nets"].values()) for q in lst))
            terms[p].append(r)
            others.remove(r)
    blk = IcBlock(ic, others, skip=bus, **kw)
    cv, it = blk.cv, blk.inst
    for pi, (nP, nN, e) in enumerate(pairs):
        xP, yP, dP = it.p(next(k for k, v in ic["nets"].items() if v == nP))
        xN, yN, dN = it.p(next(k for k, v in ic["nets"].items() if v == nN))
        s = dP[0]
        x = xP + s * GRID
        cv.wire(nP, (xP, yP), (x, yP))
        cv.wire(nN, (xN, yN), (x, yN))
        xt = x + s * 2 * GRID
        tl = terms.get(pi, [])
        direct = [r for r in tl if set(r["nets"].values()) == {nP, nN}]
        top = [r for r in tl if nP in r["nets"].values() and nN not in r["nets"].values()]
        xe = xt
        if direct:
            r = direct[0]
            inst, fp = place2(cv, r, pin_of(r, nP), xt, yP, (0, 1), "left" if s > 0 else "right")
            cv.wire(nN, fp, (xt, yN))
            xe = xt + s * pitch(r)
        elif top:
            r1 = top[0]
            mid = other(r1, nP)
            r2 = next(r for r in tl if set(r["nets"].values()) == {mid, nN})
            cm = next((r for r in tl if set(r["nets"].values()) == {mid, "GND"}), None)
            inst, fp = place2(cv, r1, pin_of(r1, nP), xt, yP, (0, 1), "left" if s > 0 else "right")
            ym = fp[1]
            inst, fp2 = place2(cv, r2, pin_of(r2, mid), xt, ym, (0, 1), "left" if s > 0 else "right")
            if abs(fp2[1] - yN) > 0.01:
                cv.wire(nN, fp2, (xt, yN))
            if cm:
                inst, fc = place2(cv, cm, pin_of(cm, mid), xt + s * GRID, ym, (s, 0), "hz")
                cv.wire(mid, (xt, ym), (xt + s * GRID, ym))
                cv.power("GND", fc[0], fc[1], (0, 1))
                xe = fc[0] + s * 4 * GRID
            else:
                xe = xt + s * 2 * GRID
        xe = sn(xe + s * 2 * GRID)
        # the TVS between the lines, P on top
        done = False
        for rot in (0, 90, 180, 270):
            t = D.Inst(e, 0, 0, rot)
            pp = next(k for k, v in e["nets"].items() if v == nP)
            pn = next(k for k, v in e["nets"].items() if v == nN)
            a, b = t.pins[pp], t.pins[pn]
            if abs(a[0] - b[0]) < 0.01 and a[1] < b[1] and b[1] - a[1] <= yN - yP + 0.01:
                gp = next(k for k, v in e["nets"].items() if v == "GND")
                if t.pins[gp][2] == (0, -1):
                    continue
                if t.pins[gp][2] == (-s, 0):
                    xe += s * 2 * GRID
                ex, ey = xe - a[0], yP - a[1]
                inst = cv.sym(e, ex, ey, rot, fields="none")
                g = inst.pins[gp]
                cv.power("GND", g[0], g[1], (0, 1))
                bx0, by0, bx1, by1 = inst.body
                inst.fields = [(e["ref"], max(bx1, g[0]) + 1.0, (by0 + by1) / 2 - 2.7, "left"),
                               (str(e["value"]), max(bx1, g[0]) + 1.0, (by0 + by1) / 2 - 0.5, "left")]
                if abs(b[1] + ey - yN) > 0.01:
                    cv.wire(nN, (xe, b[1] + ey), (xe, yN))
                done = True
                break
        if not done:
            raise SystemExit(f"cannot place {e['ref']} between {nP} and {nN}")
        xo = sn(xe + s * (max(D.tw(e["ref"]), D.tw(str(e["value"]))) + 6.0))
        cv.wire(nP, (x, yP), (xo, yP))
        cv.wire(nN, (x, yN), (xo, yN))
        cv.port(nP, xo, yP, (s, 0))
        cv.port(nN, xo, yN, (s, 0))
    return cv


# ------------------------------------------------------------------ common-mode filter footprints (A8.4)
def cmc(recs, cols=3):
    """Each two-line common-mode filter drawn in line (IC side left, connector side right), the fitted 0 Ω alternative
    across each winding (above the top line, below the bottom line), and the line TVS, if the group has one, across the
    connector-side pair. The filters are set out in a grid of `cols` columns."""
    chokes = [r for r in recs if len(r["sym"].unit_pins(r["unit"])) == 4]
    byp = [r for r in recs if r["sym"].lib_id == "Device:R"]
    esds = [r for r in recs if r["sym"].lib_id in esd_libs()]
    left = [r for r in recs if r not in chokes and r not in byp and r not in esds]

    def one(ch):
        cv = D.Canvas()
        it = cv.sym(ch, 0, 0, 0, fields="none")
        bx0, by0, bx1, by1 = it.body
        rows = []
        for k, (pa, pb) in enumerate((("1", "4"), ("2", "3"))):
            na, nb = ch["nets"][pa], ch["nets"][pb]
            xa, ya, _ = it.pins[pa]
            xb, yb, _ = it.pins[pb]
            r = next(q for q in byp if set(q["nets"].values()) == {na, nb})
            xl, xr = sn(xa - 2 * GRID), sn(xb + 2 * GRID)
            yr = sn(by0 - 2 * GRID) if k == 0 else sn(by1 + 2 * GRID)
            cv.wire(na, (xa, ya), (xl, ya), (xl, yr))
            inst, fp = place2(cv, r, pin_of(r, na), xl, yr, (1, 0), "hz" if k == 0 else "below")
            if fp[0] > xr:
                raise SystemExit(f"cmc {ch['ref']}: bypass {r['ref']} longer than the filter")
            cv.wire(nb, fp, (xr, yr), (xr, yb), (xb, yb))
            xp = sn(xl - 3 * GRID)
            cv.wire(na, (xl, ya), (xp, ya))
            cv.port(na, xp, ya, (-1, 0))
            rows.append((nb, xr, yb, yr))
        cx = (bx0 + bx1) / 2
        it.fields = [(ch["ref"], cx - 0.6, rows[0][3] - 4.2, "right"),
                     (str(ch["value"]) + " DNP", cx + 0.6, rows[0][3] - 4.2, "left")]
        (nP, xr, yP, _), (nN, _, yN, _) = rows
        xo = sn(xr + 3 * GRID)
        e = next((q for q in esds if {nP, nN} <= set(q["nets"].values())), None)
        if e is not None:
            xe = sn(xr + 3 * GRID)
            pp = next(k for k, v in e["nets"].items() if v == nP)
            pn_ = next(k for k, v in e["nets"].items() if v == nN)
            gp = next(k for k, v in e["nets"].items() if v == "GND")
            for rot in (0, 90, 180, 270):
                t = D.Inst(e, 0, 0, rot)
                a, b = t.pins[pp], t.pins[pn_]
                if abs(a[0] - b[0]) < 0.01 and a[1] < b[1] and t.pins[gp][2] != (0, -1):
                    break
            else:
                raise SystemExit(f"cmc: cannot place {e['ref']}")
            if t.pins[gp][2] == (-1, 0):
                xe = sn(xe + 2 * GRID)
            ex, ey = xe - a[0], yP - a[1]
            inst = cv.sym(e, ex, ey, rot, fields="none")
            g = inst.pins[gp]
            cv.power("GND", g[0], g[1], (0, 1))
            ib = inst.body
            inst.fields = [(e["ref"], max(ib[2], g[0]) + 1.0, (ib[1] + ib[3]) / 2 - 2.7, "left"),
                           (str(e["value"]), max(ib[2], g[0]) + 1.0, (ib[1] + ib[3]) / 2 - 0.5, "left")]
            yb_ = b[1] + ey
            if abs(yb_ - yN) > 0.01:
                cv.wire(nN, (xe, yN), (xe, yb_))
            xo = sn(xe + max(D.tw(e["ref"]), D.tw(str(e["value"]))) + 6.0)
        cv.wire(nP, (xr, yP), (xo, yP))
        cv.wire(nN, (xr, yN), (xo, yN))
        cv.port(nP, xo, yP, (1, 0))
        cv.port(nN, xo, yN, (1, 0))
        return cv

    cv = D.Canvas()
    cells = [one(ch) for ch in chokes]
    # every cell the same size; the ports' labels need room on both sides
    lab = max([D.label_len(n, True) for ch in chokes for n in ch["nets"].values() if n] + [0])
    cw = sn(max(c.bbox()[2] - c.bbox()[0] for c in cells) + 2 * lab + 4 * GRID) if cells else 0
    ch_ = sn(max(c.bbox()[3] - c.bbox()[1] for c in cells) + 3 * GRID) if cells else 0
    for i, c in enumerate(cells):
        bb = c.bbox()
        cv.merge(c, (i % cols) * cw + lab - bb[0], (i // cols) * ch_ - bb[1])
    if left:
        bb = cv.bbox()
        loose(cv, left, bb[0], bb[3] + 2 * GRID)
    return cv


# ------------------------------------------------------------------ arrays of identical parts
def pull_array(recs, rows_per_col=13):
    """Resistors from signals to one supply (terminations, pull-downs/-ups): per supply a column of horizontal resistors,
    the signal on the left (its label or wire), the supply bus on the right ending in one power symbol."""
    cv = D.Canvas()
    by = {}
    rest = []
    for r in recs:
        ns = [v for v in r["nets"].values()]
        rails = [n for n in ns if n and K.is_power(n)]
        if len(r["sym"].unit_pins(r["unit"])) == 2 and len(rails) == 1 and len(set(ns)) == 2:
            by.setdefault(rails[0], []).append(r)
        else:
            rest.append(r)
    x0 = 0.0
    for rail, lst in by.items():
        cols = [lst[i:i + rows_per_col] for i in range(0, len(lst), rows_per_col)]
        for col in cols:
            sig = [other(r, rail) for r in col]
            lw = max(D.label_len(s, True) for s in sig)
            xr = sn(x0 + lw + 2 * GRID)                 # resistor's signal end
            pw = max(text_w(r) for r in col)
            yy = 3 * GRID
            ends = []
            for k, r in enumerate(col):
                y = sn(yy + k * 2 * GRID)
                s = sig[k]
                inst, fp = place2(cv, r, pin_of(r, s), xr, y, (1, 0), "none")
                inst.fields = [(r["ref"], xr + 3.81, y - 2.0, "center"), (str(r["value"]), fp[0] + 1.0, y - 2.0, "left")]
                cv.port(s, xr, y, (-1, 0))
                ends.append(fp)
            xb = sn(ends[0][0] + max(D.tw(str(col[0]["value"])) + 3.0, 2 * GRID))
            for fp in ends:
                cv.wire(rail, fp, (xb, fp[1]))
            top, bot = ends[0][1], ends[-1][1]
            if rail == "GND":
                cv.wire(rail, (xb, top), (xb, bot + GRID))
                cv.power("GND", xb, bot + GRID, (0, 1))
            else:
                cv.wire(rail, (xb, top - GRID), (xb, bot))
                cv.power(rail, xb, top - GRID, (0, -1))
            x0 = sn(xb + 6 * GRID)
    if rest:
        bb = cv.bbox() if cv.insts else (0, 0, 0, 0)
        loose(cv, rest, 0, bb[3] + 2 * GRID)
    return cv


def series_array(recs, rows_per_col=12):
    """Series resistors between two signals, one row each: label, resistor, label."""
    cv = D.Canvas()
    cols = [recs[i:i + rows_per_col] for i in range(0, len(recs), rows_per_col)]
    x0 = 0.0
    for col in cols:
        lw = max(D.label_len(r["nets"][two_pins(r)[0]], True) for r in col) + max(0.0, max(D.tw(r["ref"]) for r in col) - 3.2)
        rw = max(D.label_len(r["nets"][two_pins(r)[1]], True) for r in col) + max(0.0, max(D.tw(str(r["value"])) for r in col) - 3.2)
        xr = sn(x0 + lw + GRID)
        for k, r in enumerate(col):
            y = sn(3 * GRID + k * 2 * GRID)
            a, b = two_pins(r)
            inst, fp = place2(cv, r, a, xr, y, (1, 0), "none")
            cv.wire(r["nets"][a], (xr - max(0.0, D.tw(r["ref"]) - 3.2) - GRID, y), (xr, y))
            cv.wire(r["nets"][b], (fp[0], y), (fp[0] + max(0.0, D.tw(str(r["value"])) - 3.2) + GRID, y))
            inst.fields = [(r["ref"], xr + 3.81 - 0.6, y - 2.0, "right"), (str(r["value"]), xr + 3.81 + 0.6, y - 2.0, "left")]
            cv.port(r["nets"][a], sn(xr - max(0.0, D.tw(r["ref"]) - 3.2) - GRID), y, (-1, 0))
            cv.port(r["nets"][b], sn(fp[0] + max(0.0, D.tw(str(r["value"])) - 3.2) + GRID), y, (1, 0))
        x0 = sn(xr + 7.62 + rw + 4 * GRID)
    return cv
