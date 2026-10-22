"""Layout rules -- checks that need coordinates.

Every other rule in the engine reads a :class:`~bdgen.model.Design`, which says
what is connected to what.  These read a :class:`~bdgen.layout.model.Layout` as
well, which says where it all is, and they are skipped when there is no layout
in the context rather than failing -- a design without a layout is not a design
with a bad layout.

Drive them by putting the layout and its context in the rule context::

    report = standard_ruleset().run(design, {"layout": layout, "layout_ctx": ctx,
                                             "constraints": cons})

The rules here fall into two groups.

**Declaration conformance** (``edge_assignment``, ``edge_groups_opposite``,
``edge_group_fit``) checks the layout against what the *design* declared in a
:class:`~bdgen.layout.constraints.LayoutConstraints`.  These exist because the
framework got the ALPHA15's connector arrangement mirrored -- SMAs on the right,
bulk connectors on the left, the reverse of the real product -- and nothing could
have caught it.  It was inferred from footprint library names, was entirely
self-consistent, and violated no electrical rule.  The only thing that can catch
a wrong mechanical decision is a stated right one.

**Physical sanity** (``courtyard_overlap``, ``outside_board``,
``footprint_provenance``) is the placer's own arithmetic, restated as rules so a
layout goes through the same gate as everything else.  KiCad's DRC is the
independent authority and catches strictly more, but it needs a board file; these
run on the layout in memory, which is what an optimisation loop can afford to
call every iteration.
"""
from __future__ import annotations

import math

from bdgen.layout.geometry import Box
from bdgen.model import Severity
from bdgen.rules import Rule


def _layout(ctx):
    """The layout and its geometry context, or ``(None, None)``."""
    return ctx.get("layout"), ctx.get("layout_ctx")


class EdgeAssignment(Rule):
    id = "layout.edge_assignment"
    description = "Every part in a declared edge group sits on that edge"
    severity = Severity.ERROR

    #: how far a courtyard may sit from its declared edge before it is not
    #: really on that edge any more.  Generous: the point is to catch a part on
    #: the *wrong* edge, not to police millimetres.
    TOLERANCE_MM = 12.0

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return

        u = layout.board.usable
        for ref, (edge, group) in sorted(cons.assignments(lctx).items()):
            p = layout.placements.get(ref)
            if p is None:
                yield self.err(
                    "%s is in edge group %r but has no placement"
                    % (ref, group), refs=(ref,),
                    fix={"action": "place_on_edge", "ref": ref, "edge": edge})
                continue
            box = lctx.keepout_box(p)
            gap = {"left": box.x0 - u.x0, "right": u.x1 - box.x1,
                   "top": box.y0 - u.y0, "bottom": u.y1 - box.y1}[edge]
            if gap > self.TOLERANCE_MM:
                nearest = min(
                    (("left", box.x0 - u.x0), ("right", u.x1 - box.x1),
                     ("top", box.y0 - u.y0), ("bottom", u.y1 - box.y1)),
                    key=lambda kv: kv[1])
                yield self.err(
                    "%s (group %r) should be on the %s edge but sits %.1f mm "
                    "from it; its nearest edge is %s at %.1f mm"
                    % (ref, group, edge, gap, nearest[0], nearest[1]),
                    refs=(ref,),
                    fix={"action": "place_on_edge", "ref": ref, "edge": edge,
                         "group": group},
                    data={"declared_edge": edge, "gap_mm": round(gap, 3),
                          "nearest_edge": nearest[0]})


class ProximityRule(Rule):
    id = "layout.proximity"
    description = "Declared close-coupled pairs stay within their distance"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        for pr in getattr(cons, "proximity", ()):
            pa = layout.placements.get(pr.a)
            pb = layout.placements.get(pr.b)
            if pa is None or pb is None:
                missing = pr.a if pa is None else pr.b
                yield self.warn(
                    "proximity %s-%s cannot be checked: %s is not placed"
                    % (pr.a, pr.b, missing), refs=(missing,))
                continue
            d = _box_gap(lctx.keepout_box(pa), lctx.keepout_box(pb))
            if d > pr.max_mm:
                yield self.err(
                    "%s and %s are %.1f mm apart; declared maximum is %.1f mm"
                    % (pr.a, pr.b, d, pr.max_mm), refs=(pr.a, pr.b),
                    fix={"action": "move_closer", "refs": [pr.a, pr.b],
                         "max_mm": pr.max_mm},
                    data={"actual_mm": round(d, 2), "max_mm": pr.max_mm,
                          "note": pr.note})


class MatchedDistanceRule(Rule):
    id = "layout.matched_distance"
    description = "Pairs declared matched have equal separation"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        for md in getattr(cons, "matched", ()):
            got = []
            for a, b in md.pairs:
                d = _pad_distance(design, lctx, layout, a, b)
                if d is None:
                    yield self.warn(
                        "matched set cannot be checked: no shared net between "
                        "%s and %s, or one is unplaced" % (a, b),
                        refs=(a, b))
                    got = []
                    break
                got.append(((a, b), d))
            if len(got) < 2:
                continue
            lo = min(d for _p, d in got)
            hi = max(d for _p, d in got)
            if hi - lo > md.tolerance_mm:
                detail = ", ".join("%s-%s %.2f" % (p[0], p[1], d)
                                   for p, d in got)
                yield self.err(
                    "matched distances differ by %.2f mm (tolerance %.2f): %s"
                    % (hi - lo, md.tolerance_mm, detail),
                    refs=tuple(r for p, _d in got for r in p),
                    fix={"action": "equalise_distances",
                         "pairs": [list(p) for p, _d in got],
                         "tolerance_mm": md.tolerance_mm},
                    data={"spread_mm": round(hi - lo, 3),
                          "distances_mm": {"%s-%s" % p: round(d, 3)
                                           for p, d in got},
                          "note": md.note})


