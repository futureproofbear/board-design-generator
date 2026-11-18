"""KiCad backend: emit netlists and schematics, and drive kicad-cli headless.

Two emitters:

*   ``write_netlist`` produces a KiCad ``.net`` file -- the canonical
    interchange format, importable straight into pcbnew.
*   ``write_schematic`` produces a ``.kicad_sch``.  Stock symbol definitions are
    copied verbatim out of the installed libraries, instances are laid out on a
    grid, and every connection is made with a global label placed exactly on the
    pin's connection point.  That is enough for ``kicad-cli sch erc`` to run real
    KiCad ERC over a generated design.

    A design that declares ``metadata["schematic_blocks"]`` gets a *hierarchy*
    instead -- a contents sheet plus one or more child ``.kicad_sch`` per
    functional block, every page capped at ``PAGE_CAP_MM`` so the text on it
    is legible at fit-to-page zoom, and a block too big for one page spilling
    onto ``power (2 of 9)``-style continuation sheets.  Connectivity is
    unchanged: global labels are global across the whole hierarchy, so no sheet
    pins are involved and the two forms produce identical net membership when
    read back through ``kicad-cli sch export netlist`` (measured, 759 nets).
    Designs that declare nothing keep the flat sheet exactly as before.
"""
from __future__ import annotations

import datetime
import hashlib
import math
import re
import os
import subprocess
import uuid as _uuid

from bdgen import sexpr
from bdgen.model import PinType, natural_key
from bdgen.library import kicad_symbols as ks

SCH_VERSION = 20250114
NETLIST_VERSION = "E"

_PINTYPE = {
    PinType.INPUT: "input",
    PinType.OUTPUT: "output",
    PinType.BIDIR: "bidirectional",
    PinType.TRISTATE: "tri_state",
    PinType.PASSIVE: "passive",
    PinType.POWER_IN: "power_in",
    PinType.POWER_OUT: "power_out",
    PinType.OPEN_COLLECTOR: "open_collector",
    PinType.NC: "no_connect",
    PinType.UNSPECIFIED: "unspecified",
}


GRID = 1.27
#: clear space reserved on each side of a symbol for its label stubs
GUTTER = 76.2

#: KiCad's hard maximum page dimension, 120 inches. Measured, not looked up:
#: a sheet asking for ``(paper "User" 1620 4030)`` plots at 1620 x 3048.
MAX_PAGE_MM = 3048.0
STUB = 7.62

#: Smallest paper the emitter will ask for -- A3 -- and the clear space left
#: below the last row of symbols.
MIN_PAGE_MM = (420.0, 297.0)
BOTTOM_MARGIN = 25.4

#: Readability cap on a page of a *hierarchy*, and the reason pagination
#: exists at all.
#:
#: Text on these sheets is a fixed 1.27 mm everywhere, so how readable a page
#: is at fit-to-page zoom is decided entirely by the paper: the ratio of text
#: height to page width.  A4 with 1.27 mm text is 1:234 and A3 is 1:331, both
#: comfortable.  D-041's hierarchy ran from 1:414 on its smallest page to
#: **1:1590** on the SoC root (2019 x 1405 mm), which nobody can read.
#:
#: 1.27 x 400 = 508, so a page no larger than this in either direction is
#: 1:400 or better -- the target, and smaller than the A2 (594 x 420) that was
#: asked for.  Enlarging the *font* instead is not an option: label text lives
#: inside ``GUTTER`` beside its symbol, so a bigger font needs a bigger gutter,
#: which needs a wider column, which restores the ratio it set out to fix.
PAGE_CAP_MM = 508.0

#: PWR_FLAGs are parked in a band below the last symbol, 50.8 mm apart.  Six
#: to a row keeps the band (and the net-name label on each flag) inside a
#: capped page; twelve, as it used to be, needs 660 mm of paper and would have
#: put the right-hand flags off the edge of every page here.
_FLAG_COLS = 6
_FLAG_PITCH = 50.8


def _snap(v: float) -> float:
    """Snap a coordinate to KiCad's 1.27 mm connection grid."""
    return round(round(v / GRID) * GRID, 4)


def _stable_uuid(*parts) -> str:
    """Deterministic UUID so regenerating a design produces a stable diff."""
    h = hashlib.sha1("::".join(str(p) for p in parts).encode()).hexdigest()
    return "%s-%s-%s-%s-%s" % (h[:8], h[8:12], h[12:16], h[16:20], h[20:32])


# --------------------------------------------------------------------------
# Netlist
# --------------------------------------------------------------------------

def build_netlist(design) -> list:
    S = sexpr.Sym
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    comps = [S("components")]
    for inst in sorted(design.instances.values(),
                       key=lambda i: natural_key(i.ref)):
        part = inst.part
        lib = part.attributes.get("kicad_lib", "bdgen")
        symbol = part.attributes.get("kicad_symbol", part.key)
        comp = [S("comp"), [S("ref"), inst.ref],
                [S("value"), inst.display_value],
                [S("footprint"), inst.footprint or part.footprint or ""],
                [S("libsource"), [S("lib"), lib], [S("part"), symbol],
                 [S("description"), part.description]],
                # Instance, not part: every chip resistor on the board shares
                # library key "R", and what you order is decided per placement
                # by its value and footprint.
                [S("property"), [S("name"), "MPN"],
                 [S("value"), inst.bom_mpn]]]
        if inst.bom_manufacturer:
            comp.append([S("property"), [S("name"), "Manufacturer"],
                         [S("value"), inst.bom_manufacturer]])
        if inst.dnp:
            comp.append([S("property"), [S("name"), "dnp"], [S("value"), "1"]])
        if inst.bank_voltages:
            comp.append([S("property"), [S("name"), "BankVoltages"],
                         [S("value"), ", ".join(
                             "%s=%.4gV" % kv for kv in
                             sorted(inst.bank_voltages.items()))]])
        comp.append([S("sheetpath"), [S("names"), "/"], [S("tstamps"), "/"]])
        comp.append([S("tstamps"), _stable_uuid(design.name, inst.ref)])
        comps.append(comp)

    nets = [S("nets")]
    for code, net in enumerate(
            sorted(design.nets.values(), key=lambda n: natural_key(n.name)), 1):
        if not net.connections:
            continue
        node_list = [S("net"), [S("code"), str(code)], [S("name"), net.name]]
        for c in net.connections:
            inst = design.instances.get(c.ref)
            ptype = "passive"
            pfunc = ""
            if inst is not None and inst.part.has_pin(c.pin):
                pin = inst.part.pin(c.pin)
                ptype = _PINTYPE.get(pin.type, "passive")
                pfunc = pin.name
            node = [S("node"), [S("ref"), c.ref], [S("pin"), c.pin]]
            if pfunc:
                node.append([S("pinfunction"), pfunc])
            node.append([S("pintype"), S(ptype)])
            node_list.append(node)
        nets.append(node_list)

    return [
        S("export"), [S("version"), NETLIST_VERSION],
        [S("design"),
         [S("source"), design.name],
         [S("date"), now],
         [S("tool"), "bdgen 0.1"],
         [S("sheet"), [S("number"), "1"], [S("name"), "/"],
          [S("tstamps"), "/"],
          [S("title_block"), [S("title"), design.name],
           [S("comment"), [S("number"), "1"],
            [S("value"), design.description]]]]],
        comps,
        nets,
    ]


def write_netlist(design, path: str) -> str:
    node = build_netlist(design)
    text = sexpr.dumps(node, indent=2) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# --------------------------------------------------------------------------
# Schematic
# --------------------------------------------------------------------------

