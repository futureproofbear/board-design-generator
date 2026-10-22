"""Footprint-stage fabrication rules, sourced from a vendor's own DRC spec.

bdgen generates a handful of footprints from scratch -- the card-edge
expansion connector, the SO-DIMM socket, and its module-side fingers --
rather than pulling them from a vetted stock library. Nothing checked that
generated pad geometry against a fabricator's actual manufacturing minimums;
a courtyard could be exactly right and a pad pitch could still be
unbuildable.

The numbers below come from PCBWay's own downloadable KiCad 7 custom-DRC
ruleset (``KiCAD_Custom_DRC_Rules_for_PCBWay.kicad_dru``), not a generic IPC
figure -- one vendor's stated floor, not a universal constant. Routing-stage
rules from the same file -- trace width/spacing, via geometry, edge
clearance for traces, minimum silkscreen text -- are deliberately left out:
they check copper this framework doesn't draw yet, since the autorouter's one
attempt completed 0.5% of nets. What belongs here is checkable from footprint
geometry alone, independent of routing:

* **SMD/edge pad-to-pad clearance.** PCBWay's rule applies to every pad pair
  regardless of net, so it is reproduced the same way here.
* **Plated and non-plated hole size, and annular ring.** A no-op against
  every footprint bdgen currently *generates* -- all SMD or edge-``connect``,
  none ``thru_hole`` -- but not against the design as a whole: the stock
  library parts already in this design have through-hole pads, and checking
  them surfaced two ways a naive reading of the vendor rule breaks on
  ordinary, correct footprints (below), before it was scoped to round pads
  with no ``pad_prop_heatsink`` marker.

A true castellated-edge pad (a half-etched drilled hole along a module's
board edge, the kind ``Fabrication_Property == 'Castellated pad'`` refers to
in PCBWay's file) is a different mechanism from the ``connect``-type pads
this project's card-edge and SO-DIMM fingers use -- flat surface contacts,
no hole. PCBWay's 0.6 mm castellated-hole minimum does not apply to either
generated footprint, and is not reproduced here.
"""
from __future__ import annotations

import math

from bdgen.model import Severity
from bdgen.rules import Rule

#: PCBWay KiCad-7 custom DRC, "pad to pad clearance (without hole, different
#: nets)" -- stated with no net condition beyond "both are pads", so it is
#: reproduced the same way: every same-layer pad pair on one footprint.
MIN_SMD_PAD_CLEARANCE_MM = 0.127

#: Same file, "Pad Size": the binding constraint on a plated through-hole pad.
#: Its "PTH Hole Size" rule states a looser 0.2 mm floor, but "Pad Size"
#: matches every plated pad and is stricter, so it is the one that binds.
MIN_PTH_HOLE_MM = 0.5
MIN_PTH_ANNULAR_MM = 0.25

#: Same file, "Minimum Non-plated Hole Size".
MIN_NPTH_HOLE_MM = 0.5


def _pad_box(p):
    """A pad's footprint-local box: its size, at its own offset and rotation
    within the footprint (not the part's placement rotation)."""
    from bdgen.layout import geometry as geo
    half = geo.Box(-p.w / 2.0, -p.h / 2.0, p.w / 2.0, p.h / 2.0)
    return geo.rotated_box(half, p.x, p.y, p.rotation, False)


def _box_gap(a, b) -> float:
    """Edge-to-edge distance between two boxes; 0 when they touch or overlap."""
    dx = max(a.x0 - b.x1, b.x0 - a.x1, 0.0)
    dy = max(a.y0 - b.y1, b.y0 - a.y1, 0.0)
    return math.hypot(dx, dy)


class MinPadClearance(Rule):
    id = "fabrication.min_pad_clearance"
    description = ("Surface pads on one footprint clear PCBWay's SMD "
                    "pad-to-pad minimum")
    severity = Severity.ERROR

    def check(self, design, ctx):
        lctx = ctx.get("layout_ctx")
        if lctx is None:
            return
        seen = set()
        for ref, g in lctx.geom.items():
            if g.provenance != "kicad_mod" or g.name in seen:
                continue
            seen.add(g.name)
            pads = [p for p in g.pads
                    if p.electrical and p.kind in ("smd", "connect")
                    and any(l.endswith(".Cu") for l in p.layers)]
            boxes = [(p, _pad_box(p)) for p in pads]
            for i in range(len(boxes)):
                pi, bi = boxes[i]
                cu_i = {l for l in pi.layers if l.endswith(".Cu")}
                for j in range(i + 1, len(boxes)):
                    pj, bj = boxes[j]
                    cu_j = {l for l in pj.layers if l.endswith(".Cu")}
                    if not cu_i & cu_j:
                        continue          # opposite faces never touch
                    gap = _box_gap(bi, bj)
                    if gap < MIN_SMD_PAD_CLEARANCE_MM:
                        yield self.err(
                            "%s pads %s/%s are %.3f mm apart on %s, under "
                            "PCBWay's %.3f mm SMD pad-to-pad minimum"
                            % (g.name, pi.number, pj.number, gap,
                               pi.layers[0], MIN_SMD_PAD_CLEARANCE_MM),
                            refs=(ref,),
                            fix={"action": "widen_pad_pitch",
                                 "footprint": g.name,
                                 "pads": [pi.number, pj.number]},
                            data={"gap_mm": round(gap, 4),
                                  "min_mm": MIN_SMD_PAD_CLEARANCE_MM})


