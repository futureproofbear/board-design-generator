"""Emit a ``.kicad_pcb`` from a bdgen design.

The board this produces is unrouted, but it is not empty: every footprint is
placed, every pad carries its net, the stackup is defined, and the net classes
hold the impedance-derived trace geometry.  That is the tedious, error-prone
part of starting a layout, and it is exactly the part a generator should do.

Routing is deliberately not attempted.

Pads bind to nets by matching the footprint's pad name to the part's pin
number.  That works because every part in the library has been checked to agree
with its footprint -- see the ``part-intake`` skill.  A mismatch is reported
rather than silently left unconnected.
"""
from __future__ import annotations

import datetime
import math
import os

from bdgen import sexpr
from bdgen.backends.kicad import (_stable_uuid, find_cli, run_cli,
                                  schematic_sheet_rows)
from bdgen.layout import geometry
from bdgen.library import footprints as fplib
from bdgen.model import design_fingerprint, natural_key

PCB_VERSION = 20241229

#: Board outline, in mm, measured from the supplied ALPHA15 STEP model -- see
#: DECISIONS D-010.  This is the fallback for a design that declares no
#: outline; a design with a requirements file should pass its own, and
#: ``pipeline.run(board=...)`` now honours it.
#:
#: Two earlier values, both wrong in instructive ways.  100 x 60 was invented,
#: and put the parts' 4677 mm2 of courtyard at 77% utilisation -- the top of
#: Cheng's entire 14-design benchmark range.  113 x 108 came from the
#: datasheet's "outside dimensions", which include the enclosure (the 27 mm of
#: height gives that away), leaving the board 14.6% larger in area than the real
#: PCB and quietly absorbing any density problem.
DEFAULT_OUTLINE_MM = (102.0, 99.0)

#: Where the board outline's top-left corner sits on the KiCad page, in mm.
#: The placer works in *board-relative* coordinates with the origin at this
#: corner, so anything handing it a placement has to add this offset --
#: ``bdgen.layout.pipeline.to_placement()`` does.  Getting this wrong is
#: invisible in the placer's own metrics, because a uniform translation leaves
#: wirelength and courtyard overlap untouched: it shows up only as KiCad
#: reporting most of the board hanging over the edge of its own outline.
BOARD_ORIGIN_MM = (25.0, 25.0)

#: KiCad's fixed layer ordinals.  Copper is 0 (front), 31 (back) and 1..30 for
#: inner layers; the technical layers sit above 31 at fixed numbers.
FRONT_CU, BACK_CU = 0, 31
TECH_LAYERS = [
    (32, "B.Adhes", "user", "B.Adhesive"), (33, "F.Adhes", "user", "F.Adhesive"),
    (34, "B.Paste", "user", ""), (35, "F.Paste", "user", ""),
    (36, "B.SilkS", "user", "B.Silkscreen"), (37, "F.SilkS", "user", "F.Silkscreen"),
    (38, "B.Mask", "user", ""), (39, "F.Mask", "user", ""),
    (40, "Dwgs.User", "user", "User.Drawings"), (41, "Cmts.User", "user", "User.Comments"),
    (42, "Eco1.User", "user", "User.Eco1"), (43, "Eco2.User", "user", "User.Eco2"),
    (44, "Edge.Cuts", "user", ""), (45, "Margin", "user", ""),
    (46, "B.CrtYd", "user", "B.Courtyard"), (47, "F.CrtYd", "user", "F.Courtyard"),
    (48, "B.Fab", "user", ""), (49, "F.Fab", "user", ""),
]


def copper_layers(stack) -> list:
    """(ordinal, name, type, user name) for each copper layer of a stackup."""
    cu = [l for l in stack.layers if l.kind in ("signal", "plane", "mixed")]
    out = []
    for i, layer in enumerate(cu):
        if i == 0:
            ordinal, name = FRONT_CU, "F.Cu"
        elif i == len(cu) - 1:
            ordinal, name = BACK_CU, "B.Cu"
        else:
            ordinal, name = i, "In%d.Cu" % i
        kind = "power" if layer.kind == "plane" else "signal"
        out.append((ordinal, name, kind, layer.name))
    return out


# --------------------------------------------------------------------------
# Footprints
# --------------------------------------------------------------------------

def courtyard_extent(name_or_mod) -> tuple:
    """``(width, height, cx, cy)`` of a footprint's courtyard, in mm.

    ``cx``/``cy`` are the courtyard centre relative to the footprint origin: a
    courtyard is not necessarily centred on it, and ignoring the offset places
    asymmetric parts off-centre so they overlap their neighbours.

    Delegates to :func:`bdgen.layout.geometry.load` so the emitter and the
    placer share one courtyard definition.  Accepts a ``Lib:Name`` string;
    a parsed node is still accepted for callers that already have one.
    """
    if isinstance(name_or_mod, str):
        k = geometry.load(name_or_mod).keepout
        return k.w, k.h, k.cx, k.cy
    # a parsed node was handed in: fall back on measuring it directly
    box = geometry._extent_on(name_or_mod, "CrtYd")
    if box.area <= 0.0:
        return 5.0, 5.0, 0.0, 0.0
    return box.w, box.h, box.cx, box.cy


class _ShelfPacker:
    """Left-to-right, top-to-bottom packing that respects courtyards.

    Not a floorplan -- that is the placement stage.  This only guarantees that
    nothing physically overlaps, so the board opens in pcbnew without hundreds
    of spurious clearance and short violations hiding the real ones.
    """

    def __init__(self, x0, y0, width, gap=1.5):
        self.x0, self.y0, self.width, self.gap = x0, y0, width, gap
        self.x, self.y, self.row_h = x0, y0, 0.0

    def place(self, w, h, ox=0.0, oy=0.0):
        """Position the footprint *origin* so its courtyard lands in the slot."""
        if self.x + w > self.x0 + self.width and self.x > self.x0:
            self.x = self.x0
            self.y += self.row_h + self.gap
            self.row_h = 0.0
        cx, cy = self.x + w / 2.0, self.y + h / 2.0
        self.x += w + self.gap
        self.row_h = max(self.row_h, h)
        return cx - ox, cy - oy


def _load_footprint(name: str):
    """Parse a ``.kicad_mod`` by ``Lib:Name``, or None.

    Thin alias over :func:`bdgen.layout.geometry.load_node`, which caches the
    parse.  On this design 359 instances share 29 footprints, so re-reading per
    instance parsed the same files twelve times over.
    """
    return geometry.load_node(name)


def _strip(node, tags) -> list:
    """A copy of a list node with the named direct children removed."""
    return [c for c in node
            if not (isinstance(c, list) and sexpr.head(c) in tags)]


def _place_footprint(mod, lib_id, ref, value, x, y, rotation, design_name,
                     pad_nets, net_codes, solid_pads=(), side="top"):
    """Turn a parsed .kicad_mod into a board footprint at a position.

    ``side`` is ``"top"`` or ``"bottom"``; a bottom-side footprint is mirrored
    in local y with its rotation negated, the flip
    :func:`bdgen.layout.geometry.transform` applies when the router reserves
    that part's pads.
    """
    S = sexpr.Sym
    flip = str(side) == "bottom"
    if flip:
        # Negate *before* folding into the pads: `_rotate_pad` writes each
        # pad's absolute orientation, and on the back that orientation is
        # the mirrored one.
        rotation = -float(rotation or 0.0)
    out = [S("footprint"), lib_id]
    # a module carries its own version/generator/layer headers; the board
    # supplies placement instead
    for child in mod[2:]:
        if not isinstance(child, list):
            continue
        tag = sexpr.head(child)
        if tag in ("version", "generator", "generator_version", "at",
                   "property", "uuid", "descr", "tags", "path"):
            continue
        if tag == "pad":
            pad = _rotate_pad(child, rotation)
            if flip:
                pad = _flip_node(pad)
            out.append(_bind_pad(pad, ref, pad_nets, net_codes, design_name,
                                 solid_pads))
            continue
        out.append(_flip_node(child) if flip else child)

    layer = sexpr.value(mod, "layer", 1, "F.Cu")
    if flip:
        layer = _flip_layer(str(layer))
    # A flat offset for every part, and it survived being challenged.
    #
    # The obvious objection is that 3 mm from a 1.0 x 0.5 mm 0402 throws the
    # designator well outside its own part and into a neighbour. True, and the
    # correction -- place it just clear of the part's own courtyard -- was
    # implemented and measured **worse**, because on a board this dense the
    # ring immediately around a part is not emptier than the space 3 mm out:
    #
    #     placement          1.0 mm   0.8 mm   0.7 mm     (overlapping pairs)
    #     fixed 3.0 mm          159       95       66
    #     courtyard-relative    168      100       65
    #
    # Font height is the whole effect and placement is noise. Same placement
    # and routes in every cell, text the only variable; counts are measured
    # from the board file because KiCad caps `silk_overlap` at 199.
    dy = -SILK_FIXED_OFFSET_MM
    head = [
        [S("layer"), str(layer)],
        [S("uuid"), _stable_uuid(design_name, ref, "fp")],
        [S("at"), round(x, 4), round(y, 4)] + ([rotation] if rotation else []),
        _prop("Reference", ref, 0, round(dy, 3), layer, hide=False),
        _prop("Value", value, 0, round(-dy, 3), layer, hide=True),
        _prop("Footprint", lib_id, 0, 0, layer, hide=True),
    ]
    return out[:2] + head + out[2:]


#: Silkscreen reference height, at PCBWay's stated floor.
#:
#: Their rule file: `(constraint text_height (min 0.8mm))` with
#: `text_thickness (min 0.15mm)`. 0.8 is as small as this board may legally
#: go, and it is the only lever that moved silkscreen congestion -- 458
#: references at 1.0 mm gave 159 overlapping pairs with 227 of them (50%)
#: colliding; at 0.8 mm that is 95 pairs and 149 (33%).
#:
#: 0.7 mm would reach 66 pairs and is **not** taken: it is below the
#: fabricator's minimum, which means legibility becomes their DFM problem and
#: silently their decision.
SILK_TEXT_MM = 0.8

#: `(rule "Pad to Silkscreen") (constraint silk_clearance (min 0.15mm))`.
SILK_CLEARANCE_MM = 0.15

#: Distance from the footprint origin to its reference designator.
SILK_FIXED_OFFSET_MM = 3.0


def _prop(name, value, dx, dy, layer, hide):
    S = sexpr.Sym
    eff = [S("effects"), [S("font"),
                          [S("size"), SILK_TEXT_MM, SILK_TEXT_MM],
                          [S("thickness"), 0.15]]]
    if hide:
        eff.append([S("hide"), S("yes")])
    if str(layer) != "F.Cu":
        # Text on the back is seen through the board, so it must be written
        # mirrored or it reads backwards on the physical part.  KiCad checks
        # this (`nonmirrored_text_on_back_layer`) and reported 136 of them
        # the first time a footprint was emitted on the back (D-088).
        eff.append([S("justify"), S("mirror")])
    return [S("property"), name, str(value),
            [S("at"), dx, dy, 0],
            [S("layer"), "F.SilkS" if str(layer) == "F.Cu" else "B.SilkS"],
            [S("uuid"), _stable_uuid(name, value, str(dx), str(dy))],
            eff]


#: Layer pairs swapped when a footprint is flipped.  Copper, mask, paste,
#: silkscreen, courtyard, fabrication and adhesive -- every technical layer
#: KiCad gives a side to.
_SIDE_SWAP = ("Cu", "Mask", "Paste", "SilkS", "CrtYd", "Fab", "Adhes")