def _pad_distance(design, lctx, layout, a: str, b: str):
    """Closest pad-to-pad distance between two parts on a net they share."""
    from bdgen.layout import geometry as geo
    pa = layout.placements.get(a)
    pb = layout.placements.get(b)
    if pa is None or pb is None:
        return None
    best = None
    for net in design.nets.values():
        refs = {c.ref for c in net.connections}
        if a not in refs or b not in refs:
            continue
        for ca in (c for c in net.connections if c.ref == a):
            pad_a = lctx.pads.get(a, {}).get(ca.pin)
            if pad_a is None:
                continue
            ax, ay = geo.transform(pad_a.x, pad_a.y, pa.x, pa.y, pa.rotation,
                                   pa.flipped)
            for cb in (c for c in net.connections if c.ref == b):
                pad_b = lctx.pads.get(b, {}).get(cb.pin)
                if pad_b is None:
                    continue
                bx, by = geo.transform(pad_b.x, pad_b.y, pb.x, pb.y,
                                       pb.rotation, pb.flipped)
                d = math.hypot(ax - bx, ay - by)
                if best is None or d < best:
                    best = d
    return best


class BetweenRule(Rule):
    id = "layout.between"
    description = "A part declared between two others lies on that segment"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        from bdgen.layout import cost as K

        items = [(bt.ref, bt.a, bt.b, bt.bias)
                 for bt in getattr(cons, "between", ())]
        if not items:
            return
        st = K.PlacementState(lctx, layout)
        K.build_between(st, items)
        limits = {(bt.ref, bt.a, bt.b): bt for bt in cons.between}
        for ref, a, b, d in K.between_distances(st):
            bt = limits.get((ref, a, b))
            if bt is None or d <= bt.max_mm:
                continue
            yield self.err(
                "%s should sit between %s and %s but is %.1f mm off that "
                "line; declared maximum is %.1f mm"
                % (ref, a, b, d, bt.max_mm), refs=(ref, a, b),
                fix={"action": "move_between", "ref": ref, "a": a, "b": b,
                     "max_mm": bt.max_mm},
                data={"offset_mm": round(d, 2), "max_mm": bt.max_mm,
                      "note": bt.note})


class RegionContainment(Rule):
    id = "layout.region"
    description = "Parts assigned to a region stay inside it"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        from bdgen.layout.geometry import Box
        for reg in getattr(cons, "regions", ()):
            rx0, ry0, rx1, ry1 = reg.box(layout.board)
            rbox = Box(rx0, ry0, rx1, ry1)
            for ref in reg.refs:
                p = layout.placements.get(ref)
                if p is None:
                    continue
                box = lctx.keepout_box(p)
                if rbox.contains(box):
                    continue
                out = max(rx0 - box.x0, box.x1 - rx1, ry0 - box.y0,
                          box.y1 - ry1)
                yield self.err(
                    "%s is assigned to region %r but sits %.1f mm outside it"
                    % (ref, reg.name, out), refs=(ref,),
                    fix={"action": "move_into_region", "ref": ref,
                         "region": reg.name},
                    data={"overhang_mm": round(out, 2), "note": reg.note})


class BlockRegion(Rule):
    id = "layout.block_region"
    description = ("Every functional block's parts stay inside the region the "
                   "floorplanner gave the block")
    severity = Severity.WARNING

    #: How far a courtyard may sit outside its block's region before it counts.
    #: A region is derived from the schematic grouping rather than declared, and
    #: it is a *bound* the placer trades against wirelength and the declared
    #: constraints -- so sub-millimetre overhang is the term doing its job at
    #: the boundary, not a finding.
    TOLERANCE_MM = 1.0

    #: One violation per block, not per part.  On this board 80 of 310 assigned
    #: parts sit outside their region after constraint repair; 80 warnings would
    #: bury the eleven other layout rules, and the useful question is not "which
    #: 0402" but "which block did the floorplan fail to hold together".
    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        fp = getattr(lctx, "floorplan", None)
        if fp is None or not getattr(fp, "regions", None):
            return          # no floorplan ran: nothing was asserted, D-048

        by_block = {}
        for ref, name in sorted(fp.of_ref.items()):
            p = layout.placements.get(ref)
            box = fp.regions.get(name)
            if p is None or box is None:
                continue
            k = lctx.keepout_box(p)
            out = max(box.x0 - k.x0, k.x1 - box.x1,
                      box.y0 - k.y0, k.y1 - box.y1)
            if out > self.TOLERANCE_MM:
                by_block.setdefault(name, []).append((ref, out))

        for name in sorted(by_block):
            hits = sorted(by_block[name], key=lambda t: -t[1])
            total = len(fp.members.get(name, ())) or 1
            yield self.warn(
                "functional block %r left %d of its %d parts outside its "
                "floorplan region, worst %s by %.1f mm"
                % (name, len(hits), total, hits[0][0], hits[0][1]),
                refs=tuple(r for r, _o in hits[:8]),
                fix={"action": "move_into_region", "block": name,
                     "refs": [r for r, _o in hits]},
                data={"block": name, "outside": len(hits), "members": total,
                      "worst_mm": round(hits[0][1], 2),
                      "region_mm": [round(v, 2)
                                    for v in fp.regions[name].as_tuple()]})


class EdgeGroupsOpposite(Rule):
    id = "layout.edge_groups_opposite"
    description = "Groups declared opposite end up on opposite edges"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        from bdgen.layout.constraints import opposite_edge

        for a, b in cons.opposite:
            try:
                ga, gb = cons.group(a), cons.group(b)
            except KeyError as exc:
                yield self.err("declared opposite pair references %s" % exc)
                continue
            if gb.edge != opposite_edge(ga.edge):
                yield self.err(
                    "groups %r and %r are declared opposite but are on the %s "
                    "and %s edges" % (a, b, ga.edge, gb.edge),
                    fix={"action": "set_edge", "group": b,
                         "edge": opposite_edge(ga.edge)},
                    data={"a": a, "a_edge": ga.edge, "b": b,
                          "b_edge": gb.edge})
                continue

            # the declaration agrees; check the layout actually realised it
            ca = _group_centroid(cons, lctx, layout, ga)
            cb = _group_centroid(cons, lctx, layout, gb)
            if ca is None or cb is None:
                continue
            along = 0 if ga.edge in ("left", "right") else 1
            span = (layout.board.usable.w if along == 0
                    else layout.board.usable.h)
            separation = abs(ca[along] - cb[along])
            if separation < 0.5 * span:
                yield self.warn(
                    "groups %r and %r are declared opposite and are on "
                    "opposite edges, but their centroids are only %.1f mm "
                    "apart across a %.1f mm board"
                    % (a, b, separation, span),
                    data={"separation_mm": round(separation, 2),
                          "span_mm": round(span, 2)})