class PlatedHoleGeometry(Rule):
    id = "fabrication.plated_hole_geometry"
    description = ("Round through-hole pads meet PCBWay's minimum hole size "
                    "and annular ring")
    severity = Severity.ERROR

    #: Restricted to round drills in a round-ish pad. A KiCad ``(drill oval
    #: x y)`` collapses to a single float in this codebase's pad model
    #: (:func:`bdgen.layout.geometry._pad_from_node` keeps only the first
    #: numeric token), so which of the two axes it names is not recoverable
    #: here -- and a mechanical lug pad's long axis can legitimately exceed
    #: its own pad width, which an annular-ring formula reads as a negative
    #: ring. That is not a defect in the footprint; it is this check applied
    #: outside where a single-diameter formula means anything. Confirmed
    #: against ``Connector_BarrelJack:BarrelJack_CUI_PJ-063AH_Horizontal``,
    #: a stock, presumably-correct footprint that this rule reported at
    #: -0.5 mm annular ring before the shape filter was added. ``roundrect``
    #: is deliberately excluded too -- rounded corners say nothing about
    #: aspect ratio, and a roundrect pad can be just as elongated as an oval.
    #:
    #: ``p.heatsink`` pads are excluded for a related reason: a QFN/DFN
    #: thermal-via array (``Package_DFN_QFN:WQFN-24-1EP...``) is nine 0.2 mm
    #: vias stacked on a single 2.45 x 2.45 mm land pad, each carrying KiCad's
    #: own ``pad_prop_heatsink`` marker. Checked against this rule before that
    #: exclusion existed, every one of the nine reported a 0.15 mm annular
    #: ring against the 0.25 mm minimum -- not a defect, because the via's
    #: real copper isolation comes from the land pad it shares a number with,
    #: not from a ring around itself.
    ROUND_SHAPES = ("circle",)

    def check(self, design, ctx):
        lctx = ctx.get("layout_ctx")
        if lctx is None:
            return
        seen = set()
        for ref, g in lctx.geom.items():
            if g.provenance != "kicad_mod" or g.name in seen:
                continue
            seen.add(g.name)
            for p in g.pads:
                if not p.drill or p.shape not in self.ROUND_SHAPES:
                    continue
                if p.heatsink:
                    continue
                if p.kind == "thru_hole":
                    if p.drill < MIN_PTH_HOLE_MM:
                        yield self.err(
                            "%s pad %s drills at %.3f mm, under PCBWay's "
                            "%.3f mm plated-hole minimum"
                            % (g.name, p.number, p.drill, MIN_PTH_HOLE_MM),
                            refs=(ref,),
                            data={"drill_mm": p.drill,
                                  "min_mm": MIN_PTH_HOLE_MM})
                    ring = (min(p.w, p.h) - p.drill) / 2.0
                    if ring < MIN_PTH_ANNULAR_MM:
                        yield self.err(
                            "%s pad %s has a %.3f mm annular ring, under "
                            "PCBWay's %.3f mm minimum"
                            % (g.name, p.number, ring, MIN_PTH_ANNULAR_MM),
                            refs=(ref,),
                            data={"annular_mm": round(ring, 4),
                                  "min_mm": MIN_PTH_ANNULAR_MM})
                elif p.kind == "np_thru_hole" and p.drill < MIN_NPTH_HOLE_MM:
                    yield self.err(
                        "%s pad %s (non-plated) drills at %.3f mm, under "
                        "PCBWay's %.3f mm minimum"
                        % (g.name, p.number, p.drill, MIN_NPTH_HOLE_MM),
                        refs=(ref,),
                        data={"drill_mm": p.drill,
                              "min_mm": MIN_NPTH_HOLE_MM})