def _flip_layer(name: str) -> str:
    """``F.SilkS`` -> ``B.SilkS`` and back; anything sideless is unchanged."""
    for suffix in _SIDE_SWAP:
        if name == "F." + suffix:
            return "B." + suffix
        if name == "B." + suffix:
            return "F." + suffix
    return name


def _flip_node(node):
    """One footprint child, mirrored to the other side of the board.

    Mirror in local **y**, negate any angle, swap the layer names -- which is
    what :func:`bdgen.layout.geometry.transform` does to the pad position the
    router reserves, and the two have to agree or the copper is not where the
    grid said it was.
    """
    if not isinstance(node, list):
        return node
    tag = sexpr.head(node)
    out = []
    for i, c in enumerate(node):
        if isinstance(c, list):
            h = sexpr.head(c)
            if h in ("at", "start", "end", "center", "mid", "xy", "offset"):
                vals = list(c)
                if len(vals) > 2:
                    vals[2] = -float(vals[2])          # y
                if h == "at" and len(vals) > 3:
                    vals[3] = -float(vals[3])          # angle
                out.append(vals)
            elif h in ("layer", "layers"):
                out.append([c[0]] + [_flip_layer(str(v)) for v in c[1:]])
            elif h == "effects":
                # toggle the mirror flag: text carried to the other side of
                # the board reads backwards unless it is mirrored too
                kids = [k for k in c[1:]
                        if not (isinstance(k, list)
                                and sexpr.head(k) == "justify")]
                just = [k for k in c[1:] if isinstance(k, list)
                        and sexpr.head(k) == "justify"]
                words = [str(w) for j in just for w in j[1:]]
                if "mirror" in words:
                    words = [w for w in words if w != "mirror"]
                else:
                    words.append("mirror")
                node2 = [c[0]] + [_flip_node(k) for k in kids]
                if words:
                    node2.append([sexpr.Sym("justify")]
                                 + [sexpr.Sym(w) for w in words])
                out.append(node2)
            elif h == "pts":
                out.append(_flip_node(c))
            else:
                out.append(_flip_node(c))
        else:
            out.append(c)
    # a bare `(xy x y)` inside `pts` is handled by the branch above; a
    # primitive list keeps its head untouched
    if tag == "pts":
        return out
    return out


def _rotate_pad(pad, rotation: float):
    """Fold the footprint's rotation into each pad's own orientation.

    In the KiCad board format a pad's ``(at x y angle)`` third field is the
    pad's **absolute** orientation, not an offset from its footprint: when
    pcbnew rotates a footprint it rewrites every pad's angle. Pad *positions*
    are footprint-local and get rotated by the reader; pad *shapes* are not.

    Omitting this leaves a rotated footprint with correctly-moved pads that are
    still drawn in their original orientation. Square pads survive it, so the
    error is invisible on a BGA and on chip passives -- and 0 and 180 degrees
    survive it too, because a half turn leaves both extents unchanged. Every
    quarter turn of a non-square pad collides with its neighbour: on this board
    a test grid with all parts 40 mm apart, where no cross-component
    interaction is possible at all, went from 0 DRC violations at 0 and 180
    degrees to 611 and 612 at 90 and 270.

    It stayed hidden because nothing had ever emitted a rotation -- the staging
    layout places everything at 0 -- so the first real placement was also the
    first test of this path.
    """
    if not rotation:
        return pad
    at = sexpr.child(pad, "at")
    if at is None:
        return pad
    S = sexpr.Sym
    own = 0.0
    if len(at) > 3:
        try:
            own = float(at[3])
        except (TypeError, ValueError):
            own = 0.0
    angle = (own + float(rotation)) % 360.0
    new_at = [S("at"), at[1], at[2]] + ([round(angle, 4)] if angle else [])
    return [c if not (isinstance(c, list) and sexpr.head(c) == "at") else new_at
            for c in pad]


def _drop_smd_drill(pad):
    """Remove any ``drill`` node from a pad emitted as ``smd``.

    An SMD pad has no hole, so a drill node on one cannot mean anything -- this
    can only ever discard geometry that was never real.

    It is not hypothetical.  ``Oscillator:Oscillator_SMD_Abracon_ABLNO``, a
    stock KiCad footprint, declares all four of its pads with
    ``(drill (offset 0 -1.25))``: an offset with **no diameter**, on an SMD pad.
    Copied through to the board, KiCad's DRC evaluates it as real geometry
    1.25 mm from the pad centre. On the monolithic board that phantom hole
    lands inside a ``CLKI_EXT`` track and is reported twice at severity error
    -- ``shorting_items`` and ``solder_mask_bridge`` -- against ``Y1`` pad 4.
    There is no copper short: the nearest ``CLKI_EXT`` copper of any kind is
    2.315 mm away, and the pad is 1.5 x 2.5 mm, so no orientation of it can
    reach. Removing the node takes the board from 73 violations to 71 with both
    of those gone and nothing else moving. See DECISIONS D-036.

    Forcing the pad's own angle back also makes the symptom disappear, because
    the offset is expressed in the pad's rotated frame -- it swings the phantom
    hole somewhere harmless while writing a wrong pad orientation. That is not
    the fix; :func:`_rotate_pad` is correct and stays as it is.
    """
    if (len(pad) > 2 and str(pad[2]) == "smd"
            and sexpr.child(pad, "drill") is not None):
        return _strip(pad, ("drill",))
    return pad


def _solid_heatsink(pad):
    """A thermal via is connected solid, never thermally relieved.

    ``(zone_connect 2)`` is KiCad's "solid".  A pad carrying
    ``(property pad_prop_heatsink)`` exists to conduct heat into the copper
    around it, and a thermal relief -- four narrow spokes across a gap -- is
    the opposite of that.  Its annular ring cannot even hold the spokes:
    ``WQFN-24-1EP_..._ThermalVias`` gives U35 nine 0.5 mm vias on a 0.2 mm
    drill, a 0.15 mm ring, and a relief spoke as wide as the ``power`` net
    class simply does not fit twice.

    Measured: with the plane pours in and this correction absent, KiCad
    reported **25 ``starved_thermal`` errors**, every one of them U35 pad 25
    on ``L2_GND1`` at "min spoke count 2; actual 1".  The stock footprint
    already declares ``(zone_connect 2)`` on the two exposed pads it shares
    the name with and omits it on the vias, so this is completing what the
    library started rather than overriding it.  A pad that states its own
    ``zone_connect`` keeps it.

    Before pours existed this node changed nothing at all -- zone connection
    is only consulted when a zone is filled -- so it cannot disturb any
    earlier measurement.
    """
    S = sexpr.Sym
    if sexpr.child(pad, "zone_connect") is not None:
        return pad
    for c in pad:
        if (isinstance(c, list) and sexpr.head(c) == "property"
                and len(c) > 1 and str(c[1]) == "pad_prop_heatsink"):
            return list(pad) + [[S("zone_connect"), 2]]
    return pad


def _bind_pad(pad, ref, pad_nets, net_codes, design_name, solid_pads=()):
    """Attach the right net to a pad, by pad name.

    ``solid_pads`` names pads that must take a solid zone connection rather
    than a thermal relief -- see
    :func:`bdgen.layout.pour.solid_connect_pads`.
    """
    S = sexpr.Sym
    if len(pad) < 2:
        return pad
    number = str(pad[1])
    net = pad_nets.get(number)
    pad = _solid_heatsink(_drop_smd_drill(pad))
    if number in solid_pads and sexpr.child(pad, "zone_connect") is None:
        pad = list(pad) + [[S("zone_connect"), 2]]
    out = _strip(pad, ("net", "uuid"))
    if net is not None:
        out = list(out) + [[S("net"), net_codes[net], net]]
    return list(out) + [[S("uuid"), _stable_uuid(design_name, ref, number,
                                                 "pad")]]


# --------------------------------------------------------------------------
# Board
# --------------------------------------------------------------------------

#: How a free-standing mounting hole is put on the board.
#:
#: ``edge_cuts`` draws each hole as a closed circle on ``Edge.Cuts``, which is
#: how a fabricator is told to make an unplated hole and how KiCad models a
#: board cutout.  Nothing is added to the netlist and nothing is added to the
#: DRC: measured on this board, four holes and four chamfers leave the count
#: at exactly the 18 pre-existing ``copper_edge_clearance`` violations and
#: ``schematic_parity: 0``.  That is why it is the default.
#:
#: ``footprint`` places ``MountingHole:MountingHole_3.2mm_M3``, whose single
#: ``np_thru_hole`` pad carries no net.  Richer, and worth choosing
#: deliberately: it gives the hole a real courtyard, so KiCad checks the
#: standoff clearance itself instead of taking the placer's word for it.  On
#: this board that is not hypothetical -- it turns up two
#: ``courtyards_overlap`` violations, the same two locked SMA connectors
#: ``layout.keepout`` flags against MH1 and MH3, found independently.
#:
#: A footprint with no matching schematic symbol was expected to cost
#: ``schematic_parity``, and the reason for checking rather than assuming is
#: that it does not: ``kicad-cli pcb drc --schematic-parity`` reports 0 for
#: both styles.  Parity here compares nets, not the footprint set.  So the
#: default is about keeping the *violation* count unmoved, not about parity.
HOLE_STYLES = ("edge_cuts", "footprint")

#: Library footprint used by ``hole_style="footprint"`` for an M3 clearance
#: hole.  Read through :func:`bdgen.layout.geometry.load_node` like every
#: other footprint, so the drill comes from the same file the fabricator sees.
M3_HOLE_FOOTPRINT = "MountingHole:MountingHole_3.2mm_M3"