def _generated_symbol(part):
    """A plain rectangular symbol for parts with no stock KiCad equivalent."""
    S = sexpr.Sym
    pins = sorted(part.pins, key=lambda p: natural_key(p.number))
    n = len(pins)
    left = pins[: (n + 1) // 2]
    right = pins[(n + 1) // 2:]
    rows = max(len(left), len(right), 1)
    height = _snap(rows * 2.54 + 5.08)
    width = 50.8
    hx, hy = width / 2, _snap(height / 2)

    body = [S("symbol"), "%s_0_1" % part.key,
            [S("rectangle"),
             [S("start"), -hx, -hy], [S("end"), hx, hy],
             [S("stroke"), [S("width"), 0.254], [S("type"), S("default")]],
             [S("fill"), [S("type"), S("background")]]]]

    unit = [S("symbol"), "%s_1_1" % part.key]
    for side, items in (("L", left), ("R", right)):
        for i, p in enumerate(items):
            y = hy - 2.54 * (i + 1)
            if side == "L":
                x, angle = -hx - 5.08, 0
            else:
                x, angle = hx + 5.08, 180
            unit.append([
                S("pin"), S(_PINTYPE.get(p.type, "passive")), S("line"),
                [S("at"), x, y, angle],
                [S("length"), 5.08],
                [S("name"), p.name, [S("effects"), [S("font"),
                 [S("size"), 1.27, 1.27]]]],
                [S("number"), p.number, [S("effects"), [S("font"),
                 [S("size"), 1.27, 1.27]]]],
            ])

    return [
        S("symbol"), "bdgen:%s" % part.key,
        [S("pin_numbers"), [S("hide"), S("no")]],
        [S("pin_names"), [S("offset"), 1.016]],
        [S("exclude_from_sim"), S("no")],
        [S("in_bom"), S("yes")], [S("on_board"), S("yes")],
        _prop("Reference", "U", 0, hy + 2.54),
        _prop("Value", part.mpn, 0, hy + 5.08),
        _prop("Footprint", part.footprint or "", 0, -hy - 2.54, hide=True),
        _prop("Datasheet", part.datasheet or "", 0, -hy - 5.08, hide=True),
        _prop("Description", part.description or "", 0, -hy - 7.62, hide=True),
        body, unit,
    ]


def _prop(name, value, x, y, hide=False, size=1.27, justify=""):
    S = sexpr.Sym
    eff = [S("effects"), [S("font"), [S("size"), size, size]]]
    if justify:
        eff.append([S("justify"), S(justify)])
    if hide:
        eff.append([S("hide"), S("yes")])
    return [S("property"), name, str(value), [S("at"), x, y, 0], eff]


def _symbol_units(sym_node) -> dict:
    """``{unit number: {pin number: (x, y, angle)}}``.

    KiCad splits a multi-unit part into sub-symbols named ``NAME_<unit>_<style>``
    -- an op-amp's two halves, or, more often here, a part whose supply pins
    live in a unit of their own.  Placing only unit 1 leaves those pins off the
    sheet entirely, which ERC reports as a missing power pin.
    """
    units = {}
    shared = {}                   # unit 0: common to every unit of the symbol
    for node in sexpr.walk(sym_node):
        if sexpr.head(node) != "symbol" or len(node) < 2:
            continue
        name = str(node[1])
        m = re.search(r"_(\d+)_(\d+)$", name)
        if not m:
            continue
        unit = int(m.group(1))
        for pin in sexpr.children(node, "pin"):
            at = sexpr.child(pin, "at")
            num = sexpr.value(pin, "number", 1)
            if at is None or num is None:
                continue
            angle = float(at[3]) if len(at) > 3 else 0.0
            target = shared if unit == 0 else units.setdefault(unit, {})
            target[str(num)] = (float(at[1]), float(at[2]), angle)

    # Unit 0 is *usually* graphics only, and this used to skip it outright.
    # But a stock symbol may legitimately put a pin there, meaning "this pin
    # is common to every unit" -- the shared anode of the RCLAMP3328P TVS
    # family, which SP7538P and half a dozen others extend, is pin 3 of unit
    # 0.  Skipping it left that pin off the sheet with no label, so a pin the
    # netlist had wired came back from KiCad ERC as "Pin not connected": a
    # correct netlist and a schematic that contradicted it.
    # A unit-0 pin is drawn on every unit body, so it needs a stub on each
    # placed unit; they all carry the same net, so there is nothing to merge.
    if shared:
        if units:
            for pins in units.values():
                for num, pos in shared.items():
                    pins.setdefault(num, pos)
        else:
            units[1] = dict(shared)

    if not units:
        # a flat symbol, or one bdgen generated itself
        units[1] = _symbol_pin_positions(sym_node)

    # `units[1] = flat` used to be conditional on `flat` being non-empty, so a
    # part with **no pins at all** produced no units, and the placer -- which
    # iterates units, not instances -- never placed it.  Three fiducials
    # (`fiducial_1mm`, 0 pins) were therefore absent from every schematic this
    # project has ever emitted: 436 instances in, 433 on the sheet, and no
    # count anywhere compared the two.  A pinless part has nothing to connect,
    # but it is still a thing on the board and belongs in the drawing.
    return units


def _symbol_pin_positions(sym_node) -> dict:
    """``{pin number: (x, y, angle)}`` in library coordinates.

    The angle matters: a pin's body extends *along* it, so the free end -- the
    direction a label stub has to leave in -- is the opposite way.  Symbols with
    pins on their top and bottom edges are common, and routing those sideways
    drags the stub straight across the rest of the symbol.
    """
    out = {}
    for node in sexpr.walk(sym_node):
        if sexpr.head(node) != "pin":
            continue
        at = sexpr.child(node, "at")
        num = sexpr.value(node, "number", 1)
        if at is None or num is None:
            continue
        angle = float(at[3]) if len(at) > 3 else 0.0
        out[str(num)] = (float(at[1]), float(at[2]), angle)
    return out


def _outward(angle: float) -> tuple:
    """Unit step, in schematic coordinates, leading away from the symbol."""
    a = int(angle) % 360
    return {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}.get(a, (1, 0))


def _gather_symbol_defs(design) -> dict:
    """``{part key: (lib_id, symbol definition node)}`` for the whole design.

    Shared across every sheet of a hierarchy: the definition is identical
    wherever the part is placed, and only the *set* emitted into a given
    sheet's ``lib_symbols`` differs.
    """
    defs = {}
    for inst in design.instances.values():
        part = inst.part
        if part.key in defs:
            continue
        lib = part.attributes.get("kicad_lib")
        symname = part.attributes.get("kicad_symbol")
        node = None
        if lib and symname:
            node = _stock_symbol_node(lib, symname)
        if node is None:
            node = _generated_symbol(part)
            lib_id = "bdgen:%s" % part.key
        else:
            lib_id = "%s:%s" % (lib, symname)
            node = list(node)
            node[1] = lib_id
        defs[part.key] = (lib_id, node)
    return defs


def _net_of(design) -> dict:
    """``{ref: {pin number: net name}}``.

    Needed during placement so the stub router can tell a harmless same-net
    crossing from a real short.  Built over the whole design, not one sheet:
    a part's nets do not change because it was drawn on a different page.
    """
    out = {}
    for net in design.nets.values():
        if not net.name:
            continue
        for c in net.connections:
            out.setdefault(c.ref, {})[c.pin] = net.name
    return out


def build_schematic(design, project_name: str = "") -> tuple:
    """Return (flat schematic s-expression, {ref: lib_id}).

    One sheet holding every instance in the design.  This is the original
    emitter and it stays the default; see ``build_hierarchical_schematic`` for
    the multi-page form, which a design opts into by declaring
    ``metadata["schematic_blocks"]``.

    The flat sheet is **not** capped at ``PAGE_CAP_MM``.  It cannot be: the
    whole design on one page is metres across whatever the grid, and there is
    no second page to spill onto.  Its only ceiling is the one KiCad enforces.
    """
    order = sorted(design.instances.values(), key=lambda i: natural_key(i.ref))
    defs = _gather_symbol_defs(design)
    pin_cache, widest = _pin_metrics(order, defs)
    col_w = _snap(widest + 2 * GUTTER)
    flag_rails = sorted(_undriven_rails(design))
    columns = _columns_for_best_shape(order, col_w, widest, pin_cache, defs,
                                      flag_rails)
    node, ref_lib, _page, placements = _emit_sheet(
        design, order, defs, _net_of(design),
        project_name or design.name,
        pin_cache=pin_cache, widest=widest, col_w=col_w, columns=columns,
        sheet_uuid=_stable_uuid(design.name, "sheet"),
        inst_path="/" + _stable_uuid(design.name, "sheet"),
        title=design.name, subtitle=design.description,
        flag_rails=flag_rails)
    _assert_every_unit_drawn(design, pin_cache, placements)
    return node, ref_lib


def _assert_every_unit_drawn(design, pin_cache, placements):
    """Fail loudly unless every instance was drawn exactly once, unit by unit.

    Two distinct failures hide here and only counting finds either.

    The placer walks symbol *units*, not instances, so a part that yields no
    unit -- a footprint-only feature with no pins -- disappears without
    changing any return code.  That is how three fiducials stayed off every
    schematic this project ever emitted (D-041).

    Pagination adds the second: a sheet boundary in the wrong place drops an
    instance or draws it twice, and the netlist -- which is built from the
    design, not from the sheets -- would not notice.  Counting *refs* is not
    enough, because U40, U41, U44 and U45 are two-unit symbols and legitimately
    contribute two placements each; the unit of comparison is the
    ``(ref, unit)`` pair.
    """
    want = {}
    for ref, inst in design.instances.items():
        for unit in pin_cache[inst.part.key]:
            want[(ref, unit)] = 1

    got = {}
    for key in placements:
        got[key] = got.get(key, 0) + 1

    missing = sorted(set(want) - set(got))
    extra = sorted(k for k in got if k not in want)
    twice = sorted(k for k, n in got.items() if n > 1)
    if missing or extra or twice:
        raise AssertionError(
            "schematic drew %d symbol placements for %d expected: "
            "%d missing %r, %d unexpected %r, %d drawn more than once %r"
            % (sum(got.values()), len(want), len(missing), missing[:8],
               len(extra), extra[:8], len(twice), twice[:8]))


# -- placement geometry ----------------------------------------------------
#
# Three numbers decide every page in this file, and they are all consequences
# of one another:
#
# *   ``widest`` -- the widest symbol that has to be placed;
# *   ``col_w = widest + 2 * GUTTER`` -- the column pitch, so that every symbol
#     has a full gutter of clear space each side and a label stub, which may
#     only run half a gutter, can never reach the next column;
# *   the page, which is the columns actually used plus the margins.
#
# On the ALPHA15 ``widest`` is 61.0 mm (a bdgen-generated rectangle: a 50.8 mm
# body plus a 5.08 mm pin each side) for all but a handful of stock symbols,
# so ``col_w`` is 213.4 mm on essentially every page.

def _pin_metrics(order, defs) -> tuple:
    """``({part key: {unit: {pin: (x, y, angle)}}}, widest symbol in mm)``."""
    cache, widest = {}, 0.0
    for inst in order:
        key = inst.part.key
        if key not in cache:
            cache[key] = _symbol_units(defs[key][1])
        for pin_pos in cache[key].values():
            if pin_pos:
                widest = max(widest,
                             max(abs(v[0]) for v in pin_pos.values()) * 2)
    return cache, widest


def _unit_span(pin_pos) -> float:
    """Vertical room one placed unit needs: its pins, plus room for labels."""
    return max((abs(v[1]) for v in pin_pos.values()), default=10) * 2 + 30.0


def _left_margin(widest) -> float:
    """Where the centre of the first column sits.

    Half a symbol plus a full gutter from the page edge -- exactly the
    clearance every other column has from its neighbour.  It used to be a flat
    50 mm, which leaves a 61 mm-wide symbol 19.5 mm from the edge while its
    left-hand labels, which are right-justified and therefore grow *away* from
    the symbol, need most of a gutter.  Any net name longer than about eleven
    characters ran off the paper.  That was invisible on a two-metre sheet
    where the labels were unreadable anyway, and it is the first thing you see
    on a 420 mm one.
    """
    return widest / 2.0 + GUTTER


def _flow(order, columns, col_w, top_y, pin_cache, defs, net_of, *, left,
          height_cap=None) -> tuple:
    """Place instances down ``columns`` columns; shortest column takes next.

    Column flow, not row flow: a 994-ball BGA is over a metre tall as a symbol,
    and laying out in rows would drop it straight through everything placed
    above it.

    An **instance is atomic**.  Every unit of a two-unit part goes on the same
    page, which is what lets a reader find both halves of U44 without leafing
    through the document, and what lets the drawn-once check compare
    ``(ref, unit)`` pairs against the design rather than against itself.

    With ``height_cap`` set the flow stops *before* the first instance that
    would push a column past it and reports how many it took.  That is the
    whole of pagination: the caller emits what was taken and calls again with
    the rest.  Returns ``(placed, occupied, bottom, columns_used, taken)``.
    """
    col_x = [_snap(left + i * col_w) for i in range(columns)]
    col_y = [_snap(top_y)] * columns
    placed, occ, used, taken = [], {}, 0, 0
    strip = None                  # open strip: [column, row centre y, parts in it]
    strip_h = _strip_height()

    for inst in order:
        lib_id = defs[inst.part.key][0]
        units = pin_cache[inst.part.key]
        if _is_strip_unit(units):
            unit = next(iter(units))
            pin_pos = units[unit]
            trial_y = list(col_y)
            if strip is not None and strip[2] < STRIP_MAX:
                col, y, k = strip
            else:
                col = min(range(columns), key=lambda i: (trial_y[i], i))
                y = _snap(trial_y[col] + strip_h / 2)
                k = 0
                trial_y[col] = _snap(y + strip_h / 2 + 5.08)
            if height_cap is not None and max(trial_y) > height_cap and taken:
                break
            col_y = trial_y
            strip = [col, y, k + 1]
            x = _snap(col_x[col] - (STRIP_MAX - 1) * STRIP_PITCH / 2
                      + k * STRIP_PITCH)
            placed.append((inst, lib_id, x, y, strip_h, pin_pos, unit, 1))
            used = max(used, col + 1)
            mine = net_of.get(inst.ref, {})
            for num, (px, py, _a) in pin_pos.items():
                occ[(_snap(x + px), _snap(y - py))] = mine.get(num, "")
            taken += 1
            continue
        strip = None
        trial_y, trial = list(col_y), []
        for unit in sorted(units):
            pin_pos = units[unit]
            span = _unit_span(pin_pos)
            col = min(range(columns), key=lambda i: (trial_y[i], i))
            x = col_x[col]
            y = _snap(trial_y[col] + span / 2)
            trial_y[col] = _snap(y + span / 2 + 25.4)
            trial.append((inst, lib_id, x, y, span, pin_pos, unit, len(units),
                          col))
        if height_cap is not None and max(trial_y) > height_cap and taken:
            break
        col_y = trial_y
        mine = net_of.get(inst.ref, {})
        for entry in trial:
            placed.append(entry[:8])
            used = max(used, entry[8] + 1)
            _x, _y, pin_pos = entry[2], entry[3], entry[5]
            for num, (px, py, _a) in pin_pos.items():
                occ[(_snap(_x + px), _snap(_y - py))] = mine.get(num, "")
        taken += 1

    # Only the columns that actually took a symbol count towards the page.
    # Charging for all of them made every page of the D-041 hierarchy 1806 mm
    # wide, including the one holding five fiducials and test pads.
    return placed, occ, max(col_y), used, taken


#: Compact passives (opt-in).  With the default layout every symbol takes a
#: whole column slot, ``widest + 2 * GUTTER`` wide, so a 0402 capacitor gets
#: the same 160-200 mm of paper as the MCU and a page holds about a dozen
#: parts.  With ``COMPACT_PASSIVES`` on, a single-unit two-pin symbol whose
#: pins sit top and bottom (Device R, C, L, fuse) is packed side by side with
#: its neighbours in a row ("strip") of up to ``STRIP_MAX`` parts at
#: ``STRIP_PITCH``, captions beside the body.  Its labels run vertically, so a
#: neighbour 15 mm away is clear of them; the row is tall enough for a label of
#: ``STRIP_LABEL_MM`` above and below.  Consecutive strip parts share a row, so
#: a divider or an RC filter stays together in the order the design placed it.
COMPACT_PASSIVES = False
STRIP_PITCH = 15.24
STRIP_MAX = 8
STRIP_LABEL_MM = 25.4


#: Power symbols (opt-in): nets named here are drawn with the KiCad power
#: symbol of the same name (``power:GND``) instead of a global label, turned to
#: point away from the pin.  A power symbol and a global label of one name are
#: one net in KiCad, so pages may mix them.
POWER_SYMBOL_NETS = set()
#: Strip wiring (opt-in, needs COMPACT_PASSIVES): neighbours in a strip whose
#: pins on the same side carry the same net are joined by a wire, with one
#: label or power symbol for the run -- a row of decoupling capacitors is drawn
#: on one rail line and one ground line, as a person would draw it.
STRIP_WIRES = False

_PWR_ANGLE = {(0, 1): 0, (0, -1): 180, (1, 0): 90, (-1, 0): 270}
_pwr_count = [0]


def _net_marker(S, design, net_name, lx, ly, dx, dy, uid, project_name,
                inst_path, used_power):
    """A global label, or a power symbol for a net in POWER_SYMBOL_NETS.
    Returns ``(node, is_symbol)``."""
    if net_name in POWER_SYMBOL_NETS:
        used_power.add(net_name)
        _pwr_count[0] += 1
        ref = "#PWR%04d" % _pwr_count[0]
        return [
            S("symbol"), [S("lib_id"), "power:" + net_name],
            [S("at"), lx, ly, _PWR_ANGLE[(dx, dy)]], [S("unit"), 1],
            [S("exclude_from_sim"), S("no")],
            [S("in_bom"), S("no")], [S("on_board"), S("yes")],
            [S("dnp"), S("no")],
            [S("uuid"), _stable_uuid(design.name, *uid, "pwr")],
            _prop("Reference", ref, lx, ly, hide=True),
            _prop("Value", net_name, lx, ly, hide=True),
            [S("instances"),
             [S("project"), project_name,
              [S("path"), inst_path, [S("reference"), ref], [S("unit"), 1]]]],
        ], True
    angle = {(-1, 0): 0, (1, 0): 180, (0, 1): 270, (0, -1): 90}[(dx, dy)]
    return [
        S("global_label"), net_name,
        [S("shape"), S("bidirectional")],
        [S("at"), lx, ly, angle],
        [S("effects"), [S("font"), [S("size"), 1.27, 1.27]],
         # KiCad justifies a label at 180 or 270 degrees to the right; a
         # left-justified downward label is drawn back up over its own pin
         [S("justify"), S("right" if angle in (180, 270) else "left")]],
        [S("uuid"), _stable_uuid(design.name, *uid, net_name)],
        [S("property"), "Intersheetrefs", "${INTERSHEET_REFS}",
         [S("at"), lx, ly, 0],
         [S("effects"), [S("font"), [S("size"), 1.27, 1.27]],
          [S("hide"), S("yes")]]],
    ], False


def _wire(S, design, a, b, *uid):
    return [S("wire"), [S("pts"), [S("xy"), a[0], a[1]], [S("xy"), b[0], b[1]]],
            [S("stroke"), [S("width"), 0], [S("type"), S("default")]],
            [S("uuid"), _stable_uuid(design.name, *uid)]]


def _is_strip_unit(units) -> bool:
    if not COMPACT_PASSIVES or len(units) != 1:
        return False
    pin_pos = next(iter(units.values()))
    return len(pin_pos) == 2 and all(abs(v[0]) < 0.01 for v in pin_pos.values())


def _strip_height() -> float:
    return _snap(2 * (5.08 + STUB + STRIP_LABEL_MM))


def _strip_captions(inst, x, y):
    """Reference and Value of a strip part: left-justified beside the body."""
    return ((inst.ref, _snap(x + 2.54), _snap(y - 1.27)),
            (inst.display_value, _snap(x + 2.54), _snap(y + 1.27)))


def _flag_band_height(flag_rails) -> float:
    """Height the PWR_FLAG band adds below the last symbol, or 0.0.

    The first row sits 76.2 mm below the last symbol and rows pitch 25.4 mm, so
    one row's worth beyond the last of them clears its label.  This has to be
    part of the page-fit arithmetic, not an afterthought: leaving it out
    understated the height by a whole band, and once the page *choice* depended
    on the number that turned into a sheet KiCad silently clipped (D-041).
    """
    if not flag_rails:
        return 0.0
    rows = (len(flag_rails) + _FLAG_COLS - 1) // _FLAG_COLS
    return 76.2 + rows * 25.4


def _page_size(bottom, used, col_w, widest, *, flag_h=0.0,
               min_page_w=0.0) -> tuple:
    """Paper for a placement, as ``(w, h)``.

    The right edge sits one gutter past the last column's symbol -- the same
    clearance every other column already has.  It used to sit at
    ``50 + used * col_w + 50``: a whole column that was never placed, plus a
    margin, so **157 mm of every sheet was blank paper**.  That was invisible
    while pages were metres wide and it is decisive once they are capped -- at
    213.4 mm per column it is exactly the difference between fitting two
    columns on a 508 mm page and fitting one.
    """
    right = (_left_margin(widest) + max(used - 1, 0) * col_w
             + widest / 2.0 + GUTTER)
    return (_snap(max(right, min_page_w, MIN_PAGE_MM[0])),
            _snap(max(bottom + BOTTOM_MARGIN, bottom + flag_h,
                      MIN_PAGE_MM[1])))


def _columns_within(col_w, widest, cap) -> int:
    """Most columns whose page is still no wider than ``cap``.

    At least one, always: a single column that does not fit is the oversize
    case, and that is decided by the page's *height*, never its width.

    On this design the answer is **two**, and there is no lever that makes it
    three.  Two columns need ``2 * (30.5 + 76.2) + 213.4 = 426.7 mm``; three
    need 640.1, and the only term that could shrink is the gutter, which is
    what stops one column's label text reaching into the next.
    """
    n = 1
    while _page_size(0.0, n + 1, col_w, widest)[0] <= cap:
        n += 1
    return n


def _columns_for_best_shape(order, col_w, widest, pin_cache, defs,
                            flag_rails) -> int:
    """Column count for a page with no cap but KiCad's own -- the flat sheet.

    The page used to be hardcoded ``A0`` while the content grew to whatever
    height it needed.  On the ALPHA15 that is 1543 x 3954 mm against A0's
    1189 x 841, so **81% of the symbols fell outside the page** and the
    exported PDF -- shipped in the manufacturing package -- showed about a
    sixth of the design, with every return code 0 (D-040).

    So: try every column count, keep the ones KiCad will plot, and among those
    prefer the page closest to a sqrt(2) landscape sheet.  Every count, not a
    coarse ladder: column width is quantised, so each extra column costs
    213.4 mm here and an 8/10/12/16 ladder can step straight over the only
    count that fits.  It very nearly did -- the flat ALPHA15 sat 13 mm inside
    the ceiling at 12 columns and 464 mm outside it at 16.
    """
    flag_h = _flag_band_height(flag_rails)
    fits, all_cands = [], []
    for columns in range(1, 33):
        _p, _o, bottom, used, _t = _flow(order, columns, col_w, 50.0,
                                         pin_cache, defs, {},
                                         left=_left_margin(widest))
        w, h = _page_size(bottom, used, col_w, widest, flag_h=flag_h)
        all_cands.append((max(w, h), columns))
        if max(w, h) <= MAX_PAGE_MM:
            fits.append((abs(math.log((w / h) / math.sqrt(2.0))), columns))
        if columns >= len(order):
            break                 # more columns than symbols cannot help
    if fits:
        return min(fits)[1]
    # Nothing fits.  Take the least-bad and let `_emit_sheet` raise: a page
    # over the ceiling is content KiCad clips out of the plot while returning
    # 0, which is precisely the failure this search exists to prevent.
    return min(all_cands)[1]


def _paginate(order, col_w, widest, pin_cache, defs, *, cap=PAGE_CAP_MM,
              extra_h=0.0) -> list:
    """Split one block into the sheets it needs.  ``[(chunk, columns), ...]``.

    For each candidate column count, flow the whole remainder into it under the
    height cap and see how far it gets; keep the count that swallows the most
    instances, breaking ties towards the smaller page.  Maximising *fill* is
    the right objective once the page is capped -- the aspect-ratio preference
    that shapes the uncapped flat sheet would here just buy prettier pages and
    more of them.

    ``extra_h`` is room the sheet has to keep free below the flow; the PWR_FLAG
    band is the only user.

    **The one exception to the cap, and it is a real exception.**  U1 is a
    994-ball BGA drawn as a single rectangle: 497 pins down each side at
    2.54 mm is 1025.7 mm of symbol before anything else is placed.  No
    pagination makes that fit a 508 mm page, because it is one indivisible
    symbol.  So when even the first instance of a chunk does not fit, it gets a
    sheet of its own, sized to it, and that sheet is genuinely over the cap.
    Said here rather than papered over: a cap with a silent exception is worse
    than no cap at all.

    Three arrangements of the ``soc`` block were measured before choosing this
    one:

    *   **A** -- U1 alone, its 83 caps paginated after it: 8 pages, U1's page
        420.4 x 1126.5 mm holding 1 symbol.
    *   **B** -- U1 plus whatever fills the column beside it: 6 pages, U1's
        page 426.7 x 1126.5 mm holding 17 symbols.
    *   **C** -- D-041, the whole block on one page: 1 page, 1493.5 x 1126.5 mm
        holding 84 symbols.

    **A is kept**, and B is the interesting rejection.  B costs two fewer pages
    at the same page width, which looks free -- but a PDF viewer fits the whole
    page, so on a sheet 1126.5 mm tall it is the *height* that sets the zoom,
    and those sixteen capacitors would render at 1:887 exactly like the pages
    this change exists to remove.  A confines that to the one symbol that
    forces it, and U1's pin labels are something a reader zooms into anyway.
    (C is 1493.5 mm wide here rather than the 2019 mm D-041 measured, because
    the wasted right margin in :func:`_page_size` is gone; it is 1:1176 instead
    of 1:1590 and still unreadable.)
    """
    max_cols = _columns_within(col_w, widest, cap)
    height_cap = cap - max(BOTTOM_MARGIN, extra_h)

    def greedy(limit):
        rest, sheets = list(order), []
        while rest:
            best = None
            for columns in range(1, max_cols + 1):
                cand = _flow(rest, columns, col_w, 50.0, pin_cache, defs, {},
                             height_cap=limit, left=_left_margin(widest))
                taken = cand[4]
                if not taken:
                    continue
                w, h = _page_size(cand[2], cand[3], col_w, widest)
                score = (-taken, w * h, columns)
                if best is None or score < best[0]:
                    best = (score, columns, taken)
            if best is None:
                # Oversize: one symbol taller than any page this cap allows.
                sheets.append((rest[:1], 1))
                rest = rest[1:]
            else:
                _score, columns, taken = best
                sheets.append((rest[:taken], columns))
                rest = rest[taken:]
        return sheets

    pages = len(greedy(height_cap))
    if pages > 1:
        # First fit gives the fewest pages a block can occupy, and the worst
        # distribution across them: it fills each one to the cap and leaves the
        # remainder on the last, which here made `soc (8 of 8)` a single
        # capacitor on an otherwise empty sheet.  Since the count is already
        # minimal, tightening the height limit until one more page would be
        # needed costs nothing and spreads the block evenly -- `soc` goes from
        # 1/12/14/14/14/14/14/1 to 1/11/12/12/12/12/12/12.  The page count is
        # monotone in the limit, so this is a plain binary search.  (`power`
        # does not move: at 9 pages it is genuinely tight.)
        lo, hi = 0.0, height_cap
        while hi - lo > 1.0:
            mid = (lo + hi) / 2.0
            if len(greedy(mid)) <= pages:
                hi = mid
            else:
                lo = mid
        return greedy(hi)
    return greedy(height_cap) or [([], 1)]


def _emit_sheet(design, order, defs, net_of, project_name, *,
                pin_cache, widest, col_w, columns,
                sheet_uuid, inst_path, title, subtitle="",
                sheet_nodes=(), reserve_h=0.0, min_page_w=0.0,
                flag_rails=(), page="1") -> tuple:
    """Emit one ``.kicad_sch`` sheet holding ``order``.

    Returns ``(node, {ref: lib_id}, (page_w, page_h), [(ref, unit), ...])``.

    The grid is decided by the caller -- ``_columns_for_best_shape`` for the
    uncapped flat sheet, ``_paginate`` for a page of a hierarchy -- because
    only the caller knows whether there is a next page to spill onto.  This
    function places what it is given and refuses to emit a page KiCad would
    clip.

    Emitted in two passes.  Pass one fixes every symbol's position and records
    the coordinate of every pin on the sheet; pass two routes each connection
    to a global label, stepping outward until it finds a coordinate that no pin
    and no other label already owns.  Doing this in one pass is what silently
    merges nets, because a stub can otherwise land on a symbol placed later.

    ``sheet_nodes`` are ``(sheet ...)`` children to drop into a band across the
    top of the page, and ``reserve_h`` is the height that band needs; the
    symbol flow starts below it.  Only the root of a hierarchy passes them.
    """
    S = sexpr.Sym

    lib_symbols = [S("lib_symbols")]
    seen_defs = set()
    for inst in order:
        if inst.part.key in seen_defs:
            continue
        seen_defs.add(inst.part.key)
        lib_symbols.append(defs[inst.part.key][1])

    # -- pass 1: placement ------------------------------------------------
    ref_lib = {}
    flag_h = _flag_band_height(flag_rails)
    layout, occupied, bottom_y, used, taken = _flow(
        order, columns, col_w, 50.0 + reserve_h, pin_cache, defs, net_of,
        left=_left_margin(widest))
    if taken != len(order):
        raise AssertionError("%s: flowed %d of %d instances"
                             % (title, taken, len(order)))
    page_w, page_h = _page_size(bottom_y, used, col_w, widest,
                                flag_h=flag_h, min_page_w=min_page_w)
    if max(page_w, page_h) > MAX_PAGE_MM:
        # A page over KiCad's ceiling is content it clips out of the plot while
        # returning 0 -- the D-040 defect.  Raising is the only honest answer:
        # the caller has to split the sheet or widen the grid.
        raise RuntimeError(
            "%s needs a %.0f x %.0f mm page; KiCad clips at %.0f mm and will "
            "plot only part of it" % (title, page_w, page_h, MAX_PAGE_MM))
    placements = [(entry[0].ref, entry[6]) for entry in layout]
    for entry in layout:
        ref_lib[entry[0].ref] = entry[1]

    # -- pass 2: symbols, labels, no-connects -----------------------------
    out = [S("kicad_sch"),
           [S("version"), SCH_VERSION],
           [S("generator"), "bdgen"],
           [S("generator_version"), "0.1"],
           [S("uuid"), sheet_uuid],
           [S("paper"), "User", page_w, page_h],
           [S("title_block"),
            [S("title"), title],
            [S("date"), datetime.date.today().isoformat()],
            [S("company"), "generated by bdgen"],
            [S("comment"), 1, subtitle or design.description]],
           lib_symbols]
    out.extend(sheet_nodes)

    labels = []
    label_at = {}                 # label coordinate -> net
    label_box = {}                # every cell a label's flag box covers
    claimed = {}                  # every coordinate a stub runs through -> net
    unrouted = []

    # Reserve the Reference and Value text of every symbol before routing any
    # stub, so a label cannot be placed on top of a caption.
    #
    # Both are centred above the symbol, and `Value` here is the instance's
    # display value -- on this design a human phrase like "expansion ESD:
    # EXP_IOA pairs 0-3", 32 characters and about 37 mm wide at a 1.27 mm
    # font. Centred, that reaches ~18 mm into the gutter on *both* sides,
    # which is exactly where the stub router puts labels. Nothing knew the
    # captions were there: measured, 131 label-on-caption overlaps.
    #
    # Done as a pre-pass over the whole sheet rather than inside the loop
    # below, because a caption must block labels belonging to symbols placed
    # after it as well as before it.
    for _inst, _lib, _x, _y, _span, _pp, _u, _n in layout:
        if _is_strip_unit(pin_cache[_inst.part.key]):
            for _text, _tx, _ty in _strip_captions(_inst, _x, _y):
                _c = int(len(str(_text or "")) * 1.160 / GRID) + 1
                for _dy in (-GRID, 0.0, GRID):
                    for _k in range(0, _c + 1):
                        label_box.setdefault((_snap(_tx + _k * GRID),
                                              _snap(_ty + _dy)), "#caption")
            continue
        _top = _snap(_y - _span / 2)
        for _text, _ty in ((_inst.ref, _snap(_top - 2.54)),
                           (_inst.display_value, _snap(_top - 5.08))):
            if not _text:
                continue
            _half = len(str(_text)) * 1.160 / 2.0
            _c = int(_half / GRID) + 1
            # One row either side as well: a label's flag box is 2.54 mm tall,
            # so it still lands on a caption from a row away. Reserving only
            # the caption's own row removed 8 overlaps out of 131.
            for _dy in (-GRID, 0.0, GRID):
                _row = _snap(_ty + _dy)
                for _k in range(-_c, _c + 1):
                    label_box.setdefault((_snap(_x + _k * GRID), _row),
                                         "#caption")

    used_power = set()
    handled = set()               # (ref, pin) drawn by the strip-run pass
    if STRIP_WIRES and COMPACT_PASSIVES:
        rows = {}
        for entry in layout:
            if _is_strip_unit(pin_cache[entry[0].part.key]):
                rows.setdefault(entry[3], []).append(entry)
        for row_y, members in rows.items():
            members.sort(key=lambda e: e[2])
            for side in (1, -1):              # 1: top pins (py > 0), -1: bottom
                seq = []
                for e in members:
                    inst_, _l, ex, ey, _s, pp, _u, _n = e
                    nums = [n for n, v in pp.items() if (v[1] > 0) == (side > 0)]
                    if len(nums) != 1:
                        seq.append(None)
                        continue
                    num = nums[0]
                    net = net_of.get(inst_.ref, {}).get(num)
                    seq.append((inst_, num, ex, _snap(ey - pp[num][1]), net))
                i = 0
                while i < len(seq):
                    j = i
                    while (seq[i] and seq[i][4] and j + 1 < len(seq)
                           and seq[j + 1] and seq[j + 1][4] == seq[i][4]
                           and abs(seq[j + 1][2] - seq[j][2] - STRIP_PITCH) < 0.01):
                        j += 1
                    if j > i:
                        run = seq[i:j + 1]
                        net = run[0][4]
                        dy = -side
                        bus_y = _snap(run[0][3] + dy * STUB)
                        for (ri, rn, rx, ry, _n) in run:
                            out.append(_wire(S, design, (rx, ry), (rx, bus_y),
                                             ri.ref, rn, "swire"))
                            handled.add((ri.ref, rn))
                            for k in range(1, int(round(STUB / GRID)) + 1):
                                claimed[(rx, _snap(ry + dy * k * GRID))] = net
                        x0, x1 = run[0][2], run[-1][2]
                        out.append(_wire(S, design, (x0, bus_y), (x1, bus_y),
                                         run[0][0].ref, run[0][1], "sbus"))
                        xx = x0
                        while xx <= x1 + 0.01:
                            claimed[(_snap(xx), bus_y)] = net
                            xx += GRID
                        for (ri, rn, rx, ry, _n) in run[1:-1]:
                            out.append([S("junction"), [S("at"), rx, bus_y],
                                        [S("diameter"), 0],
                                        [S("color"), 0, 0, 0, 0],
                                        [S("uuid"), _stable_uuid(design.name, ri.ref,
                                                                 rn, "junc")]])
                        # one label or power symbol for the run, at its left end
                        lx, ly = x0, _snap(bus_y + dy * 2 * GRID)
                        out.append(_wire(S, design, (x0, bus_y), (lx, ly),
                                         run[0][0].ref, run[0][1], "slead"))
                        node, _sym = _net_marker(S, design, net, lx, ly, 0, dy,
                                                 (run[0][0].ref, run[0][1]),
                                                 project_name, inst_path,
                                                 used_power)
                        (out if _sym else labels).append(node)
                        label_at[(lx, ly)] = net
                        for c in _label_cells(lx, ly, 0, dy):
                            label_box[c] = net
                    i = j + 1

    for inst, lib_id, x, y, span, pin_pos, unit, n_units in layout:
        label = inst.ref if n_units == 1 else "%s (%d/%d)" % (inst.ref, unit,
                                                              n_units)
        sym = [S("symbol"),
               [S("lib_id"), lib_id],
               [S("at"), x, y, 0],
               [S("unit"), unit],
               [S("exclude_from_sim"), S("no")],
               # A fiducial or a test pad is bare copper the fabricator draws,
               # not a part anybody buys.  ``no_bom`` has been declared on
               # those library entries since they were written and nothing
               # honoured it, so five artwork features sat in the exported BOM
               # with blank ordering codes, indistinguishable from five parts
               # nobody had chosen yet.
               [S("in_bom"),
                S("no" if inst.part.attributes.get("no_bom") else "yes")],
               [S("on_board"), S("yes")],
               [S("dnp"), S("yes" if inst.dnp else "no")],
               [S("uuid"), _stable_uuid(design.name, inst.ref, "sym", unit)],
               *(([_prop("Reference", inst.ref, *_strip_captions(inst, x, y)[0][1:],
                          justify="left"),
                   _prop("Value", inst.display_value,
                         *_strip_captions(inst, x, y)[1][1:], justify="left")])
                 if _is_strip_unit(pin_cache[inst.part.key]) else
                 [_prop("Reference", inst.ref, x, _snap(y - span / 2 - 2.54)),
                  _prop("Value", inst.display_value, x,
                        _snap(y - span / 2 - 5.08))]),
               _prop("Footprint", inst.footprint or inst.part.footprint or "",
                     x, y, hide=True),
               _prop("Datasheet", inst.part.datasheet or "", x, y, hide=True),
               _prop("MPN", inst.bom_mpn, x, y, hide=True),
               _prop("Manufacturer", inst.bom_manufacturer, x, y, hide=True),
               _prop("Description", inst.part.description, x, y, hide=True)]
        for num in sorted(pin_pos, key=natural_key):
            sym.append([S("pin"), num,
                        [S("uuid"), _stable_uuid(design.name, inst.ref, num)]])
        sym.append([S("instances"),
                    [S("project"), project_name,
                     [S("path"), inst_path,
                      [S("reference"), inst.ref], [S("unit"), unit]]]])
        out.append(sym)

        mine = net_of.get(inst.ref, {})
        nc_here = set()
        for num in sorted(pin_pos, key=natural_key):
            px, py, pangle = pin_pos[num]
            pin_x, pin_y = _snap(x + px), _snap(y - py)
            net_name = mine.get(num)
            if (inst.ref, num) in handled:
                continue

            if net_name is None:
                # Intentionally unconnected.  Stock symbols stack hidden pins,
                # so only one flag may sit on a coordinate, and never on one
                # that already carries a real connection.
                key = (pin_x, pin_y)
                if key in nc_here or key in label_at:
                    continue
                nc_here.add(key)
                out.append([S("no_connect"), [S("at"), pin_x, pin_y],
                            [S("uuid"), _stable_uuid(design.name, inst.ref,
                                                     num, "nc")]])
                continue

            dx, dy = _outward(pangle)
            lx, ly, hops, (dx, dy) = _route_stub(
                pin_x, pin_y, dx, dy, net_name, occupied, label_at, claimed,
                label_box)
            if lx is None:
                unrouted.append((inst.ref, num, net_name))
                continue
            if hops:
                out.append([
                    S("wire"),
                    [S("pts"), [S("xy"), pin_x, pin_y], [S("xy"), lx, ly]],
                    [S("stroke"), [S("width"), 0], [S("type"), S("default")]],
                    [S("uuid"), _stable_uuid(design.name, inst.ref, num,
                                             "wire")]])
            node, _sym = _net_marker(S, design, net_name, lx, ly, dx, dy,
                                     (inst.ref, num), project_name, inst_path,
                                     used_power)
            (out if _sym else labels).append(node)

    for _pn in sorted(used_power):
        _node = _stock_symbol_node("power", _pn)
        if _node is None:
            raise ValueError("POWER_SYMBOL_NETS: no power:%s symbol" % _pn)
        _node = list(_node)
        _node[1] = "power:" + _pn
        lib_symbols.append(_node)

    # -- pass 3: power flags, clear of every symbol -----------------------
    flag_node = _stock_symbol_node("power", "PWR_FLAG") if flag_rails else None
    if flag_node is not None:
        flag_node = list(flag_node)
        flag_node[1] = "power:PWR_FLAG"
        lib_symbols.append(flag_node)
        fy = _snap(bottom_y + 76.2)
        for i, rail_name in enumerate(flag_rails):
            px = _snap(_left_margin(widest) + (i % _FLAG_COLS) * _FLAG_PITCH)
            py = _snap(fy + (i // _FLAG_COLS) * 25.4)
            while ((px, py) in label_at or (px, py) in occupied
                   or (px, py) in claimed
                   or any(c in label_box for c in _label_cells(px, py, 1, 0))):
                py = _snap(py + GRID)
            label_at[(px, py)] = rail_name
            for c in _label_cells(px, py, 1, 0):
                label_box[c] = rail_name
            fref = "#FLG%03d" % i
            out.append([
                S("symbol"), [S("lib_id"), "power:PWR_FLAG"],
                [S("at"), px, py, 0], [S("unit"), 1],
                [S("exclude_from_sim"), S("no")],
                [S("in_bom"), S("no")], [S("on_board"), S("yes")],
                [S("dnp"), S("no")],
                [S("uuid"), _stable_uuid(design.name, fref)],
                _prop("Reference", fref, px, _snap(py - 3.81), hide=True),
                _prop("Value", "PWR_FLAG", px, _snap(py - 6.35)),
                [S("instances"),
                 [S("project"), project_name,
                  [S("path"), inst_path,
                   [S("reference"), fref], [S("unit"), 1]]]],
            ])
            labels.append([
                S("global_label"), rail_name,
                [S("shape"), S("bidirectional")],
                [S("at"), px, py, 0],
                [S("effects"), [S("font"), [S("size"), 1.27, 1.27]],
                 [S("justify"), S("left")]],
                [S("uuid"), _stable_uuid(design.name, fref, rail_name)],
                [S("property"), "Intersheetrefs", "${INTERSHEET_REFS}",
                 [S("at"), px, py, 0],
                 [S("effects"), [S("font"), [S("size"), 1.27, 1.27]],
                  [S("hide"), S("yes")]]],
            ])

    out.extend(labels)
    # `sheet_instances` belongs to the root of the hierarchy only.  Measured on
    # KiCad's own `complex_hierarchy` demo: the root carries
    # `(sheet_instances (path "/" (page "1")))` and the child files carry none
    # -- a child's page number lives on its `(sheet ...)` node up in the root,
    # not in the child file.
    if page:
        out.append([S("sheet_instances"),
                    [S("path"), "/", [S("page"), str(page)]]])
    out.append([S("embedded_fonts"), S("no")])
    if unrouted:
        # Better to fail loudly than to emit a schematic whose connectivity
        # quietly differs from the netlist.
        raise RuntimeError(
            "could not place %d label(s) without merging nets, first: %r"
            % (len(unrouted), unrouted[:3]))
    return out, ref_lib, (page_w, page_h), placements


# --------------------------------------------------------------------------
# Hierarchical (multi-sheet) schematic
# --------------------------------------------------------------------------
#
# D-040 recorded, plainly, what the flat emitter produces: one sheet, every
# symbol in reference-designator order, connectivity carried entirely by
# global labels.  Correct and complete, and unreadable -- 443 symbols on a
# 2.66 x 3.04 m page in the order C1, C2, C3, ..., with the FPGA's decoupling
# scattered across the whole drawing.
#
# The fix is a page per functional block.  Three things make it cheap:
#
# *   **No sheet pins are needed.**  Every connection is already a
#     `global_label`, and a global label in KiCad is global across the entire
#     hierarchy.  Child sheets therefore connect to each other, and to the
#     root, by label identity alone.  Adding hierarchical labels and sheet pins
#     would be a *second* connectivity mechanism layered on the first, and the
#     two would have to be kept in agreement forever.
# *   **The design declares the grouping, the emitter consumes it.**  Which
#     parts belong together is a fact about the circuit, not about KiCad;
#     `metadata["schematic_blocks"]` states it once, next to the wiring.
# *   **Only anchors are declared.**  329 of this design's 436 instances are
#     decoupling that already records who it serves (D-009,
#     `attributes["decouples"]`), so a cap follows its IC onto that IC's page
#     with nothing extra written down.
#
# What D-041 did not do was bound the *page*.  A block got exactly one page and
# the page grew to fit the block, so `soc` came out at 2019 x 1405 mm and
# `power` at 1593 x 1120.  Text on these sheets is a fixed 1.27 mm, so a page
# that big is a page nobody can read: the SoC page was 1:1590 text-to-page-width
# against A3's comfortable 1:331.  A page per block is the right *grouping* and
# the wrong *unit of paper*.
#
# So the page is capped at `PAGE_CAP_MM` and a block that needs more room
# becomes several sheets -- `power (1 of 9)` through `power (9 of 9)`, adjacent
# in page order.  The block is still the unit a reviewer reads; it is no longer
# the unit KiCad plots.  See DECISIONS D-042.

#: The page that catches every instance the declared blocks do not claim --
#: and the board-wide PWR_FLAGs, which serve no single block.
CATCH_ALL_BLOCK = "unassigned"

#: Contents-page geometry: the `(sheet ...)` boxes on the root that link to
#: every other page.
#:
#: Sized so that five columns fit inside `PAGE_CAP_MM` -- 50 + 4 * 76.2 + 63.5
#: plus a margin is 443.7 mm -- and so that the longest sheet name this design
#: produces, ``expansion_debug (1 of 2)`` at 24 characters, fits a box at
#: 2.032 mm text.  The boxes used to be 88.9 x 63.5 on a 114.3 x 88.9 pitch,
#: which is fine for twelve of them and 826 mm of band for the forty-odd this
#: change produces.
_SHEET_BOX = (63.5, 15.24)
_SHEET_PITCH = (76.2, 30.48)
_SHEET_COLS = 5
_SHEET_FONT = 2.032


def schematic_block_map(design) -> dict:
    """``{block name: [ref, ...]}`` -- every instance on exactly one page.

    Resolution order, most specific first:

    1.  a ref named directly in ``metadata["schematic_blocks"]``;
    2.  a support part whose ``attributes["decouples"]`` names an owner that
        landed on a page -- followed transitively, because a cap may serve a
        part that is itself support;
    3.  everything else, onto ``CATCH_ALL_BLOCK``.

    Raises rather than guessing when a declaration is wrong: an unknown ref is
    a typo, and a ref in two blocks is an unresolvable intent.  Silently
    dropping either is how a symbol goes missing from the drawing without any
    count changing -- exactly the failure mode D-040 was.

    Anchors come first within a block, in the order the design declared them,
    and the support parts follow in reference order.  The column flow then puts
    the ICs at the left of the page and their decoupling to the right of them,
    which is the whole point of grouping.
    """
    declared = design.metadata.get("schematic_blocks") or {}
    blocks = {name: [] for name in declared}
    assigned = {}

    for name, refs in declared.items():
        for ref in refs:
            if ref not in design.instances:
                raise ValueError(
                    "schematic_blocks[%r] names %r, which is not an instance "
                    "in %s" % (name, ref, design.name))
            if ref in assigned:
                raise ValueError(
                    "%s is declared in both schematic block %r and %r"
                    % (ref, assigned[ref], name))
            assigned[ref] = name

    for ref, inst in design.instances.items():
        if ref in assigned:
            continue
        owner = inst.attributes.get("decouples")
        seen = set()
        while owner and owner not in assigned and owner not in seen:
            seen.add(owner)
            up = design.instances.get(owner)
            owner = up.attributes.get("decouples") if up is not None else None
        if owner in assigned:
            assigned[ref] = assigned[owner]

    for name, refs in declared.items():
        blocks[name].extend(r for r in refs)
    for ref in sorted(design.instances, key=natural_key):
        name = assigned.get(ref)
        if name is None:
            blocks.setdefault(CATCH_ALL_BLOCK, []).append(ref)
        elif ref not in declared.get(name, ()):
            blocks[name].append(ref)

    # The board-wide power flags have no owner, so they need a page even when
    # every instance was claimed.
    if _undriven_rails(design):
        blocks.setdefault(CATCH_ALL_BLOCK, [])

    # Assert, do not hope.  A page count that matches and a symbol count that
    # does not is the exact shape of the bug this feature exists to prevent.
    total = sum(len(v) for v in blocks.values())
    if total != len(design.instances):
        raise AssertionError(
            "block map covers %d instances, design has %d"
            % (total, len(design.instances)))
    flat = [r for v in blocks.values() for r in v]
    if len(set(flat)) != len(flat):
        dupes = sorted({r for r in flat if flat.count(r) > 1})
        raise AssertionError("instances on more than one page: %r" % dupes[:8])
    return blocks


def _sheet_node(design, project_name, root_uuid, sheet_name, filename, index,
                page):
    """One ``(sheet ...)`` box on the root, linking to a child file.

    The field layout is copied from a sheet KiCad itself wrote (the stock
    ``complex_hierarchy`` demo), because this node is the one place the format
    could not be guessed: the child's **page number** lives here, in
    ``(instances (project ... (path "/<root uuid>" (page "N"))))``, keyed by
    the *parent* path -- not in the child file, and not in the root's own
    ``sheet_instances``.
    """
    S = sexpr.Sym
    w, h = _SHEET_BOX
    x = _snap(50.0 + (index % _SHEET_COLS) * _SHEET_PITCH[0])
    y = _snap(50.0 + (index // _SHEET_COLS) * _SHEET_PITCH[1])

    def eff(vertical):
        return [S("effects"),
                [S("font"), [S("size"), _SHEET_FONT, _SHEET_FONT]],
                [S("justify"), S("left"), S(vertical)]]

    return [
        S("sheet"),
        [S("at"), x, y], [S("size"), w, h],
        [S("exclude_from_sim"), S("no")],
        [S("in_bom"), S("yes")], [S("on_board"), S("yes")],
        [S("dnp"), S("no")],
        [S("stroke"), [S("width"), 0.1524], [S("type"), S("solid")]],
        [S("fill"), [S("color"), 0, 0, 0, 0.0]],
        [S("uuid"), _stable_uuid(design.name, "sheetnode", sheet_name)],
        [S("property"), "Sheetname", sheet_name,
         [S("at"), x, _snap(y - 1.27), 0], eff("bottom")],
        [S("property"), "Sheetfile", filename,
         [S("at"), x, _snap(y + h + 1.27), 0], eff("top")],
        [S("instances"),
         [S("project"), project_name,
          [S("path"), "/" + root_uuid, [S("page"), str(page)]]]],
    ]


def _slug(name: str) -> str:
    """A sheet name as a filename fragment: ``power (2 of 3)`` -> ``power-2of3``.

    Sheet *names* carry the spaces and brackets a reader wants; filenames do
    not, because they are referenced from the root's ``Sheetfile`` properties
    and end up in build scripts, archives and manufacturing packages.
    """
    out = re.sub(r"\s*\((\d+) of (\d+)\)$", r"-\1of\2", name)
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", out)


def schematic_sheets(design) -> list:
    """The pages of the hierarchy, in page order.

    ``[{name, file, block, index, of, instances, columns, flag_rails}, ...]``,
    **not** including the root, which carries no symbols.

    This is where a block becomes one or more sheets.  A block that fits a
    ``PAGE_CAP_MM`` page is one sheet named after itself; a block that does not
    becomes ``power (1 of 3)``, ``power (2 of 3)``, ``power (3 of 3)``, kept
    adjacent in page order so leafing through the document follows the
    circuit.  The split point is decided by :func:`_paginate` and falls on an
    instance boundary, never inside a multi-unit part.

    Separated out from the emitter so the sheet list -- names, count, page
    numbers, which instance is on which page -- can be inspected and tested
    without building forty s-expression trees.
    """
    blocks = schematic_block_map(design)
    if not blocks:
        raise ValueError("%s declares no schematic_blocks" % design.name)
    defs = _gather_symbol_defs(design)

    # One column pitch for the whole document, derived from the widest symbol
    # anywhere in the design rather than per page.  It costs nothing here --
    # `widest` is 61.0 mm for all but a handful of parts on this board -- and
    # it buys a uniform page width across every sheet, which is the difference
    # between a document a reader can scroll and one that jumps size per page.
    all_insts = sorted(design.instances.values(),
                       key=lambda i: natural_key(i.ref))
    pin_cache, widest = _pin_metrics(all_insts, defs)
    col_w = _snap(widest + 2 * GUTTER)

    flag_rails = sorted(_undriven_rails(design))
    flags_on = CATCH_ALL_BLOCK if CATCH_ALL_BLOCK in blocks else list(blocks)[0]
    flag_h = _flag_band_height(flag_rails)

    sheets = []
    for block, refs in blocks.items():
        insts = [design.instances[r] for r in refs]
        # The flag band is reserved on every page of the block that carries it
        # rather than only on the last one.  Reserving it only where it is used
        # makes the height cap depend on a split that has not happened yet;
        # reserving it throughout costs the `unassigned` block a couple of
        # symbols per page and is arithmetic anyone can follow.
        chunks = _paginate(insts, col_w, widest, pin_cache, defs,
                           extra_h=flag_h if block == flags_on else 0.0)
        for i, (chunk, columns) in enumerate(chunks, start=1):
            name = block if len(chunks) == 1 \
                else "%s (%d of %d)" % (block, i, len(chunks))
            sheets.append({
                "name": name,
                "file": "%s-%s.kicad_sch" % (design.name, _slug(name)),
                "block": block,
                "index": i,
                "of": len(chunks),
                "instances": [inst.ref for inst in chunk],
                "columns": columns,
                # The flags belong to the block, and the block's *last* page is
                # where there is room below the symbols for them.
                "flag_rails": (flag_rails if block == flags_on
                               and i == len(chunks) else []),
            })
    return sheets


def build_hierarchical_schematic(design, project_name: str = "") -> tuple:
    """Return ``([(filename, node), ...], {ref: lib_id})``, root first.

    The root is the **contents page**: nothing but a ``(sheet ...)`` box per
    page, in page order.  Every block lives on a child.

    D-041 put the first block on the root instead, on the grounds that
    ``kicad-cli sch export pdf`` always plots the root -- measured on KiCad's
    own ``complex_hierarchy`` demo, two sheet instances and three pages -- so a
    contents-only root would cost a page that is not a block and "page count
    equals block count" would stop being a checkable fact.  That argument is
    spent: once a block can span continuation sheets, page count does not equal
    block count anyway, and the fact worth checking became *page count equals
    sheet count*, which a contents page does not disturb.  What it buys is
    worth having at forty pages: an index that is a page rather than a band
    squeezed above the first block's symbols, and a root that is not forced to
    be whatever shape the first block happens to need -- which, since the first
    block starts with U1, would have been 420 x 1126.5 mm.
    """
    project_name = project_name or design.name
    sheets = schematic_sheets(design)
    defs = _gather_symbol_defs(design)
    net_of = _net_of(design)
    root_uuid = _stable_uuid(design.name, "sheet")

    all_insts = sorted(design.instances.values(),
                       key=lambda i: natural_key(i.ref))
    pin_cache, widest = _pin_metrics(all_insts, defs)
    col_w = _snap(widest + 2 * GUTTER)

    sheet_nodes = [
        _sheet_node(design, project_name, root_uuid, s["name"], s["file"], i,
                    i + 2)
        for i, s in enumerate(sheets)]
    rows = (len(sheets) + _SHEET_COLS - 1) // _SHEET_COLS
    reserve_h = rows * _SHEET_PITCH[1] + 25.4
    min_page_w = (50.0 + (min(len(sheets), _SHEET_COLS) - 1) * _SHEET_PITCH[0]
                  + _SHEET_BOX[0] + 25.4)

    out, ref_lib, placements = [], {}, []
    root_node, root_refs, _page, root_placed = _emit_sheet(
        design, [], defs, net_of, project_name,
        pin_cache=pin_cache, widest=widest, col_w=col_w, columns=1,
        sheet_uuid=root_uuid, inst_path="/" + root_uuid,
        title="%s -- contents" % design.name,
        subtitle="page 1 of %d: %d sheets" % (len(sheets) + 1, len(sheets)),
        sheet_nodes=sheet_nodes, reserve_h=reserve_h, min_page_w=min_page_w,
        page="1")
    ref_lib.update(root_refs)
    placements.extend(root_placed)
    out.append(("%s.kicad_sch" % design.name, root_node))

    for i, s in enumerate(sheets):
        insts = [design.instances[r] for r in s["instances"]]
        node, refs, _page, placed = _emit_sheet(
            design, insts, defs, net_of, project_name,
            pin_cache=pin_cache, widest=widest, col_w=col_w,
            columns=s["columns"],
            sheet_uuid=_stable_uuid(design.name, "sheetfile", s["name"]),
            inst_path="/%s/%s" % (root_uuid,
                                  _stable_uuid(design.name, "sheetnode",
                                               s["name"])),
            title="%s -- %s" % (design.name, s["name"]),
            subtitle="page %d of %d: %s" % (i + 2, len(sheets) + 1, s["name"]),
            flag_rails=s["flag_rails"],
            page="")
        ref_lib.update(refs)
        placements.extend(placed)
        out.append((s["file"], node))

    _assert_every_unit_drawn(design, pin_cache, placements)
    return out, ref_lib


def schematic_sheet_rows(design) -> list:
    """The ``sheets`` field of a ``.kicad_pro``: ``[[uuid, name], ...]``.

    KiCad keys a sheet's user-visible name off this list, so a hierarchy whose
    project file still says it has one sheet loses every page name in the GUI.
    """
    root = [[_stable_uuid(design.name, "sheet"), "Root"]]
    if not design.metadata.get("schematic_blocks"):
        return root
    return root + [[_stable_uuid(design.name, "sheetnode", s["name"]),
                    s["name"]] for s in schematic_sheets(design)]


def _label_cells(lx, ly, ddx, ddy):
    """Grid cells a global label's flag box covers.

    The box is 2.54 mm across the text -- two grid cells -- so it spans the
    anchor and one cell either side, perpendicular to the direction the label
    points. Measured from a rendered probe: a 1.27 mm-font label at y draws
    ink from y-1.27 to y+1.27.
    """
    if ddx:                       # horizontal label: box is tall
        return ((lx, _snap(ly - GRID)), (lx, ly), (lx, _snap(ly + GRID)))
    return ((_snap(lx - GRID), ly), (lx, ly), (_snap(lx + GRID), ly))


def _route_stub(pin_x, pin_y, dx, dy, net_name, occupied, label_at,
                claimed, label_box=None):
    label_box = label_box if label_box is not None else {}
    """Find a label coordinate for one pin, reserving the whole stub path.

    Returns ``(x, y, hops, direction)``, with ``x`` None when no conflict-free
    position exists inside the gutter.  Reserving the *path* and not just the
    endpoint is what stops a long stub from running straight through another
    symbol's pin and silently shorting two nets.
    """
    base = int(round(STUB / GRID))
    # Each symbol owns only its own half of the gutter it shares with the next
    # column, so a rightward stub and a leftward one can never meet.
    limit = max(1, int(round((GUTTER / 2 - STUB) / GRID)))

    # Straight out first.  Some stock symbols crowd several pins into one
    # corner, so fall back to the perpendicular directions rather than give up.
    perp = (-dy, dx)
    directions = [(dx, dy), perp, (-perp[0], -perp[1])]

    for ddx, ddy in directions:
        sx, sy = GRID * ddx, GRID * ddy
        for extra in range(0, limit):
            hops = base + extra
            lx = _snap(pin_x + sx * hops)
            ly = _snap(pin_y + sy * hops)
            # A label needs its whole drawn box clear of other labels, not
            # just its anchor cell -- and of *any* net, its own included.
            #
            # Tolerating a same-net label at the anchor is electrically
            # correct (two labels on one net cannot short anything, which is
            # why ERC and the netlist never complained) but it stacked them at
            # identical coordinates: measured, 10 `VDD_1V2_DDR` and 10 `GND`
            # labels on one point each on the SoC sheet.
            #
            # Testing only the anchor is not enough either. A global label's
            # flag box is **2.54 mm tall at a 1.27 mm font** -- measured off a
            # rendered probe, not assumed -- while this search steps by GRID,
            # 1.27 mm. So a label displaced perpendicular by one step landed
            # half-overlapping its neighbour: 36 such pairs on the SoC sheet
            # alone. Reserving the box makes the search skip to the next
            # position that actually clears.
            #
            # The same-net tolerance further down is right and stays: a stub
            # *crossing* a cell carrying its own net is harmless, because the
            # wire and the pin are the same node.
            if any(c in label_box for c in _label_cells(lx, ly, ddx, ddy)):
                continue
            if claimed.get((lx, ly), net_name) != net_name:
                continue
            path = [(_snap(pin_x + sx * i), _snap(pin_y + sy * i))
                    for i in range(1, hops + 1)]
            # running past a pin already on this net is harmless; past any
            # other pin is a short
            if any(occupied.get(pt, net_name) != net_name for pt in path):
                continue
            if any(claimed.get(pt, net_name) != net_name for pt in path):
                continue
            label_at[(lx, ly)] = net_name
            for c in _label_cells(lx, ly, ddx, ddy):
                label_box[c] = net_name
            for pt in path:
                claimed[pt] = net_name
            return lx, ly, hops, (ddx, ddy)
    return None, None, 0, (dx, dy)


def _undriven_rails(design) -> list:
    """Rail nets carrying no power_out pin, which therefore need a PWR_FLAG."""
    out = []
    for name, net in design.nets.items():
        if not (net.is_power or net.net_class == "power"
                or name in ("GND", "VSS", "AGND", "GNDA")):
            continue
        driven = False
        for c in net.connections:
            inst = design.instances.get(c.ref)
            if inst is None or not inst.part.has_pin(c.pin):
                continue
            if inst.part.pin(c.pin).type is PinType.POWER_OUT:
                driven = True
                break
        if not driven and net.connections:
            out.append(name)
    return out


def _stock_symbol_node(lib_name: str, symbol_name: str):
    """Copy a symbol definition (and its base, if derived) out of a stock lib."""
    try:
        sdir = ks.find_symbol_dir()
    except FileNotFoundError:
        return None
    path = os.path.join(sdir, lib_name + ".kicad_sym")
    if not os.path.isfile(path):
        return None
    root = ks._load_lib(path)
    by_name = {str(s[1]): s for s in sexpr.children(root, "symbol")
               if len(s) > 1}
    node = by_name.get(symbol_name)
    if node is None:
        return None
    # A derived symbol has no geometry of its own; flatten it onto its base so
    # the schematic is self-contained.
    if not any(sexpr.head(c) == "symbol" for c in node[1:]):
        parent = sexpr.value(node, "extends", 1)
        base = by_name.get(str(parent)) if parent else None
        if base is not None:
            merged = [c for c in node if sexpr.head(c) != "extends"]
            for c in base[2:]:
                if sexpr.head(c) == "symbol":
                    sub = list(c)
                    sub[1] = str(sub[1]).replace(str(parent), symbol_name)
                    merged.append(sub)
                elif sexpr.head(c) in ("pin_numbers", "pin_names"):
                    merged.append(c)
            node = merged
    return node


def write_schematic(design, path: str, project_name: str = "") -> str:
    """Write the schematic and return the path of its **root** sheet.

    Hierarchical when the design declares ``metadata["schematic_blocks"]``, in
    which case the child pages are written beside ``path`` under the names the
    root's ``Sheetfile`` properties refer to, and any child from an earlier run
    that this one did not write is swept; flat, exactly as before, when it does
    not.  Opting in by declaration keeps every existing design and caller on the
    path it was verified on.
    """
    out_dir = os.path.dirname(os.path.abspath(path))
    os.makedirs(out_dir, exist_ok=True)

    if design.metadata.get("schematic_blocks"):
        sheets, _ = build_hierarchical_schematic(design, project_name)
        written = set()
        for i, (fname, node) in enumerate(sheets):
            # The root keeps whatever name the caller asked for; the children
            # must keep theirs, because the root's `Sheetfile` properties name
            # them and KiCad resolves those relative to the root's directory.
            target = path if i == 0 else os.path.join(out_dir, fname)
            written.add(os.path.basename(target))
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(sexpr.dumps(node, indent=2) + "\n")
        # Sweep child sheets this run did not write.  The set of pages is no
        # longer fixed by the design -- pagination decides it, and a block that
        # loses a capacitor can go from `power (1 of 9)` to `power (1 of 8)`
        # and rename eight files.  Left behind, the old ones are orphans that
        # no root references, that KiCad will happily open on their own, and
        # that a manufacturing package would collect: a stale drawing that
        # looks exactly as authoritative as a current one.  Only files this
        # emitter's own naming can produce are touched.
        prefix = design.name + "-"
        for stale in os.listdir(out_dir):
            if (stale.startswith(prefix) and stale.endswith(".kicad_sch")
                    and stale not in written):
                os.remove(os.path.join(out_dir, stale))
        return path

    node, _ = build_schematic(design, project_name)
    text = sexpr.dumps(node, indent=2) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def write_lib_tables(out_dir: str) -> list:
    """Point the generated project at the installed stock libraries."""
    written = []
    try:
        sdir = ks.find_symbol_dir()
    except FileNotFoundError:
        return written
    root = os.path.dirname(sdir)                       # .../share/kicad
    fdir = os.path.join(root, "footprints")

    sym_rows = ["(sym_lib_table", "  (version 7)"]
    for f in sorted(os.listdir(sdir)):
        if f.endswith(".kicad_sym"):
            nm = f[: -len(".kicad_sym")]
            sym_rows.append(
                '  (lib (name "%s")(type "KiCad")(uri "%s")(options "")(descr ""))'
                % (nm, os.path.join(sdir, f).replace("\\", "/")))
    sym_rows.append('  (lib (name "bdgen")(type "KiCad")'
                    '(uri "${KIPRJMOD}/bdgen.kicad_sym")(options "")(descr ""))')
    sym_rows.append(")")
    p1 = os.path.join(out_dir, "sym-lib-table")
    with open(p1, "w", encoding="utf-8") as fh:
        fh.write(chr(10).join(sym_rows) + chr(10))
    written.append(p1)

    if os.path.isdir(fdir):
        fp_rows = ["(fp_lib_table", "  (version 7)"]
        # footprint libraries supplied under references/ alongside the
        # vendor symbols
        try:
            from bdgen.library import footprints as _fp
            for extra in _fp._extra_footprint_dirs():
                nm = os.path.basename(extra)[: -len(".pretty")]
                fp_rows.append(
                    '  (lib (name "%s")(type "KiCad")(uri "%s")(options "")'
                    '(descr "supplied under references/"))'
                    % (nm, extra.replace(chr(92), "/")))
        except Exception:
            pass
        for d in sorted(os.listdir(fdir)):
            if d.endswith(".pretty"):
                nm = d[: -len(".pretty")]
                fp_rows.append(
                    '  (lib (name "%s")(type "KiCad")(uri "%s")(options "")(descr ""))'
                    % (nm, os.path.join(fdir, d).replace("\\", "/")))
        fp_rows.append(")")
        p2 = os.path.join(out_dir, "fp-lib-table")
        with open(p2, "w", encoding="utf-8") as fh:
            fh.write(chr(10).join(fp_rows) + chr(10))
        written.append(p2)
    return written


def write_bdgen_symbol_lib(design, path: str) -> str:
    """Emit the generated symbols as a real .kicad_sym so KiCad can find them."""
    S = sexpr.Sym
    lib = [S("kicad_symbol_lib"), [S("version"), SCH_VERSION],
           [S("generator"), "bdgen"]]
    seen = set()
    for inst in design.instances.values():
        part = inst.part
        if part.key in seen:
            continue
        if part.attributes.get("kicad_symbol"):
            continue
        seen.add(part.key)
        node = list(_generated_symbol(part))
        node[1] = part.key
        lib.append(node)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(sexpr.dumps(lib, indent=2) + chr(10))
    return path


def write_project(design, path: str) -> str:
    """A minimal .kicad_pro so kicad-cli has project context."""
    import json
    pro = {
        "board": {"design_settings": {}},
        "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": os.path.basename(path), "version": 3},
        "net_settings": {
            "classes": [
                {"name": "Default", "clearance": 0.2, "track_width": 0.2,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25},
            ]
        },
        "sheets": schematic_sheet_rows(design),
        "text_variables": {},
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(pro, fh, indent=2)
    return path


# --------------------------------------------------------------------------
# Headless kicad-cli driver
# --------------------------------------------------------------------------

_CLI_SEARCH = [
    os.environ.get("KICAD_CLI", ""),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad"),
    r"C:\Program Files\KiCad",
    "/usr/bin", "/usr/local/bin",
    "/Applications/KiCad/KiCad.app/Contents/MacOS",
]


def find_cli() -> str:
    direct = os.environ.get("KICAD_CLI")
    if direct and os.path.isfile(direct):
        return direct
    import shutil
    found = shutil.which("kicad-cli")
    if found:
        return found
    exe = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
    for root in _CLI_SEARCH:
        if not root or not os.path.isdir(root):
            continue
        cand = os.path.join(root, exe)
        if os.path.isfile(cand):
            return cand
        cand = os.path.join(root, "bin", exe)
        if os.path.isfile(cand):
            return cand
        try:
            subs = sorted(os.listdir(root), reverse=True)
        except OSError:
            continue
        for sub in subs:
            cand = os.path.join(root, sub, "bin", exe)
            if os.path.isfile(cand):
                return cand
    raise FileNotFoundError("kicad-cli not found; set KICAD_CLI")


def find_python() -> str:
    """KiCad's own Python, the one that can ``import pcbnew``.

    Found beside ``kicad-cli`` rather than searched for separately, because
    the two ship in the same ``bin`` directory and a mismatched pair -- KiCad
    10's CLI against KiCad 7's ``pcbnew`` module -- is worse than not finding
    it at all.  ``KICAD_PYTHON`` overrides, the way ``KICAD_CLI`` does.

    Not the interpreter running bdgen: ``pcbnew`` is a compiled extension
    built against KiCad's own libraries and is not installable with pip.
    """
    direct = os.environ.get("KICAD_PYTHON")
    if direct and os.path.isfile(direct):
        return direct
    bindir = os.path.dirname(find_cli())
    exe = "python.exe" if os.name == "nt" else "python3"
    cand = os.path.join(bindir, exe)
    if os.path.isfile(cand):
        return cand
    if os.name != "nt":
        cand = os.path.join(bindir, "python")
        if os.path.isfile(cand):
            return cand
    raise FileNotFoundError(
        "KiCad's Python (the one with pcbnew) not found beside %s; set "
        "KICAD_PYTHON" % bindir)


def run_cli(*args, timeout: int = 300) -> dict:
    """Invoke kicad-cli and return {returncode, stdout, stderr, argv}."""
    cli = find_cli()
    argv = [cli] + [str(a) for a in args]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          timeout=timeout)
    return {"argv": argv, "returncode": proc.returncode,
            "stdout": proc.stdout, "stderr": proc.stderr}


def erc(sch_path: str, report_path: str = "", fmt: str = "json") -> dict:
    out = report_path or os.path.splitext(sch_path)[0] + ".erc.json"
    res = run_cli("sch", "erc", "--format", fmt, "--severity-all",
                  "--output", out, sch_path)
    res["report"] = out if os.path.isfile(out) else ""
    return res


def export_netlist(sch_path: str, out_path: str, fmt: str = "kicadsexpr") -> dict:
    return run_cli("sch", "export", "netlist", "--format", fmt,
                   "--output", out_path, sch_path)


def export_pdf(sch_path: str, out_path: str) -> dict:
    return run_cli("sch", "export", "pdf", "--output", out_path, sch_path)


def export_bom(sch_path: str, out_path: str) -> dict:
    return run_cli(
        "sch", "export", "bom", "--output", out_path,
        "--fields", "Reference,Value,Footprint,MPN,Manufacturer,${QUANTITY}",
        "--group-by", "Value,Footprint,MPN",
        sch_path)


def version() -> str:
    return run_cli("--version")["stdout"].strip()
