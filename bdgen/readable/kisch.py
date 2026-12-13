"""KiCad 10 schematic primitives of the readable-schematic engine (bdgen.readable).

Symbols (KiCad library symbols, generated rectangle symbols from a pin table, the IEC graphic for discrete MOSFETs),
deterministic UUIDs, the s-expression reader and writer, and the supply-net rules (rails and GND drawn as power
symbols). The pages themselves are drawn by draw.py, recipes.py and pages.py.

Settings a unit gives (bdgen.readable.configure): LIB, the library name of the generated symbols (lib_id "LIB:name");
LIB_FILE, the project-local file they are written to; PROJECT, the KiCad project name; COMPANY and DRAWN for the
title block; GENERATOR, the generator name written into the files; FP_LIBS, footprint-library URIs that are not in
KiCad's standard footprint folder. Defaults below are neutral; nothing here names a unit.
"""
import math
import os
import re
import uuid
from pathlib import Path

NS = uuid.UUID("0b6f7d4e-3f0c-4d7e-9a51-6b8f0b5c2a10")
GRID = 2.54

# ---- settings (set through bdgen.readable.configure)
PROJECT = "readable"        # KiCad project name: <PROJECT>.kicad_sch, .kicad_pro, .net, .pdf
LIB = "GEN"                 # library name of the generated symbols (lib_id prefix)
LIB_FILE = None             # their library file in the project folder; None: <PROJECT>_gen.kicad_sym
COMPANY = ""                # title block company
DRAWN = "(generated)"       # title block "Drawn:" line
GENERATOR = "bdgen_readable"    # (generator ...) written into the .kicad_sch and .kicad_sym files
FP_LIBS = {}                # footprint library name -> URI, for libraries outside KiCad's standard folder


def lib_file():
    return LIB_FILE or f"{PROJECT}_gen.kicad_sym"


def symbol_dir():
    """KiCad's stock symbol folder: KICAD_BIN (the KiCad bin folder) if set, else bdgen's search
    (KICAD_SYMBOL_DIR, then the standard install locations)."""
    if os.environ.get("KICAD_BIN"):
        return Path(os.environ["KICAD_BIN"]).parent / "share" / "kicad" / "symbols"
    from bdgen.library.kicad_symbols import find_symbol_dir
    return Path(find_symbol_dir())


# power symbol and ERC flag references, numbered across the whole schematic (one counter per prefix, reset at the
# start of each build pass by reset_power_refs) so that KiCad's annotation check sees no duplicates
_PSEQ = {}


def reset_power_refs():
    _PSEQ.clear()


def power_ref(prefix):
    _PSEQ[prefix] = _PSEQ.get(prefix, 0) + 1
    return f"{prefix}{_PSEQ[prefix]:04d}"


def uid(*parts):
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))


