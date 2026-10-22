"""The place-and-route flow, as one callable staged pipeline.

    [ schematic netlist ]
              |
              v
    [ cluster coplanar / functional blocks ]   Louvain / Leiden over a weighted
              |                                component graph
              v
    [ anchor connectors, place the central IC ] mechanical contracts are inputs,
              |                                 not outputs
              v
    [ floorplan the functional blocks ]        one region per declared block,
              |                                sized by courtyard area, placed
              |                                by recursive bipartition
              v
    [ global placement ]                       NS-Place coordinate descent:
              |                                wirelength, density, net-separation
              v
    [ legalise ]                               relative-position constrained
              |                                separation
              v
    [ route critical / high-speed nets first ] not yet implemented -- see TODO.md

Each stage records its own metrics and provenance on the :class:`Layout`, so a
result can be read back stage by stage rather than as one number.  That matters
because the stages trade against each other: global placement's wirelength is
not achievable, and legalisation's is, and reporting only the first is how a
placer flatters itself.
"""
from __future__ import annotations

import copy
import time

from bdgen.layout import analytic, cluster as cluster_mod, cost as K, legalize \
    as legalize_mod, seed as seed_mod
from bdgen.layout import constraints as constraints_mod
from bdgen.layout import floorplan as fp_mod
from bdgen.layout.model import Board, Layout, LayoutContext


#: Board outline used when a design declares none.  Kept equal to the emitter's
#: ``kicad_pcb.DEFAULT_OUTLINE_MM`` on purpose -- a placer optimising against a
#: different outline than the board file declares is optimising a fiction.
def default_board() -> Board:
    from bdgen.backends.kicad_pcb import DEFAULT_OUTLINE_MM
    w, h = DEFAULT_OUTLINE_MM
    return Board(w, h, origin_note=(
        "ALPHA15 published outside dimensions (enclosure included); an upper "
        "bound on the PCB, not a mechanical requirement -- DECISIONS D-010"))


def context(design, board: Board = None,
            ignore_power: bool = True) -> LayoutContext:
    return LayoutContext(design, board or default_board(),
                         ignore_power=ignore_power)


def ownership_pairs(design) -> list:
    """``[(aux_ref, parent_ref)]`` from what the design records.

    Reads ``Instance.attributes["decouples"]``, which the builder sets when a
    support part is created and ``builder.resolve_ownership()`` fills in
    otherwise.  Uses the design's own record rather than
    ``graph.assign_decoupling()``'s reconstruction, because a stated owner is
    better evidence than a derived one -- see DECISIONS D-009.
    """
    out = []
    for ref, inst in sorted(design.instances.items()):
        owner = inst.attributes.get("decouples")
        if owner and owner in design.instances and owner != ref:
            out.append((ref, owner))
    return out


#: Pad count above which a part is a "large BGA" whose decoupling is moved to
#: the back of the board.  200 admits the FCVG784 (784 balls) and excludes
#: every QFN and connector on this design; a part below it is small enough
#: that its decoupling is not what is crowding its escape.
DEFAULT_BACKSIDE_BGA_PADS = 200


def backside_decoupling(design, ctx, layout, min_pads: int) -> dict:
    """Move a large BGA's decoupling capacitors to the back, in place.

    Returns ``{owner: count}``.  The capacitor keeps its x and y -- see the
    module note for the two variants that move it further and measure worse.
    A part is a capacitor's owner when the capacitor says so
    (``attributes["decouples"]``), the same statement
    :func:`ownership_pairs` reads.
    """
    if not min_pads:
        return {}
    big = {ref for ref, g in ctx.geom.items()
           if sum(1 for q in g.pads if q.electrical) >= min_pads}
    out = {}
    for ref, inst in design.instances.items():
        owner = inst.attributes.get("decouples")
        if owner not in big or ref not in layout.placements:
            continue
        p = layout.placements[ref]
        if p.side != "top" or p.locked:
            continue
        layout.place(ref, p.x, p.y, p.rotation, side="bottom")
        out[owner] = out.get(owner, 0) + 1
    return out