def _group_centroid(cons, lctx, layout, group):
    pts = []
    for ref in cons.members(lctx, group):
        p = layout.placements.get(ref)
        if p is None:
            continue
        box = lctx.keepout_box(p)
        pts.append((box.cx, box.cy))
    if not pts:
        return None
    return (sum(q[0] for q in pts) / len(pts),
            sum(q[1] for q in pts) / len(pts))


class EdgeGroupFit(Rule):
    id = "layout.edge_group_fit"
    description = "A declared edge group fits along the edge it asks for"
    severity = Severity.ERROR

    def check(self, design, ctx):
        _layout_obj, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if lctx is None or cons is None:
            return
        from bdgen.layout import constraints as cmod

        for group in cons.edge_groups:
            _plan, problems = cmod.plan_edge(
                lctx, group, cons.members(lctx, group))
            for msg in problems:
                yield self.err(
                    msg, fix={"action": "shrink_group_or_grow_board",
                              "group": group.name, "edge": group.edge},
                    data={"group": group.name, "edge": group.edge})

        for grp, ref in cons.missing(lctx):
            yield self.warn(
                "edge group %r names %s, which is not in the design"
                % (grp, ref), refs=(ref,),
                fix={"action": "remove_from_group", "group": grp, "ref": ref})
        for ref, first, second in cons.duplicates(lctx):
            yield self.err(
                "%s is claimed by edge groups %r and %r"
                % (ref, first, second), refs=(ref,),
                fix={"action": "remove_from_group", "group": second,
                     "ref": ref})


class DomainSeparation(Rule):
    id = "layout.domain_separation"
    description = "Declared functional domains keep their distance"
    severity = Severity.WARNING

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        cons = ctx.get("constraints")
        if layout is None or lctx is None or cons is None:
            return
        if not cons.domain_separation:
            return
        from bdgen.layout import graph as gmod

        domains = ctx.get("domains") or gmod.infer_domains(lctx)
        for sep in cons.domain_separation:
            worst = None
            for ref_a, dom_a in sorted(domains.items()):
                if dom_a != sep.a:
                    continue
                pa = layout.placements.get(ref_a)
                if pa is None:
                    continue
                box_a = lctx.keepout_box(pa)
                for ref_b, dom_b in sorted(domains.items()):
                    if dom_b != sep.b:
                        continue
                    pb = layout.placements.get(ref_b)
                    if pb is None:
                        continue
                    box_b = lctx.keepout_box(pb)
                    d = _box_gap(box_a, box_b)
                    if worst is None or d < worst[0]:
                        worst = (d, ref_a, ref_b)
            if worst is not None and worst[0] < sep.min_mm:
                yield self.warn(
                    "%s and %s domains come within %.1f mm (want >= %.1f): "
                    "%s and %s" % (sep.a, sep.b, worst[0], sep.min_mm,
                                   worst[1], worst[2]),
                    refs=(worst[1], worst[2]),
                    fix={"action": "separate_domains", "a": sep.a,
                         "b": sep.b, "min_mm": sep.min_mm},
                    data={"actual_mm": round(worst[0], 2),
                          "required_mm": sep.min_mm, "note": sep.note})


def _box_gap(a, b) -> float:
    """Edge-to-edge distance between two boxes; 0 when they touch or overlap."""
    dx = max(a.x0 - b.x1, b.x0 - a.x1, 0.0)
    dy = max(a.y0 - b.y1, b.y0 - a.y1, 0.0)
    return math.hypot(dx, dy)


class CourtyardOverlap(Rule):
    id = "layout.courtyard_overlap"
    description = "No two courtyards on the same side may overlap"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        from bdgen.layout import cost as K

        st = K.PlacementState(lctx, layout)
        _total, pairs = K.overlap_area(st, per_pair=True)
        for a, b, area in sorted(pairs, key=lambda t: -t[2])[:40]:
            yield self.err(
                "courtyards of %s and %s overlap by %.3f mm2" % (a, b, area),
                refs=(a, b),
                fix={"action": "separate", "refs": [a, b]},
                data={"overlap_mm2": round(area, 4)})


#: How far an edge-launch connector may legitimately sit outside the outline.
#: The Samtec end-launch used here has a courtyard reaching 10.7 mm behind its
#: origin -- the connector body and its mating cable boot -- so 8 mm flagged
#: every correctly placed one. 12 mm covers a standard SMA end-launch; a part
#: further out than that is genuinely misplaced.
BODY_ALLOWANCE_MM = 12.0


#: Slack on the board-outline comparison, in mm. Placements are produced by
#: floating-point arithmetic and snapped to a grid, so exact equality with the
#: outline or the margin is a coin toss. Well below any fabrication tolerance:
#: no fabricator holds an outline to a micron.
EDGE_TOLERANCE_MM = 1e-6


class OutsideBoard(Rule):
    id = "layout.outside_board"
    description = "Every courtyard stays inside the board outline and margin"
    severity = Severity.ERROR

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        cons = ctx.get("constraints")
        # A part in a flush group is *meant* to overhang: an end-launch
        # connector body clamps the board edge. Reporting those as errors makes
        # the rule fire on every correct edge-launch board, which is how a rule
        # gets switched off. They are still checked -- against the outline plus
        # a connector-body allowance rather than the margin -- so a genuinely
        # off-board part is still caught.
        flush = set()
        if cons is not None:
            for grp in getattr(cons, "edge_groups", ()):
                if getattr(grp, "flush", False):
                    flush.update(cons.members(lctx, grp))

        u = layout.board.usable
        outline = Box(0.0, 0.0, layout.board.width_mm, layout.board.height_mm)
        allowed = outline.grow(BODY_ALLOWANCE_MM)
        for ref, p in sorted(layout.placements.items()):
            box = lctx.keepout_box(p)
            if ref in flush:
                if allowed.contains(box):
                    continue
                out = max(allowed.x0 - box.x0, box.x1 - allowed.x1,
                          allowed.y0 - box.y0, box.y1 - allowed.y1)
                yield self.warn(
                    "%s is an edge-launch part but extends %.2f mm beyond the "
                    "outline plus its connector body" % (ref, out),
                    refs=(ref,), data={"overhang_mm": round(out, 3)})
                continue
            if u.contains(box):
                continue
            out = max(u.x0 - box.x0, box.x1 - u.x1,
                      u.y0 - box.y0, box.y1 - u.y1)
            # A courtyard that lands exactly on the margin is inside it. Box
            # containment is a strict comparison, so a part the placer put at
            # precisely y = margin failed it on floating-point representation
            # alone and reported "extends 0.00 mm outside the usable board
            # area" -- an error whose own message states it is not one. It fired
            # on one seed in three, which is the worst frequency for a false
            # positive: often enough to be noise, rare enough to look real.
            if out <= EDGE_TOLERANCE_MM:
                continue
            yield self.err(
                "%s courtyard extends %.2f mm outside the usable board area"
                % (ref, out), refs=(ref,),
                fix={"action": "move_inside", "ref": ref},
                data={"overhang_mm": round(out, 3), "locked": p.locked})


