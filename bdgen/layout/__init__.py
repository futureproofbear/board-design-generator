"""PCB placement and routing by numerical optimisation.

``bdgen.model`` says what is connected to what.  This package says where it all
goes.  The two are kept apart because a design is valid without a layout, and
one design can carry several candidate layouts -- which is exactly what a
multi-objective placer produces.

The flow, and where each stage comes from:

===========================  ==================================================
Stage                        Method and source
===========================  ==================================================
:mod:`.geometry`             Real pads and courtyards, read from the installed
                             ``.kicad_mod`` files.  Nothing downstream uses a
                             nominal dimension.
:mod:`.graph`                Weighted component graph: inverse-net-size edge
                             weights, constraints as weight edits.  Petrusenko,
                             MIT MEng 2025.
:mod:`.cluster`             Louvain and Leiden community detection, written
                             here for determinism and for the
                             one-big-part-per-cluster post-condition.
:mod:`.cost`                 HPWL, weighted-average wirelength, bin density,
                             and the net-separation margin term.  Cheng, Ho &
                             Holtz, arXiv:2210.14259.
:mod:`.seed`                 Connector anchoring, then a Laplacian-eigenvector
                             spectral layout.
:mod:`.floorplan`            One region per declared functional block, by
                             recursive bipartition of the board.  The blocks
                             come from the design's own ``schematic_blocks``
                             declaration, not from the netlist -- the netlist
                             cannot express them, because the rail nets that
                             join a block's members are the ones the placement
                             graph drops.  D-048.
:mod:`.analytic`             NS-Place coordinate descent, alternating separator
                             solve and coordinate step.
:mod:`.legalize`             Relative-position constrained separation, standing
                             in for NS-Place's MILP legaliser.
:mod:`.pipeline`             The staged flow, with per-stage metrics.
===========================  ==================================================

Typical use::

    from bdgen.layout import pipeline
    layout, ctx, graph, part = pipeline.run(design)
    print(pipeline.summary(layout))

    from bdgen.backends import kicad_pcb
    kicad_pcb.write_pcb(design, stack, "board.kicad_pcb",
                        placement=pipeline.to_placement(layout))

Routing is not implemented yet; see ``TODO.md``.
"""
from __future__ import annotations

from bdgen.layout.geometry import Box, FootprintGeom, Pad
from bdgen.layout.model import (BOTTOM, ROTATIONS, TOP, Board, Layout,
                                LayoutContext, Placement, RouteResult,
                                Segment, Via)

__all__ = [
    "Box", "FootprintGeom", "Pad",
    "Board", "Layout", "LayoutContext", "Placement", "RouteResult",
    "Segment", "Via", "ROTATIONS", "TOP", "BOTTOM",
]