def run(design, board: Board = None, *, algorithm: str = "auto",
        resolution: float = 1.0, iterations: int = 120, seed: int = 0,
        ns_pairs: int = 800, try_sides: bool = False,
        clearance: float = legalize_mod.DEFAULT_CLEARANCE_MM,
        weights: K.Weights = None, verbose: bool = False,
        stop_after: str = "constraints", constraints=None,
        mechanical=None, enforce_constraints: bool = True,
        spread0: float = None, floorplan: bool = None,
        backside_bga_pads: int = DEFAULT_BACKSIDE_BGA_PADS) -> tuple:
    """Run the flow.  Returns ``(Layout, LayoutContext, CompGraph, Partition)``.

    ``stop_after`` is one of ``cluster``, ``seed``, ``global``, ``legal`` or
    ``constraints``, so a caller can inspect an intermediate stage without
    re-running the rest.

    ``constraints`` was added after the other four and briefly was not in this
    list, which meant the default ``stop_after="legal"`` ran it anyway -- a
    "stop after legalisation" that did not stop after legalisation. Worth noting
    because it is the same shape as the defects this project keeps finding: a
    fact stated in two places, the docstring and the code, with nothing
    comparing them.

    Floorplanning is stage 2b and has no ``stop_after`` value of its own: it
    runs inside ``stop_after="seed"``, because it consumes the locked
    placements that stage produces and produces nothing a caller would want to
    inspect without them.

    ``floorplan`` defaults to ``None``, meaning "on when the design declares
    ``metadata['schematic_blocks']``".  A design that declares none is
    unaffected in behaviour and in timing: no regions, no cost term, no stage.
    Pass ``False`` to reproduce the pre-D-048 flow on a design that does declare
    them, which is how the before/after in that entry was measured.
    """
    stages = ("cluster", "seed", "global", "legal", "constraints")
    if stop_after not in stages:
        raise ValueError("stop_after must be one of %s" % ", ".join(stages))
    want = stages.index(stop_after)

    t0 = time.time()
    # A board passed in wins over the emitter default. Until this was wired,
    # the requirements file could declare an outline and the placer would
    # silently ignore it and use kicad_pcb.DEFAULT_OUTLINE_MM -- so the one
    # number the whole placement is measured against was the one number the
    # requirements could not set.
    ctx = context(design, board)
    layout_board_source = "given" if board is not None else "emitter default"
    layout = Layout(design.name, ctx.board)
    layout.provenance["board"] = ctx.board.as_dict()
    layout.provenance["board_source"] = layout_board_source
    layout.provenance["utilisation"] = round(ctx.utilisation(), 4)

    # Every LDO/linear regulator near the load(s) it serves, read straight off
    # the declared power tree -- see constraints.auto_load_proximity for why
    # this is derived rather than hand-declared, and why declaring it (not
    # weighting it) is what makes it actually work. Only added when there is
    # something to add, so a design with no power tree keeps its exact prior
    # behaviour and timing: no synthesized constraints object, no stage 5.
    _auto_prox = constraints_mod.auto_load_proximity(design)
    if _auto_prox:
        if constraints is None:
            constraints = constraints_mod.LayoutConstraints(
                proximity=list(_auto_prox))
            _cons_state = "auto-derived from power tree"
        else:
            constraints = copy.copy(constraints)
            constraints.proximity = list(constraints.proximity) + _auto_prox
            _cons_state = "declared + auto-derived from power tree"
    else:
        _cons_state = "declared" if constraints is not None \
            else "inferred from footprints"
    layout.provenance["constraints"] = _cons_state
    # The constraints object actually enforced (declared, auto-derived, both,
    # or None), so a caller checking ``layout.proximity``/``between``/
    # ``matched_distance`` afterward passes the same thing this run used
    # rather than reconstructing it -- and so it exists to reconstruct at all.
    ctx.constraints = constraints
    layout.provenance["estimated_footprints"] = [
        n for n, _ in ctx.estimated_footprints()]
    layout.provenance["missing_pads"] = [
        "%s.%s (%s)" % (r, p, n) for n, r, p in ctx.missing_pads()]
    per_stage = {}
    # Net importance is needed by the *clustering* graph as well as the placer,
    # so it goes on the context before stage 1 rather than before stage 3.
    table = dict(K.DEFAULT_NET_WEIGHTS)
    # Derived before the declared overrides, so a design can still say something
    # different about a specific clock, but does not have to enumerate them to
    # get the right behaviour. Deriving rather than declaring is the point: every
    # board has frequency sources, the requirement is the same on all of them,
    # and a requirements file that has to list each one will miss one.
    derived = K.frequency_source_nets(design)
    derived.update(K.port_nets(design))
    # `K.supply_nets` is deliberately NOT applied. It is kept in cost.py with
    # this result recorded against it, because the negative is the useful part:
    #
    #   pair       original   weight 18   weight 18, wider threshold
    #   U33-U8       65.4       62.2        72.2
    #   U30-U6       46.5         -         63.2
    #   U28-U4       43.5       48.8        46.7
    #   U29-U5       25.1       20.5        36.5
    #
    # Worse at every setting tried. The reason is the principle in
    # RETROSPECTIVE.md: a soft weight only wins where nothing else is pulling.
    # An oscillator has a total graph edge weight of 4.67 and derived weights
    # move it 26 mm; an LDO sits inside a 28-part power cluster -- the regulators
    # share input rails, so Louvain groups them -- and cluster cohesion beats a
    # single weighted edge. Raising the weight raises the cluster's internal
    # cohesion too, which is why more weight made it worse rather than better.
    #
    # Getting regulators to their loads needs either declared proximity, as the
    # input stage uses, or the shared-supply edges excluded from the clustering
    # graph. Not a bigger constant.
    table.update(derived)
    if constraints is not None:
        table.update(getattr(constraints, "net_weights", {}) or {})
    ctx.net_weights = table
    layout.provenance["frequency_source_nets"] = derived
    layout.provenance["net_weight_overrides"] = sorted(
        getattr(constraints, "net_weights", {}) or {})

    # Mechanical features -- mounting holes, standoff keepouts, shield cans --
    # go on the context before stage 1, like the net weights, so clustering and
    # placement see the same board. Attaching them later would let clustering
    # group parts into a can it is not allowed to occupy.
    if mechanical is not None:
        from bdgen.layout import mechanical as mech_mod
        mech_mod.attach(ctx, mechanical)
        layout.provenance["mechanical"] = mechanical.as_dict()

    pairs = ownership_pairs(design)
    layout.provenance["ownership_pairs"] = len(pairs)
    # A declared Proximity is the same kind of statement as aux ownership --
    # "these two belong together, and the distance is the point" -- so it feeds
    # the same attraction term rather than getting a parallel mechanism.  Without
    # this the constraint was reported by layout.proximity and enforced by
    # nothing, which is how the VCXO ended up 57 mm from the clock generator it
    # feeds while every rule but one passed.
    declared = []
    if constraints is not None:
        for pr in getattr(constraints, "proximity", ()):
            if pr.a in design.instances and pr.b in design.instances:
                declared.append((pr.a, pr.b))
    layout.provenance["declared_proximity"] = len(declared)
    pairs = pairs + declared

    # -- 1. cluster ------------------------------------------------------
    t = time.time()
    part, graph = cluster_mod.cluster(ctx, algorithm=algorithm,
                                     resolution=resolution, seed=seed)
    layout.clusters = part.clusters()
    layout.provenance["cluster"] = part.summary()
    layout.provenance["cluster_notes"] = list(part.notes)
    layout.provenance["graph"] = graph.summary()
    per_stage["cluster"] = round(time.time() - t, 2)
    layout.stage = "cluster"
    if want == 0:
        return _finish(layout, per_stage, t0, ctx, graph, part)

    # -- 2. seed ---------------------------------------------------------
    t = time.time()
    seed_mod.seed(ctx, graph, layout, weights=weights,
                  constraints=constraints, mechanical=mechanical)
    _tag_clusters(layout, part)
    per_stage["seed"] = round(time.time() - t, 2)
    layout.provenance["seed_metrics"] = dict(layout.metrics)

    # -- 2b. floorplan ---------------------------------------------------
    #
    # Runs here and not earlier because it needs the locked placements stage 2
    # produces -- the six end-launch SMAs, the card edge, the mezzanine socket,
    # the fiducials and the JTAG header are inputs, and a region that fights one
    # of them is a region that cannot be honoured. And not later, because the
    # whole point is to bound global placement rather than repair it.
    #
    # `ignore_power=True` drops rail and plane nets from the placement graph, so
    # a regulator and its output capacitor -- which share only a rail -- and
    # every one of the 329 owned decoupling parts enter the optimiser with no
    # connectivity signal at all. That is why the power block spanned 98 x 91 mm
    # of a 102 x 99 mm board while every metric read clean. The decomposition
    # that fixes it is already in the design, declared for the schematic
    # emitter; this reads the same declaration. See floorplan.py and D-048.
    _fp = None
    if floorplan is None:
        floorplan = bool(design.metadata.get(fp_mod.BLOCKS_KEY))
    if floorplan:
        t = time.time()
        _fp = fp_mod.plan(ctx, layout)
        if _fp.regions:
            fp_mod.attach(ctx, _fp)
            layout.provenance["floorplan_seed"] = fp_mod.apply_to_seed(
                ctx, layout, _fp)
        layout.provenance["floorplan"] = _fp.as_dict()
        per_stage["floorplan"] = round(time.time() - t, 2)

    if want == 1:
        return _finish(layout, per_stage, t0, ctx, graph, part)

    # -- 3. global placement ---------------------------------------------
    t = time.time()
    # `spread0` is threaded through because it is the only handle on how much
    # of the board the placement uses, and it was not reachable from here.
    #
    # `Weights.density` is the term that equalises bin occupancy, but
    # `Schedule.spread0` multiplies it, so `density=1` is really 0.0005 and
    # even a 160-fold increase in the weight reaches only 0.08 -- measured, and
    # it left the distribution unchanged (band stdev 0.2572 -> 0.2750, the
    # starved top band 0.10 -> 0.08). See D-047.
    #
    # `spread0` was swept when it was tuned and set to minimise *legalised
    # HPWL*. Nothing measured what it does to routing completion, and the
    # setting that sweep rejected (0.08) has net separation 129 against 77.9 --
    # better separated on the very Cheng, Ho & Holtz metric this project cites
    # for "50% fewer vias and 79% fewer design-rule violations". Exposing it
    # makes that question answerable instead of unreachable.
    sch = analytic.Schedule(iterations=iterations, ns_pairs=ns_pairs,
                            clearance=clearance, **(
                                {"spread0": spread0} if spread0 is not None
                                else {}))
    ctx.ownership = pairs
    ctx.matched = [list(md.pairs)
                   for md in getattr(constraints, "matched", ())] \
        if constraints is not None else []
    layout.provenance["matched_sets"] = len(ctx.matched)
    ctx.between = [(bt.ref, bt.a, bt.b, bt.bias)
                   for bt in getattr(constraints, "between", ())] \
        if constraints is not None else []
    layout.provenance["between_constraints"] = len(ctx.between)
    analytic.place(ctx, layout, weights=weights, schedule=sch, seed=seed,
                   try_sides=try_sides, verbose=verbose)
    per_stage["global"] = round(time.time() - t, 2)
    layout.provenance["global_metrics"] = dict(layout.metrics)
    if want == 2:
        return _finish(layout, per_stage, t0, ctx, graph, part)

    # -- 4. legalise -----------------------------------------------------
    t = time.time()
    legalize_mod.legalize(ctx, layout, clearance=clearance, weights=weights)
    per_stage["legalize"] = round(time.time() - t, 2)

    if want < 4:
        return _finish(layout, per_stage, t0, ctx, graph, part)

    # -- 5. report feasibility, then repair what legalisation undid ------
    #
    # Legalisation optimises non-overlap and carries none of the declared
    # constraints, so it reliably undoes what the placer earned. Three attempts
    # to fix that inside legalisation failed, and the third made `between`
    # *worse*, because folding a specific requirement into a general cost lets
    # 299 association pairs outvote one term.
    #
    # This runs afterwards instead, per constraint, using an exact position
    # search rather than a gradient, and every move is gated on the full layout
    # ruleset reporting no new error of any kind. That gate is what makes it
    # safe: on this board it accepts moving Y1 to 0.48 mm against a 6 mm bound
    # and refuses the U4 moves because they would push a part into a mounting
    # hole. A repair that trades one rule for another is not a repair.
    # The overlap rescue runs whether or not the design declares constraints.
    # It was inside the `constraints is not None` branch below, which meant a
    # design without a requirements file got the legaliser's best effort and
    # nothing more -- and the legaliser does sometimes give up, honestly, on one
    # part out of several hundred. 3.23 mm2 of overlap between a locked barrel
    # jack and a free rail monitor sat in the unconstrained path for exactly that
    # reason.
    try:
        from bdgen.layout import feasibility as _feas
        _rescued = _feas.rescue_overlaps(ctx, layout)
        if _rescued.get("moved"):
            _refresh_metrics(ctx, layout, weights)
    except Exception as exc:
        layout.provenance["overlap_rescue_error"] = "%s: %s" % (
            type(exc).__name__, exc)

    if constraints is not None:
        t = time.time()
        try:
            from bdgen.layout import feasibility as feas
            findings = feas.check(ctx, layout, constraints)
            layout.provenance["feasibility"] = findings
            rs = None
            if enforce_constraints:
                from bdgen.rules import standard_ruleset
                # Only the layout rules. The gate filters its result to
                # `layout.*` anyway, so running the other 35 -- electrical,
                # power, fpga_io, decoupling, integrity, none of which depend on
                # where a part sits -- was pure cost on every candidate move.
                # It is charged per accepted move, and the pipeline had become
                # slow enough that a placement export stopped finishing.
                from bdgen.rules import RuleSet
                rs = RuleSet([r for r in standard_ruleset().rules
                              if r.id.startswith("layout.")])
            if enforce_constraints:
                feas.enforce(ctx, layout, constraints,
                             design=design, ruleset=rs)
                # Then a per-part pass. The per-constraint repair above fixes
                # one bound at a time, which is not enough when a part carries
                # several: U4 sits in two proximity bounds and two matched sets,
                # and satisfying either proximity bound alone leaves both
                # matched sets exactly as bad. Optimising them one at a time also
                # lets the second move undo the first.
                #
                # So this searches each involved part's own position against the
                # sum of every constraint it appears in, scored with the rules'
                # own measurement functions -- courtyard gap for proximity,
                # closest pad-to-pad on a shared net for matched distance. Using
                # one measure for both looks harmless and is not: a search scored
                # on courtyard gap drove its penalty to zero while the rule still
                # reported a 4.08 mm spread.
                feas.enforce_parts(ctx, layout, constraints,
                                   design=design, ruleset=rs)
            _refresh_metrics(ctx, layout, weights)
        except Exception as exc:      # a repair must never break the flow
            layout.provenance["feasibility_error"] = "%s: %s" % (
                type(exc).__name__, exc)
        per_stage["constraints"] = round(time.time() - t, 2)

    # -- a large BGA's decoupling goes on the back ------------------------
    # Last, because it moves parts and must not be undone by legalisation or
    # constraint repair: a capacitor on the back at the same x and y overlaps
    # nothing on the front, and the two stages above reason in one plane.
    _bs = backside_decoupling(design, ctx, layout, backside_bga_pads)
    if _bs:
        layout.provenance["backside_decoupling"] = _bs
        n = sum(_bs.values())
        layout.provenance.setdefault("notes", []).append(
            "%d decoupling capacitor(s) moved to the back of the board, for "
            "%s" % (n, ", ".join("%s (%d)" % kv for kv in sorted(_bs.items()))))

    return _finish(layout, per_stage, t0, ctx, graph, part)