class BottomSideThruHole(Rule):
    id = "layout.bottom_side_thru_hole"
    description = ("No through-hole part sits on the bottom side, where it "
                    "must survive a second reflow pass upside down")
    severity = Severity.WARNING

    #: This deliberately does not model part mass and a fall-risk threshold
    #: in grams -- there is no measured or sourced figure for that, and
    #: inventing one would be exactly the mistake ``calibration.py`` exists
    #: to catch: a plausible-looking constant with no recorded conditions.
    #: A through-hole pad is a real, well-established risk marker on its
    #: own -- wave-soldered or hand-soldered after reflow, not surface-
    #: tensioned by the same paste that holds an SMD part in place through
    #: a second thermal cycle -- so this checks that instead of a number.
    def check(self, design, ctx):
        from bdgen.layout.model import BOTTOM
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        found = []
        for ref, p in sorted(layout.placements.items()):
            if p.side != BOTTOM:
                continue
            g = lctx.geom.get(ref)
            if g is not None and not g.smd_only:
                found.append(ref)
        if found:
            yield self.warn(
                "%d bottom-side part(s) have through-hole pads and must "
                "survive a second reflow pass upside down: %s%s"
                % (len(found), ", ".join(found[:10]),
                   "..." if len(found) > 10 else ""),
                refs=tuple(found[:20]),
                fix={"action": "review_bottom_side_thru_hole", "refs": found},
                data={"count": len(found)})


class FiducialCoverage(Rule):
    id = "layout.fiducial_coverage"
    description = "The board declares enough global fiducials for optical alignment"
    severity = Severity.WARNING

    #: Three non-collinear fiducials is the standard minimum for a
    #: pick-and-place machine to correct for board rotation as well as
    #: offset; two only fixes translation.
    MIN_FIDUCIALS = 3

    def check(self, design, ctx):
        n = sum(1 for inst in design.instances.values()
                if (inst.footprint or inst.part.footprint)
                .startswith("Fiducial:"))
        if n < self.MIN_FIDUCIALS:
            yield self.warn(
                "%d global fiducial(s) declared; %d is the usual minimum "
                "for optical rotation-and-offset alignment"
                % (n, self.MIN_FIDUCIALS),
                fix={"action": "add_fiducials",
                     "need": self.MIN_FIDUCIALS - n},
                data={"have": n, "want": self.MIN_FIDUCIALS})


class CourtyardPlausibility(Rule):
    id = "layout.courtyard_plausibility"
    description = ("A courtyard is not wildly larger than the pads it "
                    "encloses -- catches a module outline mistaken for a "
                    "component body")
    severity = Severity.WARNING

    #: Real footprints across this project's own boards top out at 2.42x
    #: (a uTFBGA package's courtyard margin). The bug this rule exists to
    #: catch -- a SO-DIMM socket's *module outline* used as its courtyard --
    #: measured 1915 mm2 against a corrected component courtyard of 518 mm2,
    #: a 3.7x ratio on the corrected number alone and far higher against the
    #: true component body. 4x leaves every real footprint on this board
    #: alone and would still have caught that one at the time.
    MAX_RATIO = 4.0

    def check(self, design, ctx):
        _layout_obj, lctx = _layout(ctx)
        if lctx is None:
            return
        seen = set()
        for ref, g in sorted(lctx.geom.items()):
            if g.name in seen or g.provenance != "kicad_mod":
                continue
            seen.add(g.name)
            if g.body.area <= 0.0 or g.courtyard.area <= 0.0:
                continue        # nothing to compare; FootprintProvenance
                                 # already reports a missing courtyard/body
            ratio = g.courtyard.area / g.body.area
            if ratio > self.MAX_RATIO:
                yield self.warn(
                    "%s courtyard is %.1fx its body area (%.1f mm2 vs "
                    "%.1f mm2) -- check it is not a module outline or "
                    "board-level footprint standing in for one part"
                    % (g.name, ratio, g.courtyard.area, g.body.area),
                    refs=(ref,),
                    data={"courtyard_mm2": round(g.courtyard.area, 2),
                          "body_mm2": round(g.body.area, 2),
                          "ratio": round(ratio, 2)})


class FootprintProvenance(Rule):
    id = "layout.footprint_provenance"
    description = "No layout may rest on estimated footprint geometry"
    severity = Severity.ERROR

    def check(self, design, ctx):
        _layout_obj, lctx = _layout(ctx)
        if lctx is None:
            return
        for name, refs in lctx.estimated_footprints():
            yield self.err(
                "footprint %s could not be read; its courtyard is a 1 x 1 mm "
                "placeholder, used by %d part(s): %s"
                % (name, len(refs), ", ".join(refs[:6])),
                refs=tuple(refs[:8]),
                fix={"action": "resolve_footprint", "footprint": name})
        for net, ref, pin in lctx.missing_pads()[:20]:
            yield self.err(
                "%s pin %s is on net %s but its footprint has no such pad"
                % (ref, pin, net), refs=(ref,), nets=(net,),
                fix={"action": "fix_footprint_pinout", "ref": ref,
                     "pin": pin})


class EnclosureHeight(Rule):
    id = "layout.enclosure_height"
    description = "No part stands taller than the declared enclosure clearance"
    severity = Severity.ERROR

    #: Reported once, not per part -- the sheer number of "unknown" parts
    #: (every footprint the height table has no pattern for) is itself the
    #: finding, and 400 identical warnings would bury it rather than state it.
    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        limit = getattr(lctx.board, "enclosure_height_mm", None)
        if limit is None:
            return          # nothing declared; nothing to check

        over, unknown = [], []
        for ref, p in sorted(layout.placements.items()):
            h, source = lctx.height.get(ref, (0.0, "unknown"))
            if source == "unknown":
                unknown.append(ref)
                continue
            if h > limit:
                over.append((ref, h))
        for ref, h in over:
            yield self.err(
                "%s stands %.2f mm tall, over the %.2f mm enclosure "
                "clearance" % (ref, h, limit),
                refs=(ref,),
                fix={"action": "lower_profile_or_relocate", "ref": ref,
                     "height_mm": round(h, 3), "limit_mm": limit},
                data={"height_mm": round(h, 3), "limit_mm": limit})
        if unknown:
            yield self.warn(
                "%d part(s) have no height data and were not checked "
                "against the %.2f mm enclosure clearance: %s%s"
                % (len(unknown), limit, ", ".join(unknown[:8]),
                   "..." if len(unknown) > 8 else ""),
                refs=tuple(unknown[:20]),
                data={"unknown_count": len(unknown), "limit_mm": limit})