def _ohms(text):
    """Resistance in ohms from a value text such as '1.5 kΩ', '402 Ω', '10k', '100k', '2.43 kΩ 0.1 %'."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([kKmM]?)", text or "")
    if not m:
        return None
    return float(m.group(1)) * {"": 1, "k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}[m.group(2)]


def _code_ohms(pn):
    """Resistance from a Panasonic ERA/ERJ ordering code: 3 digits (E24) or 4 digits (E96) before the suffix,
    last digit the power of ten; 'R' marks the decimal point."""
    m = re.search(r"[A-Z]((?:\d|R){3,4})[A-Z]?$", pn)
    if not m:
        return None
    d = m.group(1)
    if "R" in d:
        return float(d.replace("R", "."))
    return float(d[:-1]) * 10 ** int(d[-1])


def resolve_pn(pn, value, ref=""):
    """A BOM row naming two part numbers 'A / B' (a divider pair) gives each part the one matching its value."""
    parts = [p.strip() for p in re.split(r"\s*/\s+|,\s*", pn or "") if p.strip()]
    if len(parts) < 2 or not all(re.match(r"ER[AJ]-", p) for p in parts):
        return pn
    want = _ohms(value)
    hit = [p.strip() for p in parts if want is not None and _code_ohms(p.strip()) is not None
           and abs(_code_ohms(p.strip()) - want) <= 1e-6 * max(want, 1)]
    if len(hit) != 1:
        raise SystemExit(f"{ref}: cannot choose one part number from '{pn}' for value '{value}'")
    return hit[0]


def q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def fmt(v):
    return f"{v:.4f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def snap(v):
    return round(v / GRID * 2) * GRID / 2      # 1.27 mm grid


# ------------------------------------------------------------------ s-expressions (library parsing)
class Q(str):
    """A quoted string atom."""


def parse(text):
    tok = re.findall(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()"]+', text)
    stack, cur = [], []
    for t in tok:
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif t.startswith('"'):
            cur.append(Q(t[1:-1].replace('\\"', '"').replace("\\\\", "\\")))
        else:
            cur.append(t)
    return cur[0] if len(cur) == 1 else cur


def emit(node, ind=1):
    if not isinstance(node, list):
        return q(node) if isinstance(node, Q) else str(node)
    head = [emit(x, ind) for x in node if not isinstance(x, list)]
    kids = [x for x in node if isinstance(x, list)]
    s = "(" + " ".join(head)
    for k in kids:
        s += "\n" + "\t" * ind + emit(k, ind + 1)
    return s + ("\n" + "\t" * (ind - 1) + ")" if kids else ")")


def find(node, key):
    return [x for x in node if isinstance(x, list) and x and x[0] == key]


# ------------------------------------------------------------------ symbols
class Symbol:
    """lib_id, the lib_symbols block, and the pins: number -> (name, etype, unit, x, y, angle)."""

    def __init__(self, lib_id, block, pins, units, ref_prefix, power=False):
        self.lib_id, self.block, self.pins, self.units, self.ref_prefix, self.power = lib_id, block, pins, units, ref_prefix, power

    def unit_pins(self, unit):
        return {n: p for n, p in self.pins.items() if p[2] in (0, unit)}


_LIBS = {}


def lib_symbol(lib, name):
    """Load a KiCad library symbol (resolving 'extends') and return a Symbol named lib:name."""
    if lib not in _LIBS:
        _LIBS[lib] = parse((symbol_dir() / f"{lib}.kicad_sym").read_text(encoding="utf-8"))
    syms = {s[1]: s for s in find(_LIBS[lib], "symbol")}
    node = [x if not isinstance(x, list) else x for x in syms[name]]
    ext = find(node, "extends")
    if ext:
        base = syms[ext[0][1]]
        props = {p[1]: p for p in find(node, "property")}
        merged = []
        for x in base:
            if isinstance(x, list) and x[0] == "property" and x[1] in props:
                merged.append(props.pop(x[1]))
            elif isinstance(x, list) and x[0] == "symbol":
                merged.append(["symbol", Q(str(x[1]).replace(ext[0][1] + "_", name + "_", 1))] + x[2:])
            else:
                merged.append(x)
        merged += list(props.values())
        node = merged
    node = [node[0], Q(f"{lib}:{name}")] + node[2:]
    pins, units = {}, set()
    for sub in find(node, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        unit = int(m.group(1))
        if unit:
            units.add(unit)
        for p in find(sub, "pin"):
            at = find(p, "at")[0]
            num = find(p, "number")[0][1]
            pname = find(p, "name")[0][1]
            pins[str(num)] = (str(pname), p[1], unit, float(at[1]), float(at[2]), int(float(at[3])))
    ref = find(node, "property")
    prefix = next((str(p[2]) for p in ref if p[1] == "Reference"), "U")
    return Symbol(f"{lib}:{name}", emit(node, 2), pins, sorted(units) or [1], prefix.strip("#"),
                  power=bool(find(node, "power")))


# discrete MOSFETs drawn with the IEC 60617 graphic (KiCad Device:Q_NMOS / Q_PMOS) under our own name and pin
# numbers (1 gate, 2 source, 3 drain: the SOT-23 / SC-70 pinout of these parts), not as a box (2026-12-09)
IEC_FETS = {"NVS4001NT1G": "Q_NMOS", "2V7002WT1G": "Q_NMOS", "DMG2305UXQ-7": "Q_PMOS"}


def iec_fet(name, ref_prefix, lib, descr):
    base = lib_symbol("Device", IEC_FETS[name])
    blk = base.block.replace(f'"Device:{IEC_FETS[name]}"', q(f"{lib}:{name}"))
    blk = blk.replace(f'"{IEC_FETS[name]}_', f'"{name}_')
    blk = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" {q(name)}', blk, count=1)
    blk = re.sub(r'\(property "Description" "[^"]*"', f'(property "Description" {q(descr)}', blk, count=1)
    num = {"G": "1", "S": "2", "D": "3"}
    blk = re.sub(r'\(number "([GSD])"', lambda m: f'(number "{num[m.group(1)]}"', blk)
    pins = {num[k]: v for k, v in base.pins.items()}
    return Symbol(f"{lib}:{name}", blk, pins, [1], ref_prefix)


def make_symbol(name, units, ref_prefix="U", lib=None, descr=""):
    """Generated rectangle symbol (a discrete MOSFET: the IEC graphic, iec_fet). units: list of (unit title, left pins, right pins); a pin is
    (number, name, etype), or None for an empty pin row (a gap between pin groups). Left pins point left,
    right pins point right, 2.54 mm apart. lib: library name (default LIB)."""
    lib = lib or LIB
    if name in IEC_FETS:
        return iec_fet(name, ref_prefix, lib, descr)
    pins, subs = {}, []
    # pin numbers longer than two characters (BGA balls "AA14") are longer than a 2.54 mm pin and ran into the
    # pin name: longer pins then
    nums = [len(str(p[0])) for u in units for side in u[1:] for p in side if p]
    plen = GRID if max(nums + [1]) <= 2 else 2 * GRID
    for ui, unit in enumerate(units, start=1):
        title, left, right = unit[:3]
        top, bottom = (unit[3], unit[4]) if len(unit) > 3 else ([], [])
        n = max(len(left), len(right), 1)
        wl = max([len(p[1]) for p in left if p] + [4]) * 1.27 * 0.9
        wr = max([len(p[1]) for p in right if p] + [4]) * 1.27 * 0.9

        def row(plist):     # x offsets along an edge: 2.54 mm within a run of one pin name, 10.16 mm between names
            off, xs = 0.0, []
            for i, p in enumerate(plist):
                if i:
                    off += GRID if p[1] == plist[i - 1][1] else 4 * GRID
                xs.append(off)
            return xs, off
        txs, tspan = row(top)
        bxs, bspan = row(bottom)
        # top and bottom pin names run vertically into the body: room for them above and below the side rows
        th = math.ceil((max([len(p[1]) for p in top] + [0]) * 1.27 * 0.9 + 1.27) / GRID) * GRID if top else 0
        bh = math.ceil((max([len(p[1]) for p in bottom] + [0]) * 1.27 * 0.9 + 1.27) / GRID) * GRID if bottom else 0
        w = snap(max(wl + wr + 7.62, 15.24, max(tspan, bspan) + 4 * GRID))
        h = n * GRID + GRID + th + bh
        x0, x1 = -snap(w / 2), snap(w / 2)
        y0 = h / 2
        body = (f'(symbol {q(f"{name}_{ui}_1")}\n\t\t\t\t(rectangle (start {fmt(x0)} {fmt(y0)}) (end {fmt(x1)} {fmt(-y0)})'
                f' (stroke (width 0.254) (type default)) (fill (type background)))')
        edges = [(i, pin, 0) for i, pin in enumerate(left)] + [(i, pin, 1) for i, pin in enumerate(right)]
        edges += [(i, pin, 2) for i, pin in enumerate(top)] + [(i, pin, 3) for i, pin in enumerate(bottom)]
        for i, pin, side in edges:
            if pin is None:
                continue
            num, pname, et = pin
            if side < 2:
                y = snap(y0 - th - GRID - i * GRID)
                x = x0 - plen if side == 0 else x1 + plen
                ang = 0 if side == 0 else 180
            else:
                xs, span = (txs, tspan) if side == 2 else (bxs, bspan)
                x = xs[i] - math.floor(span / 2 / GRID) * GRID        # on the 2.54 mm grid, centred
                y = snap(y0 + plen) if side == 2 else snap(-y0 - plen)
                ang = 270 if side == 2 else 90
            pins[str(num)] = (pname, et, ui, x, y, ang)
            body += (f'\n\t\t\t\t(pin {et} line (at {fmt(x)} {fmt(y)} {ang}) (length {fmt(plen)})'
                     f' (name {q(pname)} (effects (font (size 1.27 1.27))))'
                     f' (number {q(num)} (effects (font (size 1.27 1.27)))))')
        subs.append(body + "\n\t\t\t)")
    lib_id = f"{lib}:{name}"
    block = (f'(symbol {q(lib_id)}\n\t\t\t(pin_names (offset 0.508))\n\t\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)\n'
             f'\t\t\t(property "Reference" {q(ref_prefix)} (at 0 {fmt(snap(max(max(len(u[1]), len(u[2])) for u in units) * 1.27 + 5))} 0) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Value" {q(name)} (at 0 0 0) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Footprint" "" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Datasheet" "" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             f'\t\t\t(property "Description" {q(descr)} (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
             + "\t\t\t" + "\n\t\t\t".join(subs) + "\n\t\t)")
    return Symbol(lib_id, block, pins, list(range(1, len(units) + 1)), ref_prefix)


LEFT_TYPES = ("power_in", "input")
# generated IC symbols: ground pins (and the exposed pad) at the bottom, supply pins on top; a regulator's or
# switch's power input stays on the left, where the power flows in
GND_PINS = {"GND", "AGND", "PGND", "SGND", "DGND", "Ground", "VSS", "VSSQ", "AVSS", "DVSS", "EP", "ePAD"}
SUPPLY_IN_PINS = {"IN", "VIN", "VIN1", "VIN2", "PVIN", "SVIN", "VREGIN", "BIAS"}


_CMC = []


def cmc_symbol():
    """Two-line common-mode filter (TDK ACM2012H): windings 1-4 and 2-3, terminals numbered counter-clockwise
    as the KiCad ACM2012 land (1, 2 on one end; 3, 4 on the other). One symbol for every sheet that uses it."""
    if not _CMC:
        _CMC.append(make_symbol("ACM2012H-900-2P-T03", [("ACM2012H", [("1", "1", "passive"), ("2", "2", "passive")],
                                                         [("4", "4", "passive"), ("3", "3", "passive")])], "L",
                                descr="TDK ACM2012H two-line common-mode filter, 0805 four-terminal; windings 1-4, 2-3"))
    return _CMC[0]


def table_symbol(pn, entry, ref_prefix="U", max_pins_per_unit=80):
    """Symbol from a pin-table entry ({"pins": [(number, name, etype)], "source": citation}): power and input pins on the left,
    the others on the right, in datasheet order; split into units when very large."""
    pins, seen_out = [], set()
    for num, pname, et in (tuple(p[:3]) for p in entry["pins"]):
        if et == "power_out":       # repeated output pins (SW, VOUT): one drives, the rest are passive for ERC
            et = "passive" if pname in seen_out else et
            seen_out.add(pname)
        pins.append((num, pname, et))
    name = re.sub(r"[^A-Za-z0-9_.+-]", "_", pn)
    units = []
    for k in range(0, len(pins), max_pins_per_unit):
        chunk = pins[k:k + max_pins_per_unit]
        top, bottom = [], []
        if ref_prefix != "J":       # ICs: supply pins on top, ground pins at the bottom (connectors keep pin order)
            bottom = sorted((p for p in chunk if p[1] in GND_PINS), key=lambda p: p[1])
            top = sorted((p for p in chunk if p[2] == "power_in" and p not in bottom and p[1] not in SUPPLY_IN_PINS),
                         key=lambda p: p[1])
        chunk = [p for p in chunk if p not in top and p not in bottom]
        if "left_pins" in entry:    # explicit split (connectors: one contact row per side, pairs facing)
            left = [p for p in chunk if p[0] in entry["left_pins"]]
            right = [p for p in chunk if p[0] not in entry["left_pins"]]
        else:
            left = [p for p in chunk if p[2] in LEFT_TYPES]
            right = [p for p in chunk if p[2] not in LEFT_TYPES]
        while "left_pins" not in entry and len(left) > len(right) + 4:
            right.append(left.pop())
        while "left_pins" not in entry and len(right) > len(left) + 4:
            left.append(right.pop())
        units.append((f"{pn} ({k // max_pins_per_unit + 1})", left, right, top, bottom))
    return make_symbol(name, units, ref_prefix, descr=f"{pn}; pins: {entry.get('source', '')}")


# ------------------------------------------------------------------ supplies
def is_rail(net):
    return net == "GND" or str(net).startswith("+")


# supply nets drawn with power symbols (rails pointing up, GND pointing down), never with net labels
POWER_NETS = set()      # a unit adds its supply nets that do not start with "+" (plan POWER_NETS, design rails)


def is_power(net):
    return is_rail(net) or net in POWER_NETS


_RAIL = []


def rail_symbol():
    """One power symbol for every supply rail (KiCad's +3V3 arrow, renamed): the instance's value names the net."""
    if not _RAIL:
        base = lib_symbol("power", "+3V3")
        block = base.block.replace("power:+3V3", f"{LIB}:RAIL").replace("+3V3", "RAIL")
        _RAIL.append(Symbol(f"{LIB}:RAIL", block, base.pins, base.units, "PWR", power=True))
    return _RAIL[0]


# a power symbol's rotation for the direction it points (screen x right, y down): rails point up at 0 degrees,
# the GND symbol down
RAIL_ROT = {(0, -1): 0, (-1, 0): 90, (0, 1): 180, (1, 0): 270}
GND_ROT = {(0, 1): 0, (1, 0): 90, (0, -1): 180, (-1, 0): 270}