def _refresh_metrics(ctx, layout, weights=None) -> None:
    """Recompute ``layout.metrics`` after anything moves a part.

    Metrics are written by whichever stage last touched the placement, and every
    stage after legalisation was moving parts without refreshing them. The
    overlap rescue moved U13 by 6.85 mm and took real overlap from 3.2314 mm2 to
    exactly zero, and ``layout.metrics["overlap_mm2"]`` went on reporting
    3.231438 -- so the placement was legal and the number said it was not.

    Which is the failure this whole project keeps producing in different
    costumes: a reported quantity that no longer describes the thing it names.
    Anything that moves a part calls this.
    """
    from bdgen.layout import cost as _K
    st = _K.PlacementState(ctx, layout)
    layout.metrics = _K.evaluate(st, layout.board, weights=weights)


def _tag_clusters(layout: Layout, part) -> None:
    for ref, cid in part.membership.items():
        p = layout.placements.get(ref)
        if p is not None:
            p.cluster = cid


def _finish(layout, per_stage, t0, ctx, graph, part) -> tuple:
    try:
        layout.provenance["utilisation_report"] = utilisation_report(ctx, layout)
    except Exception:
        pass
    # Block cohesion is reported on every run whether or not a floorplan ran,
    # and that is the point: the defect this measurement exists to catch was
    # invisible for the whole life of the project because nothing printed it.
    # RETROSPECTIVE.md's first recommendation is to define the acceptance
    # measures on day one and print them every run; this is one of them, and it
    # has to be measurable on the *un*-floorplanned flow or the comparison
    # cannot be made.
    try:
        if layout.placements and ctx.design.metadata.get(fp_mod.BLOCKS_KEY):
            layout.provenance["block_cohesion"] = fp_mod.cohesion_report(
                ctx, layout)
    except Exception as exc:
        layout.provenance["block_cohesion_error"] = "%s: %s" % (
            type(exc).__name__, exc)
    layout.provenance["stage_seconds"] = per_stage
    layout.provenance["total_seconds"] = round(time.time() - t0, 2)
    return layout, ctx, graph, part