class KeepoutRule(Rule):
    id = "layout.keepout"
    description = ("No courtyard intrudes a mechanical keepout, and every "
                   "shield-can member sits under its own can")
    severity = Severity.ERROR

    #: How many of each kind of violation to report before stopping.  A
    #: placement that has never seen the keepouts can put a hundred parts on
    #: them, and a hundred identical errors is a wall, not a finding.
    LIMIT = 25

    def _features(self, ctx, lctx):
        """The declared features, from the rule context or the layout one.

        Both routes exist on purpose.  ``bdgen.layout.mechanical.attach()``
        puts them on the layout context, which is where the placer and the
        legaliser read them, so checking that object is checking the thing
        that was actually enforced.  The rule context is the route for a
        caller that wants to check a *declaration* against a layout the
        features were never applied to -- which is the before half of a
        before/after measurement, and the case where this rule has the most
        to say.
        """
        return ctx.get("mechanical") or getattr(lctx, "mechanical", None)

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return
        mech = self._features(ctx, lctx)
        if mech is None:
            return
        mech.resolve(lctx)

        boxes = {ref: lctx.keepout_box(p)
                 for ref, p in sorted(layout.placements.items())}
        sides = {ref: p.side for ref, p in layout.placements.items()}

        # -- plain keepouts: mounting holes, standoffs, anything declared ---
        plain = list(mech.hole_keepouts()) + list(mech.keepouts)
        found = []
        for k in plain:
            for ref, box in boxes.items():
                if not k.applies_to(ref, sides.get(ref, "top")):
                    continue
                area = k.box.overlap(box)
                if area > 1e-9:
                    found.append((area, ref, k))
        # worst first: the part buried deepest in a mounting hole is the one
        # to look at, and it is not necessarily the first one enumerated
        for area, ref, k in sorted(found, key=lambda t: -t[0])[:self.LIMIT]:
            p = layout.placements[ref]
            yield self.err(
                "%s courtyard intrudes keepout %r by %.3f mm2 (%s, %s)"
                % (ref, k.name, area, k.shape,
                   "locked placement" if p.locked else "placer output"),
                refs=(ref,),
                fix={"action": "clear_keepout", "ref": ref,
                     "keepout": k.name,
                     "exit_mm": _shortest_exit(boxes[ref], k.box)},
                data={"intrusion_mm2": round(area, 4),
                      "keepout_box_mm": [round(v, 3)
                                         for v in k.box.as_tuple()],
                      "locked": p.locked, "note": k.note})
        if len(found) > self.LIMIT:
            yield self.warn(
                "%d further keepout intrusion(s) not listed"
                % (len(found) - self.LIMIT))

        # -- shield cans: members in, everyone else out --------------------
        for can in mech.cans:
            members = set(can.resolved())
            if can.contain:
                for ref in sorted(members):
                    box = boxes.get(ref)
                    if box is None:
                        yield self.warn(
                            "shield can %r names %s, which has no placement"
                            % (can.name, ref), refs=(ref,))
                        continue
                    if can.box.contains(box):
                        continue
                    out = max(can.box.x0 - box.x0, box.x1 - can.box.x1,
                              can.box.y0 - box.y0, box.y1 - can.box.y1)
                    fits = (box.w <= can.box.w + 1e-9
                            and box.h <= can.box.h + 1e-9)
                    yield self.err(
                        "%s is inside shield can %r and sits %.2f mm outside "
                        "it%s" % (ref, can.name, out,
                                  "" if fits else "; its courtyard is larger "
                                  "than the can, so no position satisfies "
                                  "this"),
                        refs=(ref,),
                        fix={"action": ("move_into_can" if fits
                                        else "resize_can"),
                             "ref": ref, "can": can.name},
                        data={"overhang_mm": round(out, 3),
                              "courtyard_mm": [round(box.w, 2),
                                               round(box.h, 2)],
                              "can_mm": [round(can.box.w, 2),
                                         round(can.box.h, 2)],
                              "note": can.note})
            if not can.exclusive:
                continue
            intruders = []
            for ref, box in boxes.items():
                if ref in members:
                    continue
                if can.layers != "both" and sides.get(ref, "top") != \
                        can.layers:
                    continue
                area = can.box.overlap(box)
                if area > 1e-9:
                    intruders.append((ref, area))
            for ref, area in sorted(intruders,
                                    key=lambda t: -t[1])[:self.LIMIT]:
                yield self.err(
                    "%s is not a member of shield can %r but %.3f mm2 of its "
                    "courtyard is under it" % (ref, can.name, area),
                    refs=(ref,),
                    fix={"action": "clear_shield_can", "ref": ref,
                         "can": can.name,
                         "exit_mm": _shortest_exit(boxes[ref], can.box)},
                    data={"intrusion_mm2": round(area, 4),
                          "can_members": sorted(members),
                          "note": can.note})
            if len(intruders) > self.LIMIT:
                yield self.warn(
                    "%d further part(s) under shield can %r not listed"
                    % (len(intruders) - self.LIMIT, can.name))


def _shortest_exit(box, keep) -> list:
    """``[dx, dy]`` moving ``box`` clear of ``keep`` by the shorter route.

    Same choice :func:`bdgen.layout.cost.keepout_exit` makes, so a fix hint
    a model acts on and the displacement the legaliser would apply agree.
    """
    right = keep.x1 - box.x0
    left = keep.x0 - box.x1
    down = keep.y1 - box.y0
    up = keep.y0 - box.y1
    dx = right if box.cx >= keep.cx else left
    dy = down if box.cy >= keep.cy else up
    if abs(dx) <= abs(dy):
        return [round(dx, 3), 0.0]
    return [0.0, round(dy, 3)]