def build_pcb(design, stack, placement=None, outline_mm=DEFAULT_OUTLINE_MM,
              chamfer_mm: float = 0.0, mounting_holes=(),
              hole_style: str = "edge_cuts", keepout_boxes=(),
              routes=None, stamped_at=None, pour=None) -> tuple:
    """Return ``(board s-expression, report)``.

    ``placement`` maps ``ref -> (x, y, rotation)``.  Anything not named is laid
    out on a coarse grid outside the board outline, so it is visible and
    movable rather than stacked at the origin.

    ``chamfer_mm`` cuts all four corners at 45 degrees; 0 leaves them square,
    which is what every caller got before this existed.

    ``mounting_holes`` is a sequence of mappings with ``x_mm``, ``y_mm``,
    ``drill_mm`` and optionally ``name`` -- what
    :meth:`bdgen.layout.mechanical.Mechanical.hole_specs` produces.
    ``stamped_at`` pins the provenance timestamp; see :func:`provenance`.

    ``keepout_boxes`` is ``(name, x0, y0, x1, y1)`` tuples drawn on
    ``Dwgs.User`` as documentation, which is where
    :meth:`bdgen.layout.mechanical.Mechanical.outline_boxes` sends the shield
    cans: a can is a real object a human has to fit, and a board file that
    does not show it will get one placed on top of a capacitor.

    ``pour`` controls the copper plane pours.  ``None`` -- the default --
    pours every layer whose :class:`bdgen.stackup.Layer` declares a ``pour``
    net, with :class:`bdgen.layout.pour.PourOptions` defaults; pass a
    ``PourOptions`` to use the board's own escape-derived geometry (see
    ``examples/alpha15/alpha15_stackup.py:pour_options``), or ``False`` to emit no
    zones at all.  A stackup declaring no pour net gets nothing either way,
    so a design that has not been taught about planes keeps its exact
    previous output.

    The zones this emits are **not filled**: KiCad computes plane fill, and
    reproducing its clearance resolution here would be a second, competing
    implementation.  Call :func:`fill_zones` afterwards -- or
    :func:`write_pcb` with ``fill=True``, which is the default -- and see that
    function for the measurement behind the choice.

    **All of these are board-relative millimetres**, the frame the placer
    works in, and ``BOARD_ORIGIN_MM`` is added here.  Passing page
    coordinates instead is the mistake described on that constant: a uniform
    offset changes nothing any placement metric can see, and shows up only as
    KiCad reporting the board hanging off its own outline.
    """
    S = sexpr.Sym
    placement = dict(placement or {})
    report = {"placed": 0, "missing_footprint": [], "unbound_pads": [],
              "nets": 0}

    # -- nets ------------------------------------------------------------
    named = sorted((n for n in design.nets if design.nets[n].connections),
                   key=natural_key)
    net_codes = {"": 0}
    for i, name in enumerate(named, start=1):
        net_codes[name] = i
    report["nets"] = len(named)

    # ref -> {pin number: net name}
    pad_nets = {}
    for net in design.nets.values():
        for c in net.connections:
            pad_nets.setdefault(c.ref, {})[c.pin] = net.name

    # -- layers ----------------------------------------------------------
    cu = copper_layers(stack)
    layers = [S("layers")]
    for ordinal, name, kind, user in cu:
        row = [ordinal, name, S(kind)]
        if user and user != name:
            row.append(user)
        layers.append(row)
    for ordinal, name, kind, user in TECH_LAYERS:
        row = [ordinal, name, S(kind)]
        if user:
            row.append(user)
        layers.append(row)

    board = [
        S("kicad_pcb"),
        [S("version"), PCB_VERSION],
        [S("generator"), "bdgen"],
        [S("generator_version"), "0.1"],
        [S("general"),
         [S("thickness"), stack.finished_thickness_mm],
         [S("legacy_teardrops"), S("no")]],
        [S("paper"), "A3"],
        layers,
        _setup(stack, cu),
    ]

    for name in [""] + named:
        board.append([S("net"), net_codes[name], name])

    # -- board outline ---------------------------------------------------
    # One code path for square and chamfered corners: `outline_points` returns
    # four points or eight, and the loop closes whatever it is handed.  The
    # geometry lives in `bdgen.layout.mechanical` rather than here because the
    # placer has to be able to ask the same question -- how much of the corner
    # is missing -- and the emitter should not be the only thing that knows
    # the shape of the board.
    w, h = outline_mm
    ox, oy = BOARD_ORIGIN_MM
    from bdgen.layout.mechanical import outline_points
    corners = outline_points(w, h, chamfer_mm, origin=(ox, oy))
    report["outline_segments"] = len(corners)
    report["chamfer_mm"] = chamfer_mm
    for i in range(len(corners)):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % len(corners)]
        board.append([
            S("gr_line"), [S("start"), round(x1, 4), round(y1, 4)],
            [S("end"), round(x2, 4), round(y2, 4)],
            [S("stroke"), [S("width"), 0.1], [S("type"), S("default")]],
            [S("layer"), "Edge.Cuts"],
            [S("uuid"), _stable_uuid(design.name, "edge", str(i))]])

    # -- mounting holes and documented keepouts --------------------------
    if hole_style not in HOLE_STYLES:
        raise ValueError("hole_style must be one of %s, got %r"
                         % (", ".join(HOLE_STYLES), hole_style))
    report["mounting_holes"] = 0
    for n, hole in enumerate(mounting_holes or ()):
        name = hole.get("name") or "MH%d" % (n + 1)
        hx = ox + float(hole["x_mm"])
        hy = oy + float(hole["y_mm"])
        drill = float(hole.get("drill_mm", 3.2))
        if hole_style == "edge_cuts":
            board.append([
                S("gr_circle"),
                [S("center"), round(hx, 4), round(hy, 4)],
                [S("end"), round(hx + 0.5 * drill, 4), round(hy, 4)],
                [S("stroke"), [S("width"), 0.05], [S("type"), S("default")]],
                [S("fill"), S("no")],
                [S("layer"), "Edge.Cuts"],
                [S("uuid"), _stable_uuid(design.name, "hole", name)]])
        else:
            mod = _load_footprint(M3_HOLE_FOOTPRINT)
            if mod is None:
                report["missing_footprint"].append((name, M3_HOLE_FOOTPRINT))
                continue
            board.append(_place_footprint(
                mod, M3_HOLE_FOOTPRINT, name, "%.1f mm" % drill, hx, hy, 0,
                design.name, {}, net_codes))
        report["mounting_holes"] += 1

    for name, kx0, ky0, kx1, ky1 in keepout_boxes or ():
        board.append([
            S("gr_rect"),
            [S("start"), round(ox + kx0, 4), round(oy + ky0, 4)],
            [S("end"), round(ox + kx1, 4), round(oy + ky1, 4)],
            [S("stroke"), [S("width"), 0.1], [S("type"), S("dash")]],
            [S("fill"), S("no")],
            [S("layer"), "Dwgs.User"],
            [S("uuid"), _stable_uuid(design.name, "keepout", name)]])

    # -- pads a plane cannot relieve --------------------------------------
    # Computed before the footprints, because it is a pad property and the
    # pads are written below.  The pour geometry itself is planned after the
    # copper, where the zones are emitted.
    solid_pads = {}
    if pour is not False:
        from bdgen.layout import pour as _pour_mod
        solid_pads = _pour_mod.solid_connect_pads(
            stack, design, placement or {},
            pour if pour is not None else _pour_mod.PourOptions(),
            placement_origin_mm=BOARD_ORIGIN_MM)
        report["pour_solid_pads"] = sum(len(v) for v in solid_pads.values())

    # -- footprints ------------------------------------------------------
    # Unplaced parts go to a staging area beside the board, packed by
    # courtyard so nothing overlaps.  Largest first, so the big packages get
    # a clean row rather than straddling several.
    packer = _ShelfPacker(ox + w + 15.0, oy, 260.0)
    unplaced = [i for i in design.instances.values()
                if i.ref not in placement]
    sizes = {}
    for inst in unplaced:
        lib_id = inst.footprint or inst.part.footprint
        sizes[inst.ref] = (courtyard_extent(lib_id)
                           if _load_footprint(lib_id) is not None
                           else (5.0, 5.0, 0.0, 0.0))
    staged = {}
    for inst in sorted(unplaced,
                       key=lambda i: -(sizes[i.ref][0] * sizes[i.ref][1])):
        cw, ch, ox_, oy_ = sizes[inst.ref]
        cx, cy = packer.place(cw, ch, ox_, oy_)
        staged[inst.ref] = (cx, cy, 0)

    for inst in sorted(design.instances.values(),
                       key=lambda i: natural_key(i.ref)):
        lib_id = inst.footprint or inst.part.footprint
        mod = _load_footprint(lib_id)
        if mod is None:
            report["missing_footprint"].append((inst.ref, lib_id))
            continue
        # A placement is (x, y, rotation) or (x, y, rotation, side);
        # the staging layout and hand-built dicts still supply three.
        _pl = placement.get(inst.ref) or staged[inst.ref]
        x, y, rot = _pl[0], _pl[1], _pl[2]
        _side = _pl[3] if len(_pl) > 3 else "top"

        mine = pad_nets.get(inst.ref, {})
        pads = {str(p[1]) for p in sexpr.walk(mod)
                if sexpr.head(p) == "pad" and len(p) > 1}
        for pin in mine:
            if pin not in pads:
                report["unbound_pads"].append((inst.ref, pin))

        board.append(_place_footprint(mod, lib_id, inst.ref,
                                      inst.display_value, x, y, rot,
                                      design.name, mine, net_codes,
                                      solid_pads.get(inst.ref, {}),
                                      side=_side))
        report["placed"] += 1

    # -- copper ------------------------------------------------------------
    if routes is not None:
        board.extend(_route_nodes(routes, cu, net_codes, report))

    # -- plane pours -------------------------------------------------------
    if pour is not False:
        board.extend(_pour_nodes(design, stack, placement, outline_mm,
                                 chamfer_mm, cu, net_codes, pour, report,
                                 routes=routes))

    # -- provenance --------------------------------------------------------
    # Last, because the stamp records the copper counts and they are not known
    # until the routes have been turned into nodes.  Inserted rather than
    # appended: the title block belongs after `paper` and the properties after
    # `setup`, which is where KiCad's own writer puts them (verified by
    # round-tripping a stamped board through pcbnew), so a bdgen-written board
    # and a pcbnew-rewritten one differ as little as possible.
    stamp = provenance(design, report, placement=placement, routes=routes,
                       stamped_at=stamped_at)
    report["provenance"] = stamp
    title, props = _stamp_nodes(stamp)
    after_setup = 1 + max(i for i, c in enumerate(board)
                          if isinstance(c, list) and sexpr.head(c) == "setup")
    board[after_setup:after_setup] = props
    after_paper = 1 + max(i for i, c in enumerate(board)
                          if isinstance(c, list) and sexpr.head(c) == "paper")
    board.insert(after_paper, title)

    return board, report


def _route_nodes(routes, cu, net_codes, report) -> list:
    """``segment`` and ``via`` records for a :class:`RouteResult`.

    Until this existed the emitter wrote footprints, nets, stackup and outline
    and nothing else, so the router's entire output went nowhere: there was no
    way to DRC a route, and "the placement is only credibly good if it emits to
    a board that passes DRC" applied doubly to the routing. A track that is not
    in the file has not been checked by anything.

    Coordinates arrive board-relative, the frame the placer works in, and get
    ``BOARD_ORIGIN_MM`` added here -- the same transform the footprints take a
    few lines above. Getting that wrong would put copper a clean 25 mm from the
    pads it is supposed to join, which DRC would report as several hundred
    unconnected items rather than as an offset.
    """
    S = sexpr.Sym
    ox, oy = BOARD_ORIGIN_MM
    by_name = {user: name for _o, name, _k, user in cu}
    by_short = {name: name for _o, name, _k, _u in cu}

    def layer_of(want: str) -> str:
        """Map a stackup layer name to its KiCad name.

        The router names layers the way the stackup does -- "L1 TOP" -- and
        KiCad wants "F.Cu". Both spellings are accepted so a caller that
        already speaks KiCad is not forced to translate back.
        """
        if want in by_short:
            return want
        if want in by_name:
            return by_name[want]
        report.setdefault("unknown_route_layers", [])
        if want not in report["unknown_route_layers"]:
            report["unknown_route_layers"].append(want)
        return "F.Cu"

    out = []
    dropped = 0
    for seg in getattr(routes, "segments", ()):
        code = net_codes.get(seg.net)
        if code is None:
            dropped += 1
            continue
        out.append([
            S("segment"),
            [S("start"), round(seg.x0 + ox, 6), round(seg.y0 + oy, 6)],
            [S("end"), round(seg.x1 + ox, 6), round(seg.y1 + oy, 6)],
            [S("width"), seg.width_mm],
            [S("layer"), layer_of(seg.layer)],
            [S("net"), code]])

    for via in getattr(routes, "vias", ()):
        code = net_codes.get(via.net)
        if code is None:
            dropped += 1
            continue
        node = [S("via")]
        # KiCad's via type is a bare token after `via`: `(via blind ...)`.
        # Without it a via whose `layers` are F.Cu-In2.Cu is still a THROUGH
        # via to KiCad -- the layer pair only says where it connects -- so the
        # barrel exists on every layer and shorts whatever the router legally
        # put under it on L8 and L10.  First blind-via board: 147
        # `shorting_items`, 100 `hole_clearance`, from vias the router had
        # modelled correctly and the file described as something else (D-081).
        fl, tl = layer_of(via.from_layer), layer_of(via.to_layer)
        if {fl, tl} != {"F.Cu", "B.Cu"}:
            node.append(S("blind"))
        node += [
            [S("at"), round(via.x + ox, 6), round(via.y + oy, 6)],
            [S("size"), via.pad_mm],
            [S("drill"), via.drill_mm],
            [S("layers"), fl, tl],
            [S("net"), code]]
        out.append(node)

    report["segments"] = len(getattr(routes, "segments", ()))
    report["vias"] = len(getattr(routes, "vias", ()))
    report["routed_nets"] = len(getattr(routes, "routed_nets", ()))
    report["failed_nets"] = len(getattr(routes, "failed_nets", ()))
    # A dropped item means copper for a net the board does not have -- always a
    # bug, never a rounding issue, so it is counted rather than ignored.
    if dropped:
        report["dropped_copper"] = dropped
    return out