# --------------------------------------------------------------------------
# Handing a layout to the board emitter
# --------------------------------------------------------------------------

def to_placement(layout: Layout, origin_mm=None) -> dict:
    """``{ref: (x, y, rotation)}`` for :func:`bdgen.backends.kicad_pcb.build_pcb`.

    Converts from the placer's **board-relative** coordinates -- origin at the
    outline's top-left corner -- to the emitter's page coordinates, by adding
    ``kicad_pcb.BOARD_ORIGIN_MM``.

    That translation is the whole reason this function exists rather than
    callers reading ``layout.placements`` directly.  A uniform offset changes
    neither wirelength nor courtyard overlap, so the placer's own metrics
    cannot see it: the first symptom was KiCad reporting 77
    ``copper_edge_clearance`` violations on a layout the placer scored at zero
    overlap and zero outside-board area, because the whole board had been
    emitted 25 mm off its own outline.

    Bottom-side placements used to raise here, because the emitter could not
    express one and silently emitting them on the front would have put copper
    where the router had not reserved it.  Since D-088 the emitter can
    (``_place_footprint(side=...)``), so the side travels with the position
    as a fourth field and `write_pcb` mirrors the footprint.
    """
    if origin_mm is None:
        from bdgen.backends.kicad_pcb import BOARD_ORIGIN_MM
        origin_mm = BOARD_ORIGIN_MM
    ox, oy = origin_mm
    out = {}
    for ref, p in layout.placements.items():
        out[ref] = (round(p.x + ox, 4), round(p.y + oy, 4), p.rotation,
                    p.side)
    return out