#: IPC-2221B constants for ``I = k * dT^0.44 * A^0.725``, with ``A`` the
#: conductor cross-section in mil^2 and ``dT`` the permitted temperature rise.
#: External layers dissipate into air, internal ones only into the laminate,
#: hence half the constant.
IPC2221_K_EXTERNAL = 0.048
IPC2221_K_INTERNAL = 0.024

#: Permitted rise in degrees C. 10 K is the conventional design figure; 20 K is
#: what a datasheet usually means by "maximum".
DEFAULT_RISE_K = 10.0

#: 1 oz copper. IPC works in mils, so the conversion lives here.
UM_PER_MIL = 25.4


def ipc2221_width_mm(current_a: float, copper_um: float,
                     rise_k: float = DEFAULT_RISE_K,
                     external: bool = False) -> float:
    """Minimum trace width for a current, by IPC-2221B.

    Inverts ``I = k * dT^0.44 * A^0.725`` for the cross-section, then divides by
    the copper thickness.

    IPC-2221B rather than the newer IPC-2152 deliberately: 2152 accounts for
    board thermal conductivity and copper area and gives *wider* allowances, so
    using it would need data this framework does not have (plane coverage near
    the trace) and would be less conservative on the strength of an assumption.
    A rule that is too strict tells you to look; one that is too lax does not.

    ``external=False`` by default, because before routing nothing knows which
    layer a net will land on, and the internal constant is the safe half.
    """
    if current_a <= 0.0 or copper_um <= 0.0:
        return 0.0
    k = IPC2221_K_EXTERNAL if external else IPC2221_K_INTERNAL
    area_mil2 = (current_a / (k * rise_k ** 0.44)) ** (1.0 / 0.725)
    thickness_mil = copper_um / UM_PER_MIL
    return (area_mil2 / thickness_mil) * 0.0254


class TraceAmpacity(Rule):
    id = "layout.trace_ampacity"
    description = "Every rail's track width carries its declared current"
    severity = Severity.ERROR

    def check(self, design, ctx):
        widths = ctx.get("track_widths")
        stack = ctx.get("stackup")
        if not widths:
            return
        copper_um = 35.0
        external = False
        if stack is not None and getattr(stack, "layers", None):
            copper_um = min(l.copper_um for l in stack.layers
                            if getattr(l, "copper_um", 0)) or 35.0
        rise = float(ctx.get("thermal_rise_k", DEFAULT_RISE_K))

        for name, net in sorted(design.nets.items()):
            if not net.connections:
                continue
            rail = design.rails.get(name)
            declared = sum(l.current_ma for l in design.loads
                           if l.rail == name)
            # A rail's own budget is what its regulator can deliver, so it is
            # the current the copper must survive -- a fault or a transient will
            # take it there whatever the steady-state loads add up to. Fall back
            # on the summed loads when no budget is stated.
            current_ma = max(float(rail.budget_ma) if rail else 0.0, declared)
            if current_ma <= 0.0:
                continue

            cls = "Default" if net.net_class == "default" else net.net_class
            have = widths.get(cls, widths.get(net.net_class))
            if have is None:
                continue
            need = ipc2221_width_mm(current_ma / 1000.0, copper_um, rise,
                                    external)
            if have + 1e-9 >= need:
                continue
            yield self.err(
                "%s carries %.0f mA on a %.3f mm track in net class %r; "
                "IPC-2221B wants %.3f mm at %.0f K rise on %s copper"
                % (name, current_ma, have, cls, need, rise,
                   "%.0f um" % copper_um),
                nets=(name,),
                fix={"action": "widen_track", "net": name, "net_class": cls,
                     "have_mm": round(have, 4), "need_mm": round(need, 4)},
                data={"current_ma": current_ma, "have_mm": round(have, 4),
                      "need_mm": round(need, 4), "rise_k": rise,
                      "copper_um": copper_um, "external": external,
                      "standard": "IPC-2221B"})


class OrientationConsistency(Rule):
    id = "layout.orientation_consistency"
    description = "Identical parts share an orientation where they can"
    severity = Severity.WARNING

    #: below this many instances of a footprint, a mixed orientation is not a
    #: line-setup problem, it is two parts
    MIN_GROUP = 8

    #: fraction of a group that must share the dominant orientation
    AGREEMENT = 0.7

    def check(self, design, ctx):
        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return

        groups = {}
        for ref, p in layout.placements.items():
            if p.locked:
                continue
            inst = design.instances.get(ref)
            if inst is None:
                continue
            fp = inst.footprint or inst.part.footprint
            groups.setdefault(fp, []).append(p.rotation % 360.0)

        for fp, rots in sorted(groups.items()):
            if len(rots) < self.MIN_GROUP:
                continue
            counts = {}
            for r in rots:
                counts[r] = counts.get(r, 0) + 1
            dominant, n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            share = n / len(rots)
            if share >= self.AGREEMENT:
                continue
            yield self.warn(
                "%d x %s at %d different orientations, most common %.0f deg "
                "on only %.0f%%: a pick-and-place line calibrates rotational "
                "offset per orientation, and AOI and rework both get harder"
                % (len(rots), fp.split(":")[-1], len(counts), dominant,
                   100 * share),
                fix={"action": "align_orientations", "footprint": fp,
                     "to_degrees": dominant},
                data={"count": len(rots), "orientations": len(counts),
                      "dominant_deg": dominant,
                      "agreement": round(share, 3),
                      "histogram": {str(k): v for k, v in sorted(
                          counts.items())}})


#: Manufacturer and series tokens that appear in KiCad footprint library
#: names. Not exhaustive and not meant to be: the rule below only fires when
#: *both* the part identity and the footprint name a token from this list and
#: they disagree, so a token missing from it costs a missed check, never a false
#: alarm.
_PACKAGE_TOKENS = (
    "Fordahl", "Abracon", "ABLNO", "ASE", "ECS", "IQD", "Rakon",
    "Molex", "Amphenol", "Samtec", "Hirose", "JST", "Harwin", "TE_",
    "Wurth", "CUI", "Kycon", "Phoenix", "Weidmuller",
    "Micron", "Microchip", "Winbond", "ISSI", "Alliance",
    "Kingbright", "Bourns", "Yageo", "Murata", "TDK", "Vishay", "Panasonic",
)


