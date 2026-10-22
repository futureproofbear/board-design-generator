"""Layout requirements for the ALPHA15 port -- loader for the YAML declaration.

The requirements themselves live in ``alpha15_layout.yaml`` beside this file.
They used to live here, as Python calling dataclass constructors, and moving
them was a correction rather than a tidy-up: a requirement expressed in code
cannot be diffed usefully, validated against a schema, reviewed by anyone
unwilling to edit the framework, or written by a tool. The person who knows the
RF connectors sit on the left edge should be able to say so without opening a
``.py`` file.

What is left here is the loader and the provenance. See
:mod:`bdgen.layout.spec` for the schema, and the YAML file for the reasoning
behind each constraint -- including the three gaps against the real board that
are recorded rather than quietly reconciled: the missing micro USB, the
single-versus-split expansion connector, and the unmodelled mounting holes and
outline chamfer.
"""
from __future__ import annotations

import os

from bdgen.layout import spec

#: The requirements file this design is built against.
SPEC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "alpha15_layout.yaml")


#: Placement seed this board is built at.
#:
#: Not a preference. Routing completion is limited by congestion, not by the
#: router (D-069: of 193 failed nets, 9 route with 16x the search budget), and
#: congestion is a property of where the parts are.
#:
#: **Re-swept 2026-09-14**, because the note below asked for it and the
#: condition it named came true twice: D-084 replaced the USB PHY and the VBUS
#: switch, so the netlist is not the one seed 3 won on.  Twelve seeds, the
#: shipping configuration, everything else identical:
#:
#: ====== ============ ========== ===========
#: seed   completion   ddr4_clk   impedance
#: ====== ============ ========== ===========
#: **7**    **64.21%**   **6/6**  **81/129**
#: 0            63.68%       6/6      75/129
#: 5            63.16%       6/6      79/129
#: 11           62.63%       6/6      79/129
#: 4            62.63%       5/6      79/129
#: 1, 6, 9      62.11%       6/6   78-83/129
#: 2            61.84%       6/6      82/129
#: 3            61.32%       6/6      79/129
#: 13           59.21%       6/6      75/129
#: 8            58.95%       6/6      72/129
#: ====== ============ ========== ===========
#:
#: Mean 62.0%, spread **5.3 points** -- and seed 3, inherited from the old
#: netlist, sat *below* the mean.  That is the cost of not re-sweeping: more
#: than the last three router changes put together.
#:
#: Seed 7 is the best of twelve, not a global optimum, and it is quoted as
#: such: an unswept seed is a draw from a 5-point distribution, so a routing
#: change worth less than about 3 points cannot be told from seed noise on a
#: single seed.  Measure such changes on a fixed seed, and re-sweep the seed
#: only when the netlist or the outline moves.
#:
#: A seed is a lottery ticket and this is the winning one for *this* netlist
#: and *this* outline; change either and it should be re-swept rather than
#: inherited.
PLACEMENT_SEED = 7


def alpha15_constraints():
    """The ALPHA15 mechanical contract, read from ``alpha15_layout.yaml``."""
    cons, _board = spec.load(SPEC_PATH)
    return cons


def alpha15_layout_board():
    """The board outline the requirements file declares.

    Kept separate from the constraints because the outline is shared with the
    board emitter and has to reach it by the same route -- a placer optimising
    against a different outline than the board file declares is optimising a
    fiction. See DECISIONS D-010.
    """
    _cons, board = spec.load(SPEC_PATH)
    return spec.board_from(board)


def alpha15_spec_problems(ctx):
    """Requirements that name parts the design does not contain.

    Returned rather than raised: a requirements file naming a part that has not
    been added yet is a normal state during design. ``layout.edge_group_fit``
    reports the same findings, so they cannot be lost by ignoring this.
    """
    return spec.check_against(alpha15_constraints(), ctx)

def alpha15_mechanical(enforce_cans: bool = True):
    """The board's mechanical features: mounting holes, chamfers, shield cans.

    ``enforce_cans`` defaults **on**, but it no longer means what it did.

    A can is now a *pre-placement*, not a constraint: its contents are laid out
    inside it and locked at the seed stage, the way board-edge connectors are.
    See :func:`bdgen.layout.seed.preplace_cans`. That is the right shape for the
    information -- a shield can is a physical part at a known position, not a
    preference to be discovered.

    The paragraph below is the measurement that ruled out the other approach,
    kept because it explains why this is not simply a matter of turning a switch
    back on.

    The six cans are real and correctly measured off the connector drawing --
    13.9 x 12.6 mm, 26-38% full of the parts assigned to them, so not remotely
    too small. But enforcing them costs this layout dearly: rule errors went
    from 5 to 14 and courtyard overlap from 0 to 0.397 mm2, because a can is
    *exclusive* -- non-members are pushed out -- and the four enforced cans
    occupy the left strip that the DAC, clock and ADC anchors all need. U4 was
    exiled to 45.1 mm from the connector it drives.

    That is not a placer failure. It is a topology mismatch: on the real board
    the cans hold per-channel transformer and filter networks this capture does
    not model, and the drawing puts a 10 x 10 mm part at x 31-42 mm *outside*
    them, which is where the AD9747's LFCSP-72 belongs. Enforcing a geometry
    measured from a different front-end topology onto ours constrains the wrong
    parts to the wrong places.

    So the cans are kept as recorded information -- their positions and sizes
    are in the provenance, and a design that models the front end properly can
    switch them on -- but they do not constrain placement by default. The
    mounting holes and chamfer do: those are unambiguous, and cost 23.5 mm2 of
    intrusion over a single part.
    """
    import dataclasses

    from bdgen.layout import mechanical as mech

    m = mech.alpha15_mechanical()
    if enforce_cans:
        return m
    inert = tuple(dataclasses.replace(c, exclusive=False, contain=False)
                  for c in m.cans)
    return dataclasses.replace(m, cans=inert)