def utilisation_report(ctx, layout: Layout) -> dict:
    """Is the board being used, and if not, how much smaller could it be?

    Spreading components over the available board is an objective in its own
    right -- it eases routing, thermals and assembly -- but only up to the point
    where the board is bigger than the design needs. Past that, spreading is
    lengthening every trace to fill space that should not have been paid for.

    So rather than assume the outline is correct, this reports both: how much of
    the board the placement actually occupies, and the smallest outline that
    would still hold it. A design whose parts use 40% of the outline is either
    under-spread or over-sized, and which one it is is a decision for whoever
    owns the mechanical envelope -- not for the placer to silently assume.
    """
    from bdgen.layout import cost as _K
    st = _K.PlacementState(ctx, layout)
    x0, y0, x1, y1 = st.courtyard_boxes()
    used_w = float(x1.max() - x0.min())
    used_h = float(y1.max() - y0.min())
    board = layout.board
    m = board.margin_mm
    return {
        "board_mm": [board.width_mm, board.height_mm],
        "occupied_mm": [round(used_w, 2), round(used_h, 2)],
        "occupied_fraction": round(
            (used_w * used_h) / max(board.usable.area, 1e-9), 4),
        "courtyard_utilisation": round(ctx.utilisation(), 4),
        "smallest_outline_mm": [round(used_w + 2 * m, 1),
                                round(used_h + 2 * m, 1)],
        "area_saving_pct": round(
            100.0 * (1.0 - ((used_w + 2 * m) * (used_h + 2 * m))
                     / max(board.area, 1e-9)), 1),
    }