class LayerCount(Rule):
    """The board declares enough copper layers for what is on it.

    Added because of a gap, not a requirement. The carrier board never declared
    a layer count at all -- it inherited ``Board``'s default of four -- while
    the mezzanine's docstring described the carrier as four-layer in prose, in
    another file. Two statements of the same fact, neither of them a decision,
    and nothing in the framework comparing them or to the design.

    The estimate is :mod:`bdgen.layercount`, which applies the escape and
    reference-integrity model already sourced in the stackup module. It is a
    lower bound and it is reported with the term that set it, because a layer
    count without its reason cannot be argued with.
    """
    id = "fab.layer_count"
    description = ("The board's declared layer count covers its escape and "
                   "power-distribution demand")
    severity = Severity.WARNING

    def check(self, design, ctx):
        from bdgen import layercount

        lctx = ctx.get("layout_ctx")
        board = getattr(lctx, "board", None) if lctx is not None else None
        # A layer count is a property of the design, not of a placement, so
        # accept a board passed directly -- otherwise this rule only ran after
        # `place`, which is not when anyone is choosing a stackup.
        if board is None:
            board = ctx.get("board")
        if board is None:
            return
        # Two statements of one fact: what the board declares, and how many
        # layers the stackup that will be emitted actually has. Nothing
        # compared them, and they can differ silently -- the mezzanine
        # declares six and is emitted on a ten-layer stack because it has no
        # `stackup()` of its own and the export falls back to the monolith's.
        stack = ctx.get("stackup")
        if stack is not None and getattr(stack, "layers", None):
            n = len(stack.layers)
            if int(getattr(board, "layers", 0) or 0) != n:
                yield self.warn(
                    "board declares %d copper layers but the stackup %r has "
                    "%d" % (getattr(board, "layers", 0),
                            getattr(stack, "name", "?"), n),
                    fix={"action": "reconcile_stackup",
                         "declared": getattr(board, "layers", 0),
                         "stackup_layers": n},
                    data={"stackup": getattr(stack, "name", "")})

        est = layercount.check(design, board)
        if est["sufficient"]:
            return
        yield self.warn(
            "board declares %d copper layers; %d is the minimum -- %s"
            % (est["declared"], est["layers"], est["driver"]),
            fix={"action": "declare_layers", "layers": est["layers"],
                 "signal": est["signal_layers"], "plane": est["plane_layers"]},
            data={"declared": est["declared"], "minimum": est["layers"],
                  "driver": est["driver"],
                  "densest": est["escape"].get("ref", ""),
                  "escape_rows": est["escape"].get("rows", 0)})


class CardEdgeFinish(Rule):
    """A card edge needs a surface finish and a bevel the fab must be told about.

    Gold fingers are the one place on a board where the default finish is
    wrong. ENIG is a few microinches of soft gold over nickel, chosen for
    solderability; an edge connector is a *sliding contact*, and ENIG wears
    through it in tens of insertions. The finish an edge wants is hard
    electroplated gold, and it is a separately-quoted process applied to a
    selective area, so it never happens unless the order asks for it.

    The insertion edge also wants a bevel -- 20 or 30 degrees is conventional
    -- or the card jams on the socket's contact fingers and eventually peels
    them.

    Neither is visible in Gerbers. They are order-line items, so the only
    place they can live is a note carried with the design and reproduced in
    the manufacturing package. This rule fires when a design places a
    card-edge part and does not carry those notes, which is exactly the state
    the first real fab package was assembled in (DECISIONS D-035).
    """

    id = "fab.card_edge_finish"
    description = ("A card edge declares its plating and bevel, which Gerbers "
                   "cannot express")
    severity = Severity.WARNING

    #: What each requirement has to say to count as declared, matched
    #: case-insensitively against the design's fabrication notes. Each entry
    #: is a list of alternatives, and an alternative is a set of words that
    #: must all appear -- "hard gold", "electroplated gold" and "hard
    #: electroplated gold" all satisfy the finish, without the rule having to
    #: dictate one phrasing. Matching a single fixed substring was tried first
    #: and rejected the note that says exactly the right thing in slightly
    #: different words.
    NEEDS = {
        "hard gold plating": (("hard", "gold"), ("electroplated", "gold")),
        "insertion bevel": (("bevel",), ("chamfer",)),
    }

    def check(self, design, ctx):
        edges = sorted(
            ref for ref, inst in design.instances.items()
            if inst.part.attributes.get("card_edge")
            or inst.part.attributes.get("card_edge_socket"))
        if not edges:
            return
        notes = " ".join(design.metadata.get("fab_notes", ())).lower()
        missing = [what for what, alts in sorted(self.NEEDS.items())
                   if not any(all(w in notes for w in alt) for alt in alts)]
        if not missing:
            return
        yield self.warn(
            "%s %s a card edge; the design declares no %s, and Gerbers "
            "cannot carry it -- the fabricator will build the default finish"
            % (", ".join(edges), "is" if len(edges) == 1 else "are",
               " or ".join(missing)),
            refs=tuple(edges),
            fix={"action": "declare_fab_notes", "missing": missing,
                 "how": 'design.metadata.setdefault("fab_notes", []).append(...)'},
            data={"card_edge_refs": edges, "missing": missing})


def rules():
    return [LayerCount(), MinPadClearance(), PlatedHoleGeometry(),
            CardEdgeFinish()]