class FootprintPackage(Rule):
    id = "layout.footprint_package"
    description = "A footprint must not contradict the part it belongs to"
    severity = Severity.WARNING

    def check(self, design, ctx):
        """Catch a footprint from a different manufacturer's package.

        This exists because three separate checks all passed over a real defect.
        ``Y1`` on this board carries the value ``ABLNO-V 100 MHz TCVCXO`` -- an
        Abracon part -- on the footprint
        ``Oscillator_SMD_Fordahl_DFAS3-4Pin_9.1x7.2mm``. Its pins came from a
        KiCad symbol, so ``bdgen references`` reported it verified. The
        ``.kicad_mod`` exists and parses, so ``layout.footprint_provenance``
        passed. The pad count matches the pin count, so
        ``footprints.resolve()`` had nothing to substitute.

        Every check verified *provenance* or *existence*. None verified
        *correspondence* -- that the footprint is the footprint of the part named
        beside it. That is the same class of error as the VSC8552, assumed a
        100-pin QFN and actually a 256-ball BGA, and as D-007's ball map: both
        were found by a person reading a datasheet, not by a rule.

        Deliberately narrow. It fires only when the part identity and the
        footprint name *both* contain a known manufacturer or series token and
        those disagree, which on this design is one finding and no false
        alarms across 387 parts. A generic footprint (an 0402 on ``C_0402``)
        names no vendor and is not flagged, correctly -- a chip capacitor has no
        manufacturer-specific package.
        """
        for ref, inst in sorted(design.instances.items()):
            fp = inst.footprint or inst.part.footprint or ""
            if not fp:
                continue
            identity = "%s %s" % (inst.part.mpn or "", inst.value or "")
            fp_tokens = {t for t in _PACKAGE_TOKENS if t.lower() in fp.lower()}
            id_tokens = {t for t in _PACKAGE_TOKENS
                         if t.lower() in identity.lower()}
            if not fp_tokens or not id_tokens:
                continue
            if fp_tokens & id_tokens:
                continue
            yield self.warn(
                "%s is %r but sits on footprint %s: the part names %s and the "
                "footprint names %s, so the package geometry belongs to a "
                "different part"
                % (ref, identity.strip(), fp.split(":")[-1],
                   "/".join(sorted(id_tokens)), "/".join(sorted(fp_tokens))),
                refs=(ref,),
                fix={"action": "correct_footprint", "ref": ref,
                     "footprint": fp, "part": identity.strip()},
                data={"part_tokens": sorted(id_tokens),
                      "footprint_tokens": sorted(fp_tokens),
                      "footprint": fp})


class CanClearsMechanical(Rule):
    id = "layout.can_clears_mechanical"
    description = "A shield can must not sit over a mounting hole or keepout"
    severity = Severity.ERROR

    def check(self, design, ctx):
        """Catch a declared can overlapping declared mechanical features.

        ``layout.keepout`` checks *parts* against keepouts. Nothing checked the
        cans, and a can is not a part -- it is a metal frame soldered over an
        area, declared in the mechanical model rather than placed by the placer.

        ``can_dac_out0`` overlapped MH1's 8 mm standoff keepout by 0.900 mm2.
        The consequence was not a mechanical error report, because there was no
        rule to make one. It was an *electrical* one, two stages downstream:
        ``preplace_cans`` skips shelf slots that intrude anything mechanical, so
        that can packed its contents differently from its twin, and the declared
        matched-distance requirement on the two DAC channels failed by 3.18 mm
        with all four parts locked and nothing able to repair it.

        Which is the argument for the rule. A 0.9 mm2 overlap is easy to
        dismiss; an unfixable channel mismatch is not, and they were the same
        finding seen from different ends.
        """
        layout, lctx = _layout(ctx)
        mech = ctx.get("mechanical") or (
            getattr(lctx, "mechanical", None) if lctx is not None else None)
        if mech is None:
            return
        plain = list(mech.hole_keepouts()) + list(mech.keepouts)
        for can in getattr(mech, "cans", ()) or ():
            for k in plain:
                area = k.box.overlap(can.box)
                if area <= 1e-9:
                    continue
                yield self.err(
                    "shield can %r overlaps keepout %r by %.3f mm2; a can "
                    "frame is soldered to the board and cannot share it with "
                    "a standoff"
                    % (can.name, k.name, area),
                    fix={"action": "move_can", "can": can.name,
                         "keepout": k.name, "overlap_mm2": round(area, 4)},
                    data={"can": can.name, "keepout": k.name,
                          "overlap_mm2": round(area, 4),
                          "can_box": [can.box.x0, can.box.y0,
                                      can.box.x1, can.box.y1]})


class InterfaceCapacity(Rule):
    id = "layout.interface_capacity"
    description = "Every net crossing a declared interface has a contact"
    severity = Severity.ERROR

    def check(self, design, ctx):
        """Report nets a board-to-board interface could not carry.

        A partition that does not fit its connector is a real finding, and the
        temptation is to resolve it by choosing a bigger connector. On this
        design that would have meant keeping a part class the board does not use:
        the ALPHA15's mezzanine is a card-edge socket, a module standing in it,
        and the largest one with an installed footprint is 2 x 70 = 140
        positions against the 198 a proper ground scheme wants.

        So ``alpha15_carrier`` allocates in priority order -- supplies, then
        differential pairs with their returns, then single-ended lines -- and
        records what is left over instead of raising or silently dropping it.
        Raising would leave a design that cannot be checked or placed at all;
        dropping would leave one that looks complete.

        The 53 nets it cannot carry are not evenly spread, which is the useful
        part: they are almost all ``RF_DAC_P1D*``, the AD9747's 16-bit parallel
        data bus. A ~98-position interface on the real board cannot be carrying a
        32-net parallel DAC bus, so the finding is about the *partition* -- most
        likely that the real module keeps the converters' host and the converters
        on the same side of the connector.
        """
        meta = (design.metadata or {}).get("mezzanine") or {}
        short = meta.get("unallocated") or []
        if not short:
            return
        conns = meta.get("connectors") or {}
        where = ", ".join("%s %s (%d of %d)"
                          % (r, i.get("mpn", "?"), i.get("used", 0),
                             i.get("of", 0))
                          for r, i in sorted(conns.items()))
        groups = {}
        for n in short:
            key = n.rstrip("0123456789").rstrip("_") or n
            groups[key] = groups.get(key, 0) + 1
        top = sorted(groups.items(), key=lambda kv: -kv[1])[:4]
        yield self.err(
            "%d net(s) cross the mezzanine boundary with no contact to carry "
            "them; %s is full. Concentrated in %s"
            % (len(short), where,
               ", ".join("%s (%d)" % (k, v) for k, v in top)),
            nets=tuple(sorted(short)[:8]),
            fix={"action": "reduce_boundary_or_enlarge_interface",
                 "unallocated": sorted(short),
                 "connectors": conns},
            data={"shortfall": len(short), "by_prefix": groups,
                  "connectors": conns})