def summary(layout: Layout) -> dict:
    """A flat, printable digest of the whole run."""
    prov = layout.provenance
    lz = prov.get("legalize", {})
    seed_m = prov.get("seed_metrics", {})
    glob_m = prov.get("global_metrics", {})
    return {
        "design": layout.design_name,
        "stage": layout.stage,
        "board_mm": "%.0f x %.0f" % (layout.board.width_mm,
                                     layout.board.height_mm),
        "utilisation": prov.get("utilisation"),
        "placed": len(layout.placements),
        "clusters": prov.get("cluster", {}).get("clusters"),
        "cluster_algorithm": prov.get("cluster", {}).get("algorithm"),
        "association_score": prov.get("cluster", {}).get("association_score"),
        "hpwl_seed_mm": round(seed_m.get("hpwl_mm", 0.0), 1),
        "hpwl_global_mm": round(glob_m.get("hpwl_mm", 0.0), 1),
        "hpwl_mm": round(layout.metrics.get("hpwl_mm", 0.0), 1),
        "net_separation": round(layout.metrics.get("net_separation", 0.0), 2),
        "overlap_mm2": round(layout.metrics.get("overlap_mm2", 0.0), 3),
        "outside_mm2": round(layout.metrics.get("outside_mm2", 0.0), 3),
        "floorplan_blocks": prov.get("floorplan", {}).get("blocks", 0),
        "floorplan_unassigned": prov.get("floorplan", {}).get(
            "unassigned_parts", 0),
        "region_outliers": layout.metrics.get("region_outliers"),
        "worst_block_radius_mm": max(
            (r["mean_radius_mm"] for r in prov.get("block_cohesion", ())),
            default=None),
        "legalize_rescued": len(lz.get("rescued", ())),
        "still_overlapping": list(lz.get("still_overlapping", ())),
        "infeasible": [f for f in prov.get("feasibility", [])
                       if f.get("kind") == "infeasible"],
        "constraints_repaired": len(
            prov.get("constraint_enforce", {}).get("moved", ())),
        "parts_repositioned": len(
            prov.get("constraint_parts", {}).get("moved", ())),
        "estimated_footprints": prov.get("estimated_footprints", []),
        "missing_pads": prov.get("missing_pads", []),
        "seconds": prov.get("total_seconds"),
        "stage_seconds": prov.get("stage_seconds", {}),
    }