# --------------------------------------------------------------------------
# Plane pours
# --------------------------------------------------------------------------

#: Hatch pitch on a zone outline.  Display only -- it is how pcbnew draws the
#: border, and has nothing to do with the fill.
_ZONE_HATCH_MM = 0.5


def _pts_node(points, ox, oy) -> list:
    S = sexpr.Sym
    pts = [S("pts")]
    for x, y in points:
        pts.append([S("xy"), round(x + ox, 6), round(y + oy, 6)])
    return pts


def _unreachable_islands(plan, routes, report) -> set:
    """Island zones of a split plane that no via of their net can reach.

    A split power plane is emitted as a base plane plus one *island* zone per
    region belonging to another net. An island with no via of its own net
    inside it fills with copper connected to nothing -- an antenna, and what
    KiCad's `isolated_copper` reports. KiCad's own island removal cannot help:
    it deletes disconnected areas *within* a zone's fill, and here the whole
    zone is the disconnected area.

    So the zone is not emitted at all. This is only decidable once the vias
    exist, which is why it happens at emit time rather than in `pour.plan()`
    -- the pour is planned before anything is routed.

    Returns the set of `id()`s to skip, and records the count. Pads are not
    considered: these are inner plane layers, and a pad on an outer layer
    reaches them only through a via, which is the thing being counted.
    """
    if routes is None:
        return set()
    by_net = {}
    for v in getattr(routes, "vias", ()):
        by_net.setdefault(v.net, []).append((v.x, v.y))

    islands = [z for z in plan.zones if z.role == "island"]
    if not islands:
        return set()

    def box(z):
        xs = [p[0] for p in z.points]
        ys = [p[1] for p in z.points]
        return min(xs), max(xs), min(ys), max(ys)

    boxes = [box(z) for z in islands]

    # Adjacent islands of one net on one layer merge into a single fill, so
    # reachability is a property of the *merged region*, not of a cell of the
    # nearest-pad partition. Testing each island alone dropped 602 of them and
    # moved 70-85% of some rails' plane area to whichever net owns that
    # layer's base plane -- the copper was not floating, the test was.
    #
    # Union-find over islands whose boxes touch, then one via test per
    # component. `eps` is half the split gap: cells of the partition abut
    # exactly, and floating point makes "exactly" unreliable.
    eps = 0.25
    parent = list(range(len(islands)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        a, b = find(i), find(j)
        if a != b:
            parent[b] = a

    bucket = {}
    for i, z in enumerate(islands):
        bucket.setdefault((z.layer, z.net), []).append(i)
    for group in bucket.values():
        for a_i in range(len(group)):
            i = group[a_i]
            x0, x1, y0, y1 = boxes[i]
            for b_i in range(a_i + 1, len(group)):
                j = group[b_i]
                u0, u1, v0, v1 = boxes[j]
                if (x0 - eps <= u1 and u0 - eps <= x1
                        and y0 - eps <= v1 and v0 - eps <= y1):
                    union(i, j)

    comp = {}
    for i, z in enumerate(islands):
        comp.setdefault(find(i), []).append(i)

    skip = set()
    dropped_comps = 0
    for members in comp.values():
        z0 = islands[members[0]]
        vias = by_net.get(z0.net, ())
        reached = False
        for i in members:
            x0, x1, y0, y1 = boxes[i]
            if any(x0 - eps <= vx <= x1 + eps and y0 - eps <= vy <= y1 + eps
                   for vx, vy in vias):
                reached = True
                break
        if not reached:
            dropped_comps += 1
            for i in members:
                skip.add(id(islands[i]))
    if skip:
        report["pour_islands_unreachable"] = len(skip)
        report["pour_island_regions_unreachable"] = dropped_comps
    return skip


def _pour_nodes(design, stack, placement, outline_mm, chamfer_mm, cu,
                net_codes, opts, report, routes=None) -> list:
    """``zone`` records for the pours a stackup declares.

    The zones come out **unfilled**, and that is deliberate rather than a
    half-measure: see :func:`fill_zones` for the two approaches measured and
    why KiCad computes the fill.  What this function is responsible for is the
    part a fabricator cannot recover -- which net, which layer, which
    boundary, and the clearance and thermal geometry the fill must respect.

    ``connect_pads`` is written with no connection type, which is KiCad's
    "thermal relief" -- a pad joined to the plane by spokes rather than
    flooded solid.  The clearance inside it is the *zone's* clearance to
    everything of another net, which is KiCad's slightly surprising placement
    of that field and not a pad-only number.
    """
    from bdgen.layout import pour as pour_mod

    S = sexpr.Sym
    ox, oy = BOARD_ORIGIN_MM
    if opts is None:
        opts = pour_mod.PourOptions()
    # The placement dict is in *page* coordinates -- `pipeline.to_placement`
    # has already added BOARD_ORIGIN_MM, and the footprint loop above takes
    # it unchanged -- while the outline and everything in `pour` is
    # board-relative.  Hand the frame over explicitly rather than hoping.
    plan = pour_mod.plan(stack, design, placement or {}, outline_mm, opts,
                         chamfer_mm=chamfer_mm,
                         placement_origin_mm=BOARD_ORIGIN_MM)

    by_user = {user: name for _o, name, _k, user in cu}
    copper_names = [name for _o, name, _k, _u in cu]

    # Every zone on a layer gets a *distinct* priority, and that is a file
    # format requirement rather than a fill decision.  KiCad's DRC reports
    # `zones_intersect` -- "intersecting zones must have distinct priorities"
    # -- for any two zones on a layer whose outlines touch, **including two
    # zones of the same net**: the split islands are adjacent rectangles, and
    # emitting them all at one priority produced 275 of these errors on the
    # first filled board.  Same-net zones merge when filled regardless of
    # priority, so numbering them costs nothing; the base plane keeps 0 so
    # every island still outranks it.
    ranks = {}
    out = []
    emitted = 0
    unreachable = _unreachable_islands(plan, routes, report)
    for z in plan.zones:
        if id(z) in unreachable:
            continue
        layer = by_user.get(z.layer)
        code = net_codes.get(z.net)
        if layer is None or code is None:
            # A pour for a layer or net the board does not have is always a
            # declaration bug, never a rounding one, so it is reported.
            report.setdefault("dropped_pours", []).append((z.layer, z.net))
            continue
        node = [
            S("zone"),
            [S("net"), code],
            [S("net_name"), z.net],
            [S("layer"), layer],
            [S("uuid"), _stable_uuid(design.name, "pour", z.layer, z.net,
                                     z.role, str(z.points[0]))],
            [S("name"), "%s %s %s" % (z.layer, z.net, z.role)],
            [S("hatch"), S("edge"), _ZONE_HATCH_MM],
        ]
        if z.role != "plane":
            ranks[z.layer] = ranks.get(z.layer, 0) + 1
            node.append([S("priority"), ranks[z.layer]])
        node += [
            [S("connect_pads"), [S("clearance"), opts.clearance_mm
                                 if z.role != "island"
                                 else opts.split_gap_mm]],
            [S("min_thickness"), opts.min_thickness_mm],
            [S("filled_areas_thickness"), S("no")],
            [S("fill"),
             [S("thermal_gap"), opts.thermal_gap_mm],
             [S("thermal_bridge_width"), opts.thermal_bridge_mm],
             [S("island_removal_mode"), opts.island_removal]],
            [S("polygon"), _pts_node(z.points, ox, oy)],
        ]
        out.append(node)
        emitted += 1

    for k in plan.keepouts:
        node = [
            S("zone"),
            [S("net"), 0],
            [S("net_name"), ""],
            [S("layers")] + copper_names,
            [S("uuid"), _stable_uuid(design.name, "pour_keepout", k.ref)],
            [S("name"), "no-pour around %s" % k.ref],
            [S("hatch"), S("edge"), _ZONE_HATCH_MM],
            [S("connect_pads"), [S("clearance"), 0]],
            [S("min_thickness"), opts.min_thickness_mm],
            # Copper pour only.  Tracks, vias, pads and footprints stay
            # allowed on purpose: the point is to keep *flood* copper out of a
            # fiducial's mask window, and a keepout that also forbade the
            # fiducial's own pad, or copper the router legitimately placed
            # before this existed, would turn one guarantee into a pile of new
            # DRC findings.
            [S("keepout"),
             [S("tracks"), S("allowed")], [S("vias"), S("allowed")],
             [S("pads"), S("allowed")],
             [S("copperpour"), S("not_allowed")],
             [S("footprints"), S("allowed")]],
            [S("placement"), [S("enabled"), S("no")], [S("sheetname"), ""]],
            [S("fill"),
             [S("thermal_gap"), opts.thermal_gap_mm],
             [S("thermal_bridge_width"), opts.thermal_bridge_mm]],
            [S("polygon"), _pts_node(k.points, ox, oy)],
        ]
        out.append(node)

    report["pour_zones"] = emitted
    report["pour_keepouts"] = len(plan.keepouts)
    report["pour"] = plan.summary()
    return out


def _setup(stack, cu) -> list:
    """Board setup: physical stackup and the manufacturing constraints."""
    S = sexpr.Sym
    layers = [S("stackup")]
    for ordinal, name, _kind, user in cu:
        src = next((l for l in stack.layers if l.name == user), None)
        layers.append([
            S("layer"), name,
            [S("type"), "copper"],
            [S("thickness"), (src.copper_um / 1000.0) if src else 0.035]])
        if src and src.dielectric_mm:
            layers.append([
                S("layer"), "dielectric %d" % (len(layers) // 2),
                [S("type"), "core" if src.dielectric_mm >= 0.15 else "prepreg"],
                [S("thickness"), src.dielectric_mm],
                [S("material"), "FR4"],
                [S("epsilon_r"), src.dk],
                [S("loss_tangent"), 0.02]])
    layers.append([S("copper_finish"), "ENIG"])
    layers.append([S("dielectric_constraints"), S("yes")])

    return [S("setup"), layers,
            [S("pad_to_mask_clearance"), 0.05],
            [S("allow_soldermask_bridges_in_footprints"), S("no")]]


# --------------------------------------------------------------------------
# Provenance
# --------------------------------------------------------------------------
#
# Why a board file has to say what it is
# --------------------------------------
# DECISIONS D-035 finding 1: ``out/alpha15-polarfire-fcvg784/*.kicad_pcb``
# existed, was 1.6 MB, and reported **0 DRC violations** while containing zero
# copper -- no segments, no vias, 499 unconnected pins.  The zero was true and
# meaningless, because an unrouted board trivially passes DRC.  It went
# unnoticed for days precisely because it looked like the best DRC result on
# the project.  RETROSPECTIVE.md records the same shape one level up: a tool
# surface that never called the placer, so ``check()`` ran clean against an
# empty context.
#
# The common factor is an artefact that cannot be interrogated.  A `.kicad_pcb`
# says what is on the board but nothing about how it got there, so "footprints
# only" and "placed and routed" are indistinguishable without counting nodes,
# and "written from today's design" and "written from the design as it stood
# three weeks ago" are indistinguishable full stop.  Stamping fixes both: the
# emitter writes down what it did, and `inspect_pcb` reads it back.
#
# Where the stamp goes, and why there and not somewhere tidier
# ------------------------------------------------------------
# KiCad's board parser is token-driven and rejects top-level nodes it does not
# recognise -- hard, not with a warning.  Measured against KiCad 10.0.5:
#
#     (bdgen_provenance (stage "routed"))
#       -> Failed to load board: Unknown token 'bdgen_provenance', line 10.
#
# So a bespoke node is not an option however tidy it looks.  Two places in the
# format do take arbitrary text, and both were checked by writing a board,
# running ``kicad-cli pcb drc`` over it, and then loading and re-saving it
# through KiCad's own ``pcbnew`` Python module -- a genuine round trip, which
# is the only thing that proves KiCad keeps what it read rather than merely
# tolerating it:
#
#   * ``(property "key" "value")`` at board level -- parses, and comes back out
#     of the round trip intact (re-emitted after ``setup``, key-sorted).  These
#     are the board's text variables: arbitrary keys, arbitrary lengths, no
#     fixed slot count.  **This is the machine-readable record**, and what
#     `read_stamp` parses.
#   * ``(title_block ... (comment N "..."))`` -- parses, and all nine comment
#     slots survive the round trip verbatim.  Comments 1-4 are printed in the
#     page frame by the default drawing sheet, so this is **the human-readable
#     record**: someone who opens the board, or looks at a plotted fab drawing,
#     reads "FOOTPRINTS ONLY -- no copper" without running a tool.  Confirmed
#     by plotting -- ``kicad-cli pcb export svg --page-size-mode 0`` puts all
#     four comment strings in the output.
#
# Both are written.  They are not redundant: the properties are the data, the
# title block is the warning, and the failure being defended against is one
# where a person looked at an artefact and drew the wrong conclusion from it.
#
# The ``.kicad_pro`` was considered and rejected as the primary home.  It is
# JSON and trivially writable, but it is a *sibling* file: a board mailed to a
# fabricator, or copied out of ``out/``, leaves it behind, and the whole point
# is that the artefact answers for itself.

#: Board-property namespace.  Keyed rather than free text so `read_stamp` does
#: not have to parse prose, and prefixed so a stamp is distinguishable from
#: whatever text variables a human has added in pcbnew.
STAMP_PREFIX = "bdgen."

#: The three states a board coming out of this emitter can be in.  These are
#: not a quality judgement -- an unrouted board is a legitimate intermediate,
#: and `build_pcb` has never routed anything by itself -- they are a statement
#: of which stages actually ran, which is the fact D-035 needed and could not
#: get.
STAGE_UNPLACED = "unplaced"          # no placement supplied: staging shelf
STAGE_PLACED = "placed"              # placed, router never called
STAGE_ROUTED = "placed+routed"       # placed, and copper is on the board


def provenance(design, report, placement=None, routes=None,
               stamped_at=None) -> dict:
    """What the emitter did, as ``{key: string}`` ready to stamp.

    Every value is a string: these become KiCad text variables, which are
    strings, and a reader that has to guess whether ``0`` means the number or
    the absence of a number is back where it started.

    ``stamped_at`` overrides the timestamp.  It exists because a timestamp is
    the one thing here that makes two runs of the same design differ byte for
    byte, and ``_stable_uuid`` shows this codebase cares about that: pass a
    fixed value to get a reproducible file.  UTC, because the question the
    stamp answers ("is this older than that?") is not answerable from a local
    time with no offset on it.
    """
    now = stamped_at or datetime.datetime.now(datetime.timezone.utc)
    if isinstance(now, datetime.datetime):
        now = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    segments = int(report.get("segments", 0))
    vias = int(report.get("vias", 0))
    if not placement:
        stage = STAGE_UNPLACED
    elif segments or vias:
        stage = STAGE_ROUTED
    else:
        stage = STAGE_PLACED

    # The router having been *called* and the router having *produced*
    # something are different facts, and collapsing them is how "0 violations"
    # became reassuring.  `routes is None` means no caller ever asked for
    # copper -- which is the emitter's documented default, and was also exactly
    # what produced the D-035 artefact.
    if routes is None:
        routing = "not attempted"
    else:
        routing = "%d of %d nets" % (int(report.get("routed_nets", 0)),
                                     int(report.get("nets", 0)))

    return {
        "design": design.name,
        "fingerprint": design_fingerprint(design),
        "stage": stage,
        "copper": "segments=%d vias=%d" % (segments, vias),
        # Recorded on the board itself, because "the planes are poured" was
        # assumed by three different modules and true in none of them.
        "pour": ("none declared" if not int(report.get("pour_zones", 0))
                 else "%d zone(s) on %s"
                      % (int(report.get("pour_zones", 0)),
                         ", ".join(sorted(
                             (report.get("pour") or {}).get("layers", {})))
                      or "?")),
        "routing": routing,
        "footprints": "%d of %d placed" % (int(report.get("placed", 0)),
                                           len(design.instances)),
        "nets": str(int(report.get("nets", 0))),
        "emitted": now,
    }


def _stamp_nodes(stamp) -> tuple:
    """``(title_block node, [property nodes])`` for a provenance mapping."""
    S = sexpr.Sym

    props = [[S("property"), STAMP_PREFIX + k, v]
             for k, v in sorted(stamp.items())]

    # Comment 1 is the headline because comments 1-4 are what the default
    # drawing sheet prints; the loud spelling is deliberate, since the whole
    # failure was a board nobody looked at twice.  `rev` carries the design
    # fingerprint: a fingerprint *is* the revision of the design's content, and
    # it is the field KiCad shows next to the title.
    unrouted = stamp["stage"] != STAGE_ROUTED
    headline = ("FOOTPRINTS ONLY -- no copper on this board"
                if unrouted else "routed -- " + stamp["copper"])
    title = [
        S("title_block"),
        [S("title"), stamp["design"]],
        [S("date"), stamp["emitted"][:10]],
        [S("rev"), stamp["fingerprint"]],
        [S("comment"), 1, "bdgen: " + headline],
        [S("comment"), 2, "bdgen stage: %s, %s" % (stamp["stage"],
                                                   stamp["copper"])],
        [S("comment"), 3, "bdgen routing: %s; footprints: %s"
                          % (stamp["routing"], stamp["footprints"])],
        [S("comment"), 4, "bdgen emitted: %s from design %s"
                          % (stamp["emitted"], stamp["fingerprint"])],
    ]
    return title, props


def read_stamp(pcb_path: str) -> dict:
    """The bdgen provenance in a board file, unprefixed, or ``{}``.

    Empty means the file was written by something that does not stamp -- an
    older bdgen, or pcbnew -- not that the board is fine.  A caller must tell
    those apart; see :class:`bdgen.rules.provenance.BoardStamped`.
    """
    return inspect_pcb(pcb_path)["stamp"]


def inspect_pcb(pcb_path: str) -> dict:
    """What a board file actually contains, and what it claims about itself.

    Returns the stamp *and* independently counted copper, because the stamp is
    a claim made at emit time and the nodes are the evidence.  They come apart
    honestly -- a human routing in pcbnew adds copper the stamp knows nothing
    about -- and a checker that trusts one and never looks at the other is the
    same mistake as trusting a DRC count without asking what was checked.

    Only the top level is scanned.  Copper, footprints and the net table are
    all direct children of ``kicad_pcb``; walking a 1.6 MB board in full to
    count them would cost seconds for no extra information.

    ``segments`` counts ``arc`` as well as ``segment``: a curved track is
    copper, and a reader that only counted straight ones would call a
    hand-routed board unrouted.

    ``zones`` counts copper pours and ``filled_zones`` those that actually
    hold fill geometry, because those two facts are the ones that came apart
    on this board: an unfilled zone reads as a plane in every viewer and plots
    **nothing**.  ``plane_layers`` is what the board's own layer table calls a
    plane (KiCad type ``power``) and ``bare_planes`` is the subset carrying no
    fill -- the comparison nothing in the project was making while six of ten
    layers were empty copper.  ``rule_areas`` are keepouts, counted separately
    because a keepout is a zone that is *supposed* to hold no copper.

    ``net_table`` is the size of the top-level net table, and is **not** a
    count of the nets on the board.  KiCad 10 re-saves boards in a newer format
    (20260206) that has no net table at all -- names live on the pads and
    tracks instead -- so a board that has been through pcbnew reads 0 here
    while carrying every net it started with.  ``version`` is returned
    alongside so a caller can tell the two apart; the honest count of nets is
    the one in the stamp, recorded by the emitter that knew.
    """
    with open(pcb_path, encoding="utf-8") as fh:
        board = sexpr.parse_one(fh.read())

    out = {"path": pcb_path, "stamp": {}, "segments": 0, "vias": 0,
           "footprints": 0, "net_table": 0, "version": "",
           "zones": 0, "filled_zones": 0, "rule_areas": 0,
           "plane_layers": [], "poured_layers": [], "bare_planes": [],
           "unfilled_zone_layers": [], "poured_nets": [],
           "poured_nets_without_via": []}
    canonical = {}
    filled_on, declared_on = set(), set()
    #: net *code* -> name, and the codes vias carry.  Both are needed to
    #: answer the question D-046 found nothing was asking: is anything
    #: actually drilled into this pour?  A zone joined to no via of its own
    #: net is copper connected to nothing, and it reads as a finished plane
    #: in every viewer and every Gerber.
    net_names, zone_nets, via_nets = {}, set(), set()
    for child in board:
        if not isinstance(child, list) or not child:
            continue
        tag = sexpr.head(child)
        if tag == "layers":
            for row in child[1:]:
                if not isinstance(row, list) or len(row) < 3:
                    continue
                name, kind = str(row[1]), str(row[2])
                user = str(row[3]) if len(row) > 3 else name
                if kind in ("signal", "power", "mixed", "jumper"):
                    canonical[name] = user
                    if kind == "power":
                        out["plane_layers"].append(user)
        elif tag == "zone":
            # Counted separately because "a zone exists" and "the zone holds
            # copper" are the two facts that came apart on this board: six
            # plane layers were declared and every plane Gerber held zero
            # region fills.  A caller comparing `zones` against
            # `filled_zones` sees that directly.
            if sexpr.child(child, "keepout") is not None:
                out["rule_areas"] += 1
            else:
                out["zones"] += 1
                on = str(sexpr.value(child, "layer", 1, ""))
                declared_on.add(on)
                zn = str(sexpr.value(child, "net_name", 1, ""))
                if zn:
                    zone_nets.add(zn)
                if any(isinstance(c, list)
                       and sexpr.head(c) in ("filled_polygon",
                                             "fill_segments")
                       for c in child):
                    out["filled_zones"] += 1
                    filled_on.add(on)
        elif tag == "property" and len(child) > 2:
            key = str(child[1])
            if key.startswith(STAMP_PREFIX):
                out["stamp"][key[len(STAMP_PREFIX):]] = str(child[2])
        elif tag in ("segment", "arc"):
            out["segments"] += 1
        elif tag == "via":
            out["vias"] += 1
            code = sexpr.value(child, "net", 1, None)
            if code is not None:
                via_nets.add(str(code))
        elif tag == "footprint":
            out["footprints"] += 1
        elif tag == "version" and len(child) > 1:
            out["version"] = str(child[1])
        elif tag == "net" and len(child) > 1 and str(child[1]) != "0":
            out["net_table"] += 1     # net 0 is KiCad's unconnected pseudo-net
            if len(child) > 2:
                net_names[str(child[1])] = str(child[2])

    out["poured_layers"] = sorted(canonical.get(n, n) for n in filled_on)
    out["unfilled_zone_layers"] = sorted(
        canonical.get(n, n) for n in (declared_on - filled_on))
    poured = set(out["poured_layers"])
    out["bare_planes"] = [n for n in out["plane_layers"] if n not in poured]
    out["poured_nets"] = sorted(zone_nets)
    drilled = {net_names.get(c, "") for c in via_nets}
    # Only answerable while the board still has a net table: a KiCad 10
    # re-save drops it, and reporting "no via" from an absent mapping would
    # be worse than reporting nothing.  See the `net_table` note above.
    if net_names:
        out["poured_nets_without_via"] = [n for n in out["poured_nets"]
                                          if n not in drilled]
    return out


# --------------------------------------------------------------------------
# Zone fill
# --------------------------------------------------------------------------

#: The helper run by KiCad's own Python; see :func:`fill_zones`.
_ZONEFILL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "kicad_zonefill.py")


def _drop_floating_fill(board) -> dict:
    """Delete filled copper no via or through-hole pad of its net can reach.

    This is what KiCad's ``island_removal_mode`` does, applied where KiCad
    cannot: its filler removes disconnected areas *within* one zone's fill,
    and a split power plane is emitted as one zone per region of a nearest-pad
    partition, so a region that fills into copper touching nothing is a whole
    zone and survives.

    Connectivity is judged on the **merged region**, never on one polygon or
    one zone. A zone's fill is a list of polygons that abut, and adjacent
    same-net zones merge when filled, so both finer tests answer a question
    the geometry does not ask. Measured on the ALPHA15, same board, three
    granularities:

    ==========================  =================  ====================
    test                        flagged            true floating copper
    ==========================  =================  ====================
    per island zone             602 zones          11 399 mm2 "removed"
    per filled polygon          1424 of 1594       --
    **per merged region**       **16 of 74**       **53 mm2**
    ==========================  =================  ====================

    The first of those was implemented and reverted (D-064): it took
    ``isolated_copper`` from 41 to 7 by deleting copper that was connected,
    and the space it freed was flooded by whichever net owns that layer's base
    plane -- so three rails lost 79-86% of their plane area and the total
    barely moved. A count going down is not evidence.

    The area removed is reported for the same reason.
    """
    import collections

    # A net is keyed by the text of its (net ...) field: KiCad 9 writes the net code there, KiCad 10's pcbnew
    # writes the net name. Either is consistent within one file, which is all this needs; int() of a name failed
    # on every board saved by pcbnew 10 (e.g. after a Freerouting session import).
    def key(node):
        return str(node[1])

    vias = collections.defaultdict(list)
    for c in board:
        if not isinstance(c, list):
            continue
        if sexpr.head(c) == "via":
            at, n = sexpr.child(c, "at"), sexpr.child(c, "net")
            if at and n:
                vias[key(n)].append((float(at[1]), float(at[2])))
        elif sexpr.head(c) == "footprint":
            at = sexpr.child(c, "at")
            if not at:
                continue
            fx, fy = float(at[1]), float(at[2])
            ang = math.radians(float(at[3]) if len(at) > 3 else 0.0)
            for pad in sexpr.children(c, "pad"):
                # Through-hole pads only: an SMD pad on an outer layer cannot
                # reach an inner plane, which is the whole reason plane vias
                # exist.
                if sexpr.child(pad, "drill") is None:
                    continue
                n = sexpr.child(pad, "net")
                pat = sexpr.child(pad, "at")
                if not n or not pat:
                    continue
                px, py = float(pat[1]), float(pat[2])
                vias[key(n)].append(
                    (fx + px * math.cos(ang) + py * math.sin(ang),
                     fy - px * math.sin(ang) + py * math.cos(ang)))

    items = []          # (zone, poly_node, code, layer, bbox, area)
    for zone in board:
        if not isinstance(zone, list) or sexpr.head(zone) != "zone":
            continue
        zc = sexpr.child(zone, "net")
        if zc is None:
            continue
        code = key(zc)
        for poly in zone:
            if (not isinstance(poly, list)
                    or sexpr.head(poly) != "filled_polygon"):
                continue
            lay = sexpr.child(poly, "layer")
            pts = sexpr.child(poly, "pts")
            if not pts:
                continue
            xy = [(float(c2[1]), float(c2[2]))
                  for c2 in sexpr.children(pts, "xy")]
            if len(xy) < 3:
                continue
            xs = [q[0] for q in xy]
            ys = [q[1] for q in xy]
            area = abs(sum(xy[i][0] * xy[(i + 1) % len(xy)][1]
                           - xy[(i + 1) % len(xy)][0] * xy[i][1]
                           for i in range(len(xy)))) / 2.0
            items.append((zone, poly, code, str(lay[1]) if lay else "",
                          (min(xs), max(xs), min(ys), max(ys)), area))
    if not items:
        return {}

    par = list(range(len(items)))

    def find(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    EPS = 0.02
    #: Two fills count as one region only if their boxes share a *run* of
    #: boundary, not a corner: copper narrower than the fill's own minimum
    #: thickness is not there to be conducted through.  Corner-touching was
    #: the first version and it merged diagonal cells of the partition into
    #: one region, so a genuinely floating area was kept because a connected
    #: one touched it at a point.  With the run required: 41 isolated_copper
    #: -> 13 -> the figure below.
    RUN = 0.2
    bucket = collections.defaultdict(list)
    for i, it in enumerate(items):
        bucket[(it[2], it[3])].append(i)
    for grp in bucket.values():
        for ai in range(len(grp)):
            i = grp[ai]
            x0, x1, y0, y1 = items[i][4]
            for bi in range(ai + 1, len(grp)):
                j = grp[bi]
                u0, u1, v0, v1 = items[j][4]
                ox = min(x1, u1) - max(x0, u0)
                oy = min(y1, v1) - max(y0, v0)
                if ox < -EPS or oy < -EPS:
                    continue
                if max(ox, oy) < RUN:
                    continue
                ra, rb = find(i), find(j)
                if ra != rb:
                    par[rb] = ra

    comp = collections.defaultdict(list)
    for i in range(len(items)):
        comp[find(i)].append(i)

    #: dead components, grouped by (net, layer) so a whole-plane case can be
    #: told from a fragment one.
    dead_by_key = collections.defaultdict(list)
    all_by_key = collections.defaultdict(list)
    for members in comp.values():
        key = (items[members[0]][2], items[members[0]][3])
        all_by_key[key].append(members)
        code = items[members[0]][2]
        vs = vias.get(code, ())
        reached = any(
            x0 - EPS <= vx <= x1 + EPS and y0 - EPS <= vy <= y1 + EPS
            for i in members
            for (x0, x1, y0, y1) in (items[i][4],)
            for vx, vy in vs)
        if not reached:
            dead_by_key[key].append(members)

    dead, area_removed = set(), 0.0
    regions, whole = 0, []
    for key, groups in dead_by_key.items():
        if len(groups) == len(all_by_key[key]):
            # Every region of this net on this layer is unreachable, which is
            # not a fragment: it is a plane with no vias into it. That is a
            # *different* defect -- the plane-via stage was not run, or the
            # rail has no path -- and deleting the plane would hide it, which
            # is the D-064 failure in a new costume. Reported and kept.
            whole.append("%s@%s" % (key[0], key[1]))
            continue
        for members in groups:
            regions += 1
            for i in members:
                dead.add(id(items[i][1]))
                area_removed += items[i][5]

    if not dead:
        return {"floating_fill_regions": 0,
                "floating_fill_whole_plane": len(whole),
                "floating_fill_whole_plane_keys": whole[:8]}

    touched = {id(it[0]): it[0] for it in items if id(it[1]) in dead}
    for zone in touched.values():
        zone[:] = [c for c in zone if id(c) not in dead]
    # A zone left with no fill at all is the `zone_has_empty_fill` defect the
    # loop above already removes zones for; do the same here.
    empties = [z for z in touched.values()
               if not any(isinstance(c, list)
                          and sexpr.head(c) in ("filled_polygon",
                                                "fill_segments")
                          for c in z)]
    if empties:
        gone = {id(z) for z in empties}
        board[:] = [c for c in board if id(c) not in gone]
    return {"floating_fill_regions": regions,
            "floating_fill_polygons": len(dead),
            "floating_fill_mm2": round(area_removed, 2),
            "floating_fill_zones_emptied": len(empties),
            "floating_fill_whole_plane": len(whole),
            "floating_fill_whole_plane_keys": whole[:8]}


def _cu_index(name: str) -> int:
    """Position of a copper layer name in stack order, or -1."""
    if name == "F.Cu":
        return 0
    if name == "B.Cu":
        return 10 ** 6
    if name.startswith("In") and name.endswith(".Cu"):
        try:
            return int(name[2:-3])
        except ValueError:
            return -1
    return -1


def _trim_dangling_copper(board) -> dict:
    """Remove plane vias that reach no copper, and the stub each one orphans.

    A plane via is placed at a pad and drilled to a plane; if that plane
    carries no copper of its net *at that point* the via connects the pad to
    nothing, which KiCad reports as ``via_dangling``. The plane-via stage
    places one via per pad and has no view of where the pour's regions are, so
    it cannot avoid this; the geometry only exists after the fill.

    Removing the via alone orphans the stub track that joined it to its pad --
    measured: ``via_dangling`` 11 -> 0 and ``track_dangling`` 1 -> **32**. So
    the stub goes with it.

    **Deliberately narrow.** The first version of this swept every track with
    a free end and iterated until stable. It removed 302 segments and left 27
    nets with no copper at all -- whole two-pin nets such as ``REF_2V5_FB``
    and ``TCXO_VC``, peeled end to end -- while KiCad still reported 18
    ``track_dangling``. A connectivity test that disagrees with KiCad's in
    *both* directions must not be given a propagating delete: one false
    positive unravels an entire net. So this removes only

    * vias whose own geometry reaches same-net copper on fewer than two
      layers, and
    * segments that end on one of those vias and whose other end reaches
      nothing else,

    in one pass, with no propagation. Whatever ``track_dangling`` survives is
    reported by ``bdgen verify`` and stays visible rather than being deleted
    on a guess.
    """
    import collections

    def seg_dist(px, py, x0, y0, x1, y1):
        dx, dy = x1 - x0, y1 - y0
        d2 = dx * dx + dy * dy
        t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((px - x0) * dx
                                                   + (py - y0) * dy) / d2))
        return math.hypot(px - (x0 + dx * t), py - (y0 + dy * t))

    def rect_dist(px, py, ax, ay, hw, hh, ang):
        """Distance from a point to a rectangle at ``ang``, 0 when inside."""
        dx, dy = px - ax, py - ay
        c, sn = math.cos(ang), math.sin(ang)
        u, v = dx * c - dy * sn, dx * sn + dy * c
        return math.hypot(max(0.0, abs(u) - hw), max(0.0, abs(v) - hh))

    def in_poly(poly, x, y):
        c = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, yi = poly[i]
            xj, yj = poly[j]
            if ((yi > y) != (yj > y)
                    and x < (xj - xi) * (y - yi) / (yj - yi) + xi):
                c = not c
            j = i
        return c

    # nets keyed by the text of their (net ...) field: a code in KiCad 9 files, a name in KiCad 10's
    fills = collections.defaultdict(list)
    pads = collections.defaultdict(list)
    segs, vias = [], []
    for c in board:
        if not isinstance(c, list):
            continue
        h = sexpr.head(c)
        if h == "segment":
            st = sexpr.child(c, "start")
            en = sexpr.child(c, "end")
            lay = sexpr.child(c, "layer")
            n = sexpr.child(c, "net")
            w = sexpr.child(c, "width")
            if st and en and lay and n:
                segs.append((c, str(n[1]), str(lay[1]),
                             float(st[1]), float(st[2]),
                             float(en[1]), float(en[2]),
                             float(w[1]) if w else 0.1))
        elif h == "via":
            at = sexpr.child(c, "at")
            n = sexpr.child(c, "net")
            lays = sexpr.child(c, "layers")
            if at and n and lays:
                lo = _cu_index(str(lays[1]))
                hi = _cu_index(str(lays[2]))
                sz = sexpr.child(c, "size")
                vias.append((c, str(n[1]), float(at[1]), float(at[2]),
                             min(lo, hi), max(lo, hi),
                             float(sz[1]) if sz else 0.42))
        elif h == "zone":
            zc = sexpr.child(c, "net")
            if zc is None:
                continue
            for poly in c:
                if (not isinstance(poly, list)
                        or sexpr.head(poly) != "filled_polygon"):
                    continue
                lay = sexpr.child(poly, "layer")
                pts = sexpr.child(poly, "pts")
                if not lay or not pts:
                    continue
                xy = [(float(q[1]), float(q[2]))
                      for q in sexpr.children(pts, "xy")]
                if len(xy) >= 3:
                    fills[(str(zc[1]), str(lay[1]))].append(xy)
        elif h == "footprint":
            at = sexpr.child(c, "at")
            if not at:
                continue
            fx, fy = float(at[1]), float(at[2])
            ang = math.radians(float(at[3]) if len(at) > 3 else 0.0)
            for pad in sexpr.children(c, "pad"):
                n = sexpr.child(pad, "net")
                pat = sexpr.child(pad, "at")
                if not n or not pat:
                    continue
                sz = sexpr.child(pad, "size")
                lays = sexpr.child(pad, "layers")
                px, py = float(pat[1]), float(pat[2])
                ax = fx + px * math.cos(ang) + py * math.sin(ang)
                ay = fy - px * math.sin(ang) + py * math.cos(ang)
                # The pad's own rectangle, at its own rotation inside the
                # footprint plus the footprint's.  A single radius was used
                # here and it is what broke this check -- see the pad test in
                # pass 1.
                hw = 0.5 * float(sz[1]) if sz else 0.2
                hh = 0.5 * float(sz[2]) if sz else 0.2
                pang = ang + math.radians(float(pat[3]) if len(pat) > 3
                                          else 0.0)
                names = [str(v) for v in (lays[1:] if lays else [])]
                if any(v == "*.Cu" for v in names):
                    names = (["F.Cu", "B.Cu"]
                             + ["In%d.Cu" % k for k in range(1, 9)])
                for nm in names:
                    if nm.endswith(".Cu"):
                        pads[(str(n[1]), nm)].append((ax, ay, hw, hh, pang))

    seg_by = collections.defaultdict(list)
    for it in segs:
        seg_by[(it[1], it[2])].append(it)

    # -- pass 1: vias reaching copper on fewer than two layers -------------
    dead_v, by_net = set(), collections.Counter()
    for node, code, vx, vy, lo, hi, vpad in vias:
        hits = 0
        keys = set(list(seg_by) + list(fills) + list(pads))
        for key in keys:
            if key[0] != code:
                continue
            idx = _cu_index(key[1])
            if idx < lo or idx > hi:
                continue
            hit = any(seg_dist(vx, vy, it[3], it[4], it[5], it[6])
                      <= 0.5 * it[7] + 0.01 for it in seg_by.get(key, ()))
            if not hit:
                hit = any(in_poly(poly, vx, vy)
                          for poly in fills.get(key, ()))
            if not hit:
                # Copper against copper: the via's own pad has a radius, and
                # a pad is a rectangle.  This asked whether the via's
                # *centre* fell within ``max(w, h) / 2`` of the pad's centre,
                # which is neither -- and a via in a pad it does not centre
                # on failed it.  That is the ordinary case: via-in-pad puts
                # the via wherever the grid can hold it, up to half a cell
                # (59 um) off the pad centre since D-083, and an 0402's pad
                # is 0.54 x 0.64 mm.  One via on `ETH_LED1` sat 0.344 mm from
                # its resistor pad's centre against a 0.33 mm radius: 14 um
                # short, so the via "reached nothing" on F.Cu, and the trim
                # removed it *and the track feeding it*.  Seven routed nets
                # were opened that way and 55 vias deleted, 40 of them plane
                # vias on supply rails (D-085).
                #
                # A test whose failure deletes copper must err towards
                # keeping it: a via wrongly kept is one `via_dangling`
                # warning that `bdgen verify` reports, a via wrongly removed
                # is a net that does not connect and a board that does not
                # work.
                hit = any(rect_dist(vx, vy, px, py, hw, hh, pang)
                          <= 0.5 * vpad + 0.01
                          for px, py, hw, hh, pang in pads.get(key, ()))
            if hit:
                hits += 1
                if hits >= 2:
                    break
        if hits < 2:
            dead_v.add(id(node))
            by_net[str(sexpr.value(node, "net", 2, code))] += 1

    # -- pass 2: only the stubs those vias orphan --------------------------
    gone = [(v[1], v[2], v[3], v[6]) for v in vias if id(v[0]) in dead_v]
    dead_t, trimmed_mm = set(), 0.0
    for node, code, layer, x0, y0, x1, y1, w in segs:
        ends = []
        for (vc, vx, vy, vpad) in gone:
            if vc != code:
                continue
            for (ex, ey) in ((x0, y0), (x1, y1)):
                if math.hypot(ex - vx, ey - vy) <= 0.5 * vpad + 0.01:
                    ends.append((ex, ey))
        if not ends:
            continue
        # The question is whether the **via-side** end still reaches anything
        # once the via is gone -- not whether the other end does. Asking about
        # the other end was the first version and it kept every stub: a stub
        # runs pad-to-via, so its pad end is connected by construction and the
        # rule never fired, leaving the tip hanging where the via had been.
        # `track_dangling` went 1 -> 11 on exactly those.
        key = (code, layer)
        alive = False
        for (ex, ey) in ends:
            if any(it[0] is not node and id(it[0]) not in dead_t
                   and seg_dist(ex, ey, it[3], it[4], it[5], it[6])
                   <= 0.5 * it[7] + 0.01 for it in seg_by.get(key, ())):
                alive = True
            elif any(in_poly(poly, ex, ey) for poly in fills.get(key, ())):
                alive = True
            elif any(rect_dist(ex, ey, px, py, hw, hh, pang)
                     <= 0.5 * w + 0.01
                     for px, py, hw, hh, pang in pads.get(key, ())):
                alive = True
            elif any(id(v[0]) not in dead_v
                     and v[1] == code
                     and math.hypot(ex - v[2], ey - v[3]) <= 0.5 * v[6] + 0.01
                     for v in vias):
                alive = True
        if not alive:
            dead_t.add(id(node))
            trimmed_mm += math.hypot(x1 - x0, y1 - y0)
            by_net[str(sexpr.value(node, "net", 2, code))] += 1

    if not (dead_v or dead_t):
        return {"trimmed_vias": 0, "trimmed_tracks": 0}
    dead = dead_v | dead_t
    board[:] = [c for c in board if id(c) not in dead]
    return {"trimmed_vias": len(dead_v), "trimmed_tracks": len(dead_t),
            "trimmed_mm": round(trimmed_mm, 2),
            "trimmed_by_net": dict(by_net.most_common(6))}


def fill_zones(pcb_path: str, timeout: int = 900,
               report_path: str = "") -> dict:
    """Fill the board's zones, in place, with KiCad's own filler.

    **A zone with no fill is not a plane.**  That is not a style point: it is
    the exact bug this whole module was written to close.  Measured on the
    ALPHA15 board, one full-board ground zone on ``In1.Cu``:

    ==================================================  ==========  =======
    approach                                            Gerber      G36
    ==================================================  ==========  =======
    zone in the file, unfilled                            20 441 B        0
    unfilled + ``kicad-cli ... --check-zones``            439 685 B       1
    ``ZONE_FILLER`` + fill written into the board         439 685 B       1
    hand-written ``filled_polygon``, no subtraction        20 660 B       1
    ==================================================  ==========  =======

    The first row is the shipped defect, reproduced.  The second works and was
    rejected: the fill exists only inside that one exporter run, so the board
    file still says the zone is empty, and pcbnew, DRC, a second exporter and
    anyone opening the file see bare copper.  A flag on one command is not a
    property of the artefact.

    The fourth row is the reason the geometry is not computed here.  A
    hand-written ``filled_polygon`` *is* plotted -- the format works -- but a
    polygon with no clearance subtraction produced **660 DRC errors against
    71**: 390 ``clearance`` and 199 ``hole_clearance``.  Getting it right means
    reimplementing KiCad's clearance resolution and polygon booleans, and any
    disagreement lands either as a DRC finding or, worse, as plotted copper
    DRC never checked.  The third row -- KiCad's filler, fill saved into the
    file -- added **zero** DRC errors and 9 619 mm2 of copper.

    So: KiCad computes the fill, and the fill is written into the board.  The
    geometry is spliced back into *bdgen's own* file rather than keeping
    pcbnew's re-save, so the emitted board stays byte-for-byte what this
    module wrote plus the ``filled_polygon`` nodes -- KiCad 10 re-saves in a
    newer format with no net table at all (see :func:`inspect_pcb`), and
    handing that back as "the emitter's output" would quietly change the
    artefact every reader downstream is parsing.

    The ``.kicad_pro`` beside the board matters: net-class clearances come
    from it, so fill before moving the board away from its project.
    """
    import json
    import shutil
    import subprocess
    import tempfile
    from bdgen.backends.kicad import find_python

    with open(pcb_path, encoding="utf-8") as fh:
        board = sexpr.parse_one(fh.read())
    zones = [c for c in board
             if isinstance(c, list) and sexpr.head(c) == "zone"]
    out = {"path": pcb_path, "zones": len(zones), "filled": 0,
           "polygons": 0, "skipped": ""}
    if not zones:
        out["skipped"] = "no zones on this board"
        return out

    tmpdir = tempfile.mkdtemp(prefix="bdgen_zonefill_")
    dst = os.path.join(tmpdir, "filled.kicad_pcb")
    rep = report_path or os.path.join(tmpdir, "fill.json")
    argv = [find_python(), _ZONEFILL, pcb_path, dst, rep]
    proc = subprocess.run(argv, capture_output=True, text=True,
                          timeout=timeout)
    out["argv"] = argv
    out["returncode"] = proc.returncode
    out["stderr"] = proc.stderr[-2000:]
    if proc.returncode != 0 or not os.path.isfile(dst):
        raise RuntimeError("zone fill failed (%d): %s"
                           % (proc.returncode, proc.stderr[-2000:]))
    if os.path.isfile(rep):
        with open(rep, encoding="utf-8") as fh:
            out["report"] = json.load(fh)

    # Pull the fill geometry back out of KiCad's copy, keyed by zone uuid.
    # The nodes are taken verbatim: KiCad writes a *fractured* contour, one
    # closed loop with the holes cut in as slits, which is what the Gerber
    # plotter and every other reader expect.  Re-deriving that from the
    # polygon-with-holes the API hands out would be a third implementation of
    # something already correct in the file.
    with open(dst, encoding="utf-8") as fh:
        filled = sexpr.parse_one(fh.read())
    geometry_by_uuid = {}
    for child in filled:
        if not isinstance(child, list) or sexpr.head(child) != "zone":
            continue
        uuid = sexpr.value(child, "uuid", 1, "")
        polys = [c for c in child
                 if isinstance(c, list)
                 and sexpr.head(c) in ("filled_polygon", "fill_segments")]
        if uuid and polys:
            geometry_by_uuid[str(uuid)] = polys

    S = sexpr.Sym
    drop = set()
    for zone in zones:
        uuid = str(sexpr.value(zone, "uuid", 1, ""))
        polys = geometry_by_uuid.get(uuid)
        if not polys:
            # A zone KiCad could put no copper into.  Removed rather than
            # left in the file: an empty zone is the exact defect this closes,
            # it reads as a plane in every viewer, and KiCad reports it as
            # `zone_has_empty_fill`.  On the ALPHA15 these are a few
            # single-cell split islands whose entire area is consumed by
            # clearance to their neighbours.
            if sexpr.child(zone, "keepout") is None:
                drop.add(id(zone))
            continue
        # drop any stale fill, then mark the zone filled and append the new
        zone[:] = [c for c in zone
                   if not (isinstance(c, list)
                           and sexpr.head(c) in ("filled_polygon",
                                                 "fill_segments"))]
        for i, c in enumerate(zone):
            if isinstance(c, list) and sexpr.head(c) == "fill":
                if len(c) > 1 and not isinstance(c[1], list):
                    c[1] = S("yes")
                else:
                    zone[i] = [c[0], S("yes")] + list(c[1:])
                break
        zone.extend(polys)
        out["filled"] += 1
        out["polygons"] += len(polys)

    if drop:
        board[:] = [c for c in board if id(c) not in drop]
    out["dropped_empty"] = len(drop)

    # Floating fill, removed here because here is the first point it can be
    # seen: it is a property of KiCad's fill geometry, which does not exist
    # until the line above.
    out.update(_drop_floating_fill(board))
    # After the fill, because a via's connectivity depends on it.
    out.update(_trim_dangling_copper(board))

    with open(pcb_path, "w", encoding="utf-8") as fh:
        fh.write(sexpr.dumps(board, indent=2) + "\n")
    if not report_path:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return out


def write_pcb(design, stack, path: str, placement=None,
              outline_mm=DEFAULT_OUTLINE_MM, chamfer_mm: float = 0.0,
              mounting_holes=(), hole_style: str = "edge_cuts",
              keepout_boxes=(), routes=None, stamped_at=None, pour=None,
              fill: bool = True) -> dict:
    """Write the board, and fill its plane pours unless told not to.

    ``fill`` defaults **on**, because an unfilled zone is the defect, not a
    milestone on the way to fixing it -- see :func:`fill_zones`.  It needs
    KiCad's Python; if that is not installed the fill is reported as skipped
    in ``report["fill"]`` and the board is still written, so a machine without
    KiCad gets a board with declared-but-unfilled planes and a reason, rather
    than an exception.  Pass ``fill=False`` to skip it deliberately.
    """
    board, report = build_pcb(design, stack, placement, outline_mm,
                              chamfer_mm=chamfer_mm,
                              mounting_holes=mounting_holes,
                              hole_style=hole_style,
                              keepout_boxes=keepout_boxes,
                              routes=routes, stamped_at=stamped_at,
                              pour=pour)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(sexpr.dumps(board, indent=2) + "\n")
    report["path"] = path
    if fill and report.get("pour_zones"):
        import subprocess
        try:
            report["fill"] = fill_zones(path)
        except (FileNotFoundError, RuntimeError, OSError, ValueError,
                subprocess.SubprocessError) as exc:
            report["fill"] = {"skipped": "%s: %s" % (type(exc).__name__, exc),
                              "filled": 0}
    return report


# --------------------------------------------------------------------------
# Headless verification
# --------------------------------------------------------------------------

def drc(pcb_path: str, schematic: str = "", report_path: str = "",
        severity: str = "error") -> dict:
    """Run KiCad DRC.  ``severity`` is ``"error"`` (default) or ``"all"``.

    **The default hides most of the report, and the result says so.**  For a
    day this function's ``--severity-error`` was invisible to its callers, and
    every DRC figure quoted from it -- "71 findings, all deliberate, 0
    unexplained", written into a fabrication-acceptance document as evidence
    -- was errors only.  Asked with ``severity="all"`` the same board returns
    **1035**: the missing 964 include `hole_to_hole` 186, `via_dangling` 157
    and `holes_co_located` 10, which is drills overlapping each other.  A
    fabricator bounces those.

    The default is unchanged, because every recorded number in
    ``examples/alpha15/DECISIONS.md`` is an error count and silently redefining it
    would invalidate the lot.  What changed is that the returned dict now
    carries ``severity``, so a caller reporting the number can say which
    question was asked -- and cannot claim a total it did not request.
    """
    if severity not in ("error", "all"):
        raise ValueError('severity must be "error" or "all", got %r' % severity)
    out = report_path or os.path.splitext(pcb_path)[0] + ".drc.json"
    args = ["pcb", "drc", "--format", "json",
            "--severity-all" if severity == "all" else "--severity-error",
            "--output", out]
    if schematic:
        args.append("--schematic-parity")
    args.append(pcb_path)
    res = run_cli(*args)
    res["report"] = out if os.path.isfile(out) else ""
    res["severity"] = severity
    return res


def render(pcb_path: str, out_path: str = "", side: str = "top") -> dict:
    out = out_path or os.path.splitext(pcb_path)[0] + ".png"
    return run_cli("pcb", "render", "--side", side, "--output", out, pcb_path)


def export_step(pcb_path: str, out_path: str = "") -> dict:
    out = out_path or os.path.splitext(pcb_path)[0] + ".step"
    return run_cli("pcb", "export", "step", "--output", out, pcb_path)


# --------------------------------------------------------------------------
# Project: net classes and design rules
# --------------------------------------------------------------------------

#: KiCad wants a colour on every class; these are only for legibility.
_CLASS_COLOUR = {
    "power": "rgba(200, 52, 52, 0.400)",
    "lvds": "rgba(72, 148, 255, 0.400)",
    "sgmii": "rgba(0, 200, 160, 0.400)",
    "ddr4_data": "rgba(255, 160, 0, 0.400)",
    "ddr4_addr": "rgba(255, 200, 90, 0.400)",
    "ddr4_clk": "rgba(255, 110, 0, 0.400)",
    "rf_analog": "rgba(190, 90, 255, 0.400)",
    "clock": "rgba(120, 220, 120, 0.400)",
}


def net_classes(design, impedance_rows, escape) -> list:
    """Build KiCad net classes from the impedance plan and escape geometry.

    Trace geometry comes from the same solve that produced the stackup, so the
    layout tool enforces the impedance the design was checked against instead
    of a default that happens to look reasonable.
    """
    by_class = {}
    for row in impedance_rows:
        for name in [c.strip() for c in row["net_class"].split("/")]:
            by_class[name] = row

    trace = escape["trace_mm"]
    clear = escape["clearance_mm"]
    via_d = escape["via_pad_mm"]
    drill = escape["via_drill_mm"]

    used = sorted({n.net_class for n in design.nets.values()})
    out = []
    for name in ["Default"] + [u for u in used if u != "default"]:
        key = "default" if name == "Default" else name
        row = by_class.get(key)
        if row:
            width = row["width_mm"]
        elif key == "power":
            # Rails are poured or run wide; the escape width is a floor for
            # signals, not a sensible default for current.
            width = 0.5
        else:
            width = trace
        gap = (row.get("gap_mm") if row else None) or clear
        cls = {
            "name": name,
            "clearance": clear,
            "track_width": round(width, 4),
            "via_diameter": via_d,
            "via_drill": drill,
            "microvia_diameter": 0.3,
            "microvia_drill": 0.1,
            "diff_pair_width": round(width, 4),
            "diff_pair_gap": round(gap, 4),
            "diff_pair_via_gap": round(gap, 4),
            "wire_width": 6,
            "bus_width": 12,
            "line_style": 0,
            "pcb_color": _CLASS_COLOUR.get(key, "rgba(0, 0, 0, 0.000)"),
            "schematic_color": "rgba(0, 0, 0, 0.000)",
        }
        if name == "Default":
            # This used to floor Default at 0.1 mm, unexplained. The intent was
            # sound -- 0.09 mm is *exactly* PCBWay's tightest published
            # trace/space, so the escape geometry has no margin at all, and
            # giving the rest of the board a hair more is good practice.
            #
            # It is also unroutable as stated. The grid router builds one
            # uniform lattice at `trace + clearance`, so it has a single
            # board-wide clearance and cannot honour a per-class value; routing
            # at 0.09 against a Default declaring 0.10 produced 501 via-to-via
            # violations over a 10 um disagreement, on copper that was built to
            # the declared escape geometry throughout.
            #
            # So the two are made to agree, and the board is a 0.09 mm board
            # everywhere. The margin is not abandoned quietly: what it wants is
            # *region-aware* clearance -- tight only under the BGA, relaxed
            # elsewhere -- which needs a non-uniform grid the router does not
            # have. Recorded in D-025 rather than left as a magic number.
            cls["clearance"] = clear
        out.append(cls)
    return out


def write_project(design, stack, path: str, impedance_rows, escape,
                  outline_mm=DEFAULT_OUTLINE_MM) -> str:
    """A .kicad_pro carrying the stackup-derived rules and net classes."""
    import json

    classes = net_classes(design, impedance_rows, escape)
    assignments = {}
    for net in design.nets.values():
        if not net.connections:
            continue
        cls = "Default" if net.net_class == "default" else net.net_class
        if any(c["name"] == cls for c in classes):
            assignments[net.name] = cls

    pro = {
        "board": {
            "design_settings": {
                "defaults": {
                    "board_outline_line_width": 0.1,
                    "copper_line_width": round(escape["trace_mm"], 4),
                    "silk_line_width": 0.15,
                    "silk_text_size_h": 1.0,
                    "silk_text_size_v": 1.0,
                },
                "rules": {
                    "min_clearance": escape["clearance_mm"],
                    "min_copper_edge_clearance": 0.3,
                    # The fabricator's hole-edge-to-copper rule, from the
                    # escape plan that names the fab; 0.25 was PCBWay's
                    # rounded, and hard-coded here while the router took
                    # the same number from its own default (D-083).
                    "min_hole_clearance": float(
                        escape.get("hole_clearance_mm", 0.25)),
                    "min_microvia_diameter": 0.2,
                    "min_microvia_drill": 0.1,
                    "min_through_hole_diameter": escape["via_drill_mm"],
                    "min_track_width": escape["trace_mm"],
                    "min_via_annular_width": round(
                        (escape["via_pad_mm"] - escape["via_drill_mm"]) / 2, 4),
                    "min_via_diameter": escape["via_pad_mm"],
                    # The fabricator's answer, so DRC can give it: PCBWay's
                    # standard multilayer tier drills through vias only, and
                    # the stackup declares no blind or buried technology.
                    # KiCad's default is to *allow* both, which is how 791
                    # blind/buried vias passed every DRC run before D-080.
                    "allow_blind_buried_vias": bool(
                        getattr(stack, "via_technology", ())),
                    "allow_microvias": False,
                },
                "track_widths": sorted({round(c["track_width"], 4)
                                        for c in classes}),
                "via_dimensions": [{"diameter": escape["via_pad_mm"],
                                    "drill": escape["via_drill_mm"]}],
            },
            "layer_presets": [],
        },
        "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": os.path.basename(path), "version": 3},
        "net_settings": {
            "classes": classes,
            "meta": {"version": 4},
            "net_colors": None,
            "netclass_assignments": assignments,
            "netclass_patterns": [],
        },
        "pcbnew": {
            "last_paths": {},
            "page_layout_descr_file": "",
        },
        # One row per schematic page: a hierarchical design loses every
        # page name in the GUI if the project file still claims one sheet.
        "sheets": schematic_sheet_rows(design),
        "text_variables": {
            "BOARD": design.name,
            "STACKUP": "%d layer, %.2f mm, %s" % (
                stack.layer_count, stack.finished_thickness_mm,
                stack.material),
            "OUTLINE": "%.0f x %.0f mm" % outline_mm,
        },
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(pro, fh, indent=2)
    return path