class DeclaredFeaturesDisjoint(Rule):
    id = "layout.declared_features_disjoint"
    description = "Declared regions, cans and keepouts must not overlap"
    severity = Severity.ERROR

    #: Overlap below this is rounding, not a conflict.
    TOLERANCE_MM2 = 1e-6

    def check(self, design, ctx):
        """Catch two declarations claiming the same board area.

        Every other layout rule takes *parts* as its subject and asks whether a
        part honours a declaration. Nothing asked whether the declarations are
        consistent with each other -- and they are the input, so an inconsistency
        there cannot be fixed by any amount of placement.

        Two instances found it. ``can_dac_out0`` overlapped a mounting-hole
        keepout by 0.900 mm2, which surfaced two stages later as an unfixable
        3.18 mm channel mismatch, because the can packed its contents around the
        intrusion and its twin did not. Then the mezzanine socket's measured
        region overlapped the debug header's region by 38.84 mm2 -- both
        declared, both locked, nothing downstream able to resolve it, and the
        only symptom was courtyard overlap in the finished placement.

        In both cases the declaration was wrong before the optimiser ran. That is
        the cheapest possible moment to say so, and it was going unsaid.

        ``layout.can_clears_mechanical`` covers cans against keepouts and stays,
        because its message is specific and its advice is different. This is the
        general form: every pair of declared areas, whatever their kind.
        """
        cons = ctx.get("constraints")
        layout, lctx = _layout(ctx)
        mech = ctx.get("mechanical") or (
            getattr(lctx, "mechanical", None) if lctx is not None else None)
        board = layout.board if layout is not None else None

        areas = []
        if cons is not None and board is not None:
            for reg in getattr(cons, "regions", ()) or ():
                x0, y0, x1, y1 = reg.box(board)
                areas.append(("region %r" % reg.name, Box(x0, y0, x1, y1)))
        if mech is not None:
            for can in getattr(mech, "cans", ()) or ():
                areas.append(("shield can %r" % can.name, can.box))
            for k in list(getattr(mech, "hole_keepouts", lambda: [])() or []):
                areas.append(("keepout %r" % k.name, k.box))
            for k in getattr(mech, "keepouts", ()) or ():
                areas.append(("keepout %r" % k.name, k.box))

        for i in range(len(areas)):
            name_a, a = areas[i]
            for j in range(i + 1, len(areas)):
                name_b, b = areas[j]
                w = min(a.x1, b.x1) - max(a.x0, b.x0)
                h = min(a.y1, b.y1) - max(a.y0, b.y0)
                if w <= 0.0 or h <= 0.0:
                    continue
                area = w * h
                if area <= self.TOLERANCE_MM2:
                    continue
                yield self.err(
                    "%s and %s overlap by %.3f mm2; both are declarations, so "
                    "no placement stage can resolve it"
                    % (name_a, name_b, area),
                    fix={"action": "separate_declarations",
                         "a": name_a, "b": name_b,
                         "overlap_mm2": round(area, 4)},
                    data={"a": name_a, "b": name_b,
                          "overlap_mm2": round(area, 4),
                          "a_box": [a.x0, a.y0, a.x1, a.y1],
                          "b_box": [b.x0, b.y0, b.x1, b.y1]})


class CalibrationStale(Rule):
    id = "layout.calibration_stale"
    description = "A fitted constant is only valid under the conditions it was fitted under"
    severity = Severity.WARNING

    def check(self, design, ctx):
        """Say when a tuned constant was fitted against a different problem.

        `spread0` is the one constant in the global placer chosen by fitting. Its
        sweep sat in a docstring as six rows of numbers and read as settled. It
        no longer reproduces: at 431 parts with derived port and frequency-source
        weights, 0.08 beats the fitted 0.0005 on *both* legalised HPWL and net
        separation, where the recorded table says it should lose on one.

        Nothing was wrong with the original measurement. What was missing is that
        the conditions it was valid under were never recorded, so no check could
        exist. This is the same discipline the framework already applies to
        parts -- `pin_source`, `provisional_pins`, `geometry_source` -- and did
        not apply to tuning.

        A warning, not an error. A stale fit is not a defect in the board; it is
        a reason to distrust one number in the placer, and the honest response is
        to re-sweep rather than to fail a build.
        """
        _layout_obj, lctx = _layout(ctx)
        if lctx is None:
            return
        from bdgen.layout import calibration as cal
        try:
            now = cal.conditions_now(design, lctx.board)
        except Exception:
            return
        for rec in (cal.SPREAD0,):
            reasons = cal.drift(rec.conditions, now)
            if not reasons:
                continue
            approx = rec.conditions.get("approximate")
            yield self.warn(
                "%s = %g was fitted %s and scored on %s; since then %s%s"
                % (rec.name, rec.value, rec.fitted_on, rec.scored_on,
                   "; ".join(reasons),
                   ". Its recorded conditions are themselves a reconstruction, "
                   "because the original fit did not record them"
                   if approx else ""),
                fix={"action": "resweep_constant", "constant": rec.name,
                     "recorded": rec.conditions, "current": now,
                     "sweep": rec.sweep},
                data={"constant": rec.name, "value": rec.value,
                      "drift": reasons, "recorded": rec.conditions,
                      "current": now})


def rules():
    return [EdgeAssignment(), EdgeGroupsOpposite(), EdgeGroupFit(),
            ProximityRule(), MatchedDistanceRule(), BetweenRule(),
            RegionContainment(), BlockRegion(), DomainSeparation(),
            CourtyardOverlap(),
            OutsideBoard(), KeepoutRule(), FootprintProvenance(),
            FootprintPackage(), TraceAmpacity(), OrientationConsistency(),
            CanClearsMechanical(), InterfaceCapacity(),
            DeclaredFeaturesDisjoint(), CalibrationStale(), EnclosureHeight(),
            CourtyardPlausibility(), FiducialCoverage(),
            BottomSideThruHole()]