def place_and_route_requiring(design, board=None, *, required_nets=(),
                              seeds=(0, 1, 2, 3, 4), stack=None,
                              route_kwargs=None, **run_kwargs) -> dict:
    """Place and route, retrying placement seeds until ``required_nets`` all
    route -- or reporting honestly that none of the attempts managed it.

    This exists because "give the important nets a higher priority tier" is
    not the same fix as "make sure they always route", and conflating the two
    cost real time on this board. JTAG's own TCK-vs-TMS eviction was a
    priority bug and ranking fixed it; but JTAG_TDI failing on seed 0 traced
    to "no path to J14.123" against ETH_REFCLK_OE/FTDI_VBUS_SENSE/MUSB_DM --
    nets with no JTAG relationship at all. No amount of ranking *among JTAG
    signals* touches a corridor that a completely different net legitimately
    occupies first. That is a genuine placement-dependent capacity limit, not
    a bug, and D-026 already named the underlying cause: this router has no
    congestion history, so it cannot negotiate a contested resource across
    unrelated net groups -- it can only take a slot or fail.

    Picking "whichever seed happens to work" by hand is not a fix either --
    it is exactly how JTAG_TDI's failure went unnoticed for a full session:
    seed 0 routed all five TAP nets right after the priority fix, and an
    *unrelated* change (correcting GND's net class) silently flipped it back
    without anyone re-checking. This function makes the check systematic
    instead of incidental: it tries seeds in order and returns the first
    placement where every required net actually routes, so the guarantee is
    re-verified every time this design is built rather than trusted from a
    stale manual run.

    Returns a dict: ``layout``, ``ctx``, ``graph``, ``part``, ``route``,
    ``seed``, ``satisfied`` (bool), and ``attempts`` (per-seed summary, so a
    caller can see what every attempt actually did rather than only the one
    that won).
    """
    from bdgen.layout import route as route_mod

    if stack is None:
        raise ValueError("place_and_route_requiring needs a stack to route "
                         "against -- pass the design's own stackup()")
    route_kwargs = route_kwargs or {}
    attempts = []
    best = None
    best_key = None
    for seed in seeds:
        layout, ctx, graph, part = run(design, board, seed=seed,
                                       **run_kwargs)
        res = route_mod.route(ctx, layout, stack, **route_kwargs)
        missing = [n for n in required_nets if n not in res.routed_nets]
        record = {"seed": seed, "completion": round(res.completion, 4),
                  "missing_required": missing}
        attempts.append(record)
        candidate = {"layout": layout, "ctx": ctx, "graph": graph,
                    "part": part, "route": res, "seed": seed,
                    "satisfied": not missing, "attempts": attempts}
        if not missing:
            return candidate
        # Rank a non-satisfying fallback by how few required nets it is
        # missing first, completion only as a tie-break. Raw completion is
        # the wrong metric here: a placement with higher overall completion
        # but *more* missing required nets is a worse answer to "did the
        # nets I actually asked about route", which is the one thing this
        # function exists to guarantee.
        key = (len(missing), -res.completion)
        if best is None or key < best_key:
            best, best_key = candidate, key
    best["attempts"] = attempts
    return best
