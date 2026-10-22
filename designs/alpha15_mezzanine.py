"""The SoC mezzanine: the other side of the connector the carrier stops at.

:mod:`alpha15_carrier` removes the SoC island from the monolithic capture and
terminates 142 nets at a 200-pin SO-DIMM socket. Nothing modelled the board that
plugs into it, so half the partition existed only as an assertion -- the carrier
could be checked and placed while the thing it depends on could not.

This is the mirror image. Same transformation, opposite side: keep the island,
drop the carrier, and terminate the same boundary nets on the module's gold
fingers.

Mating is the point, and it is derived rather than restated
------------------------------------------------------------
A module whose finger 47 carries a different net from the socket's position 47 is
scrap. So the pin assignment is not written here at all: it is read from
``alpha15_carrier``'s ``net_positions`` metadata, which is the record of what
that module actually allocated. Two independent transcriptions of a 200-position
pinout would diverge, and the divergence would be invisible until a board came
back.

The footprint is the one the carrier could not use
--------------------------------------------------
``Connector_PCBEdge:SODIMM-200_1.8V_Card_edge`` -- 200 gold fingers, 100 per
face, alternating every 0.300 mm over 63.30 mm with one 3.9 mm key notch. That
footprint was tried on the carrier first and was wrong there for exactly the
reason it is right here: it describes the *module* side, and it carries
``Edge.Cuts`` geometry because it defines the module's own board outline. On the
carrier that would have emitted stray outline into the PCB; on the module it is
the outline.

What this board is expected to fail at, stated up front
--------------------------------------------------------
The island is 112 parts and 1118 mm2 of courtyard on a 67.6 x 30 mm card --
**55% utilisation, single-sided**. Real SoMs reach that and higher, but they do
it by putting the FPGA's decoupling on the back face, directly under the BGA,
where the loop area is smallest. This framework places everything on one side:
``Placement.side`` exists but the emitter contract has no ``side`` field, so
bottom-side placement cannot be expressed, let alone emitted. See TODO.md.

So a legal single-sided placement here is not the same thing as a good module,
and 68 decoupling capacitors arranged around a 25 mm BGA rather than beneath it
is worse than it looks on the metric. The number to watch is not overlap, which
the legaliser will drive to zero regardless, but where the decoupling ends up
relative to the pins it serves.
"""
from __future__ import annotations

import alpha15_polarfire
import alpha15_carrier
from bdgen.model import Instance, Part, Pin, PinType as P
from bdgen.layout.model import Board

#: The module's own outline. 67.6 x 30.0 mm is the standard 200-pin SO-DIMM
#: card; the stock footprint's own outline is 68.60 x 27.91, and the difference
#: is the moulding tolerance either side of the fingers. The standard figure is
#: taken because it is the one a fabricator and an enclosure both recognise.
MODULE_MM = (67.6, 30.0)

#: The module-side card edge. 200 fingers, 100 per face.
# The generated fingers-only footprint, not the stock one. The stock
# SODIMM-200_1.8V_Card_edge has a 68.60 x 27.91 mm courtyard because it
# describes the module's *board outline*; used as a component courtyard it
# reserved 94% of the module and produced 1437 mm2 of overlap, including the
# whole of U1's 625 mm2. This is 64.40 x 2.85 = 184 mm2, a 10.4x reduction, with
# the same 200 pads -- 100 per face, alternating every 0.300 mm.
#
# Worth recording that this was the *same* mistake made on the carrier and
# diagnosed there, then repeated here two hours later. A board outline is not a
# part, in either direction.
FINGER_FOOTPRINT = "bdgen_local:SODIMM_200_Fingers_ALPHA15"
FINGER_POSITIONS = 200

#: Reference designator for the card edge on the module.
EDGE_REF = "J20"


def _edge_part() -> Part:
    """The module's gold fingers as a part.

    Pin numbers are the *socket position* numbers, because that is what mating
    means: finger N touches position N. Naming them anything else would make the
    map from ``alpha15_carrier`` unusable without a translation table, and a
    translation table is the thing this module exists to avoid.
    """
    pins = [Pin(str(i), "F%d" % i, P.PASSIVE)
            for i in range(1, FINGER_POSITIONS + 1)]
    return Part(
        key="module_edge_sodimm_200",
        mpn="SO-DIMM-200-fingers",
        manufacturer="board copper",
        description="200 gold fingers, 100 per face, 0.6 mm effective pitch; "
                    "the module half of the mezzanine interface",
        footprint=FINGER_FOOTPRINT,
        pins=pins,
        attributes={"provisional_pins": False,
                    "positions": FINGER_POSITIONS,
                    "pitch_mm": 0.6,
                    "card_edge": True,
                    "requires_edge_plating": True,
                    "pin_source": "footprint pad set, fingers 1..200",
                    "mates_with": "the carrier's SO-DIMM socket, position for "
                                  "position"})


def constraints():
    """Layout requirements for the module. One, and it is not negotiable.

    The gold fingers *are* the board edge: they run onto the outline and the edge
    is plated and chamfered. Without saying so the placer treats J20 as an
    ordinary part and can put a 64 mm strip of edge connector in the middle of
    the card, which is not a layout to be improved but a board that cannot be
    inserted.

    ``flush`` puts the pads on the outline rather than setting them back by the
    copper-edge clearance, which is the card-edge behaviour added for the
    carrier's expansion connector -- see ``constraints._flush_setback``.
    """
    from bdgen.layout.constraints import EdgeGroup, LayoutConstraints
    return LayoutConstraints(edge_groups=[
        EdgeGroup(name="module_fingers", edge="bottom", refs=("J20",),
                  order="given", flush=True, rotation=180, spacing_mm=0.0)])


#: A 200-pin SO-DIMM card is 1.0 mm +/- 0.1 (JEDEC). Not a design choice: the
#: socket's contact gap sets it, and a card outside it does not seat. No local
#: source in ``references/`` -- this comes from the form factor, and it is the
#: number the whole stackup below is forced by, so it is worth a quote check.
CARD_THICKNESS_MM = 1.00


def board() -> Board:
    """The module outline, for passing to ``pipeline.run(board=...)``.

    **Eight layers, not six and not ten**, and the reason is a collision
    between two constraints rather than a preference.

    The card carries the two hardest parts on the design -- the 784-ball
    FCVG784 and the DDR4 -- on 2028 mm2, a fifth of the monolithic board's
    area. By escape demand alone it wants what the monolith got. But a SO-DIMM
    card is 1.0 mm thick, and ten layers in 1.0 mm leaves 0.072 mm of
    dielectric, at which 50 ohm microstrip needs a **0.093 mm** trace -- below
    PCBWay's 0.10 mm inner-layer floor. Ten layers here is not manufacturable
    at the impedance the netlist declares.

    Eight layers in 1.0 mm gives 0.103 mm dielectrics and a 0.151 mm 50 ohm
    trace, comfortably above the floor. The thinner card also *helps* where the
    monolith struggled: via aspect ratio is 5.0:1 against the monolith's 8.0:1,
    so the escape via has margin it did not have before.

    ``via_in_pad`` carries over from D-024 -- same package, same escape.
    """
    return Board(width_mm=MODULE_MM[0], height_mm=MODULE_MM[1], margin_mm=1.0,
                 layers=8, via_in_pad=True,
                 origin_note="200-pin SO-DIMM card, 67.6 x 30.0 mm, 1.0 mm "
                             "thick. Eight layers: ten would need 0.093 mm "
                             "traces at this thickness, under the 0.10 mm "
                             "inner-layer floor. See D-028.")


def stackup():
    """The module's own eight-layer stack at 1.0 mm.

    Picked up by ``agent._stackup_for`` through the ``stackup()`` convention.
    Without it the export fell back to the monolithic ten-layer stack -- a
    1.6 mm stackup on a card that has to be 1.0 mm to seat in its socket.
    """
    from bdgen.stackup import Layer, Stackup
    d = 0.103          # (1.00 - 8 x 0.035) / 7
    return Stackup(
        name="ALPHA15-PolarFire mezzanine 8-layer",
        finished_thickness_mm=CARD_THICKNESS_MM,
        material="FR-4, Dk 4.3 / Df 0.02 at 1 GHz (Isola 370HR class)",
        layers=[
            Layer("M1_TOP",    "signal", "FCVG784, DDR4, escape",
                  dielectric_mm=d),
            Layer("M2_GND1",   "plane",  "reference for M1 and M3",
                  dielectric_mm=d, pour=("GND",)),
            Layer("M3_SIG2",   "signal", "DDR4 byte lanes", dielectric_mm=d),
            Layer("M4_PWR1",   "plane",  "VDD_1V05 core flood",
                  dielectric_mm=d, pour=("VDD_1V05",)),
            Layer("M5_GND2",   "plane",  "reference for M4 and M6",
                  dielectric_mm=d, pour=("GND",)),
            Layer("M6_SIG3",   "signal", "DDR4 address-command, MSSIO",
                  dielectric_mm=d),
            Layer("M7_GND3",   "plane",  "reference for M6 and M8",
                  dielectric_mm=d, pour=("GND",)),
            Layer("M8_BOTTOM", "signal", "decoupling, slow I/O"),
        ],
        notes=(
            "1.0 mm finished, because the SO-DIMM socket sets it. That "
            "drives everything else: 0.103 mm dielectrics, and a 0.151 mm "
            "trace for 50 ohm rather than the monolith's 0.219 mm. The "
            "compensation is via aspect ratio -- 5.0:1 here against 8.0:1 "
            "on the 1.6 mm monolith -- so the 0.20 mm escape via is a "
            "comfortable drill on this card, not a marginal one."
        ),
    )


def impedance_plan(stack) -> list:
    """Trace geometry per net class, from this stack's dielectric heights."""
    from bdgen.stackup import (solve_width, solve_diff, microstrip_z0,
                               stripline_z0)
    dk = 4.3
    h_ms = 0.103
    h_sl = 2 * 0.103 + 0.035
    rows = []
    w = solve_width(50, h_ms, dk, stripline=False)
    rows.append(dict(net_class="default", layer="M1 (microstrip)",
                     target="50 ohm SE", width_mm=w, gap_mm=None,
                     achieved=round(microstrip_z0(w, h_ms, 0.035, dk), 1)))
    s100 = 0.13
    w100, z100 = solve_diff(100, h_sl, s100, dk, stripline=True)
    rows.append(dict(net_class="lvds / sgmii", layer="M3 (stripline)",
                     target="100 ohm diff", width_mm=w100, gap_mm=s100,
                     achieved=z100))
    w40 = solve_width(40, h_sl, dk, stripline=True)
    rows.append(dict(net_class="ddr4_data", layer="M3 (stripline)",
                     target="40 ohm SE", width_mm=w40, gap_mm=None,
                     achieved=round(stripline_z0(w40, h_sl, 0.035, dk), 1)))
    s80 = 0.20
    w80, z80 = solve_diff(80, h_sl, s80, dk, stripline=True)
    rows.append(dict(net_class="ddr4_clk", layer="M3 (stripline)",
                     target="80 ohm diff", width_mm=w80, gap_mm=s80,
                     achieved=z80))
    w40b = solve_width(40, h_sl, dk, stripline=True)
    rows.append(dict(net_class="ddr4_addr", layer="M6 (stripline)",
                     target="40 ohm SE", width_mm=w40b, gap_mm=None,
                     achieved=round(stripline_z0(w40b, h_sl, 0.035, dk), 1)))
    return rows


def build(package: str = "FCVG784", **kw) -> tuple:
    """The mezzanine module. Returns ``(design, package, spec)``.

    The carrier is built first, and only to read its allocation. That is a real
    dependency and worth being explicit about: the two boards are two halves of
    one interface, and the half that assigns the positions has to be the one
    that is believed.
    """
    design, pkg, spec = alpha15_polarfire.build(package=package, **kw)
    island = alpha15_carrier.island_refs(design)
    crossing = set(alpha15_carrier.boundary_nets(design, island))

    carrier, _p, _s = alpha15_carrier.build(package=package, **kw)
    net_positions = carrier.metadata["mezzanine"]["net_positions"]
    unallocated = set(carrier.metadata["mezzanine"]["unallocated"])

    # -- the card edge -----------------------------------------------------
    design.add_instance(Instance(
        ref=EDGE_REF, part=_edge_part(),
        value="mezzanine fingers, 2x100",
        attributes={"mezzanine_interface": True}))
    for name, positions in sorted(net_positions.items()):
        if name not in design.nets:
            continue
        for pos in positions:
            design.connect(name, (EDGE_REF, str(pos)))

    # -- drop the carrier --------------------------------------------------
    for ref in list(design.instances):
        if ref in island or ref == EDGE_REF:
            continue
        del design.instances[ref]
    dropped = []
    for name in list(design.nets):
        net = design.nets[name]
        net.connections = [c for c in net.connections
                           if c.ref in design.instances]
        if not net.connections:
            del design.nets[name]
            dropped.append(name)

    # Loads follow their parts. The rails the module *receives* keep their
    # declared budget so the module's own power tree can still be checked; the
    # rails it generates keep their sources, which travelled with it.
    design.loads = [l for l in design.loads if l.ref in design.instances]
    for name, rail in list(design.rails.items()):
        if name not in design.nets:
            del design.rails[name]
            continue
        if rail.source_ref and rail.source_ref not in design.instances:
            # A rail whose regulator stayed on the carrier arrives here through
            # the connector, so on this board it is an *input*, not a derived
            # rail. Leaving the parent pointing at a rail that no longer exists
            # made `power.rail_tree` report `VDD_3V3 has unknown parent
            # VIN_12V` -- correctly: the tree said this board generates 3.3 V
            # from 12 V, and it does no such thing.
            rail.source_ref = EDGE_REF
            rail.parent = ""
            try:
                rail.kind = "input"
            except Exception:
                pass

    design.metadata["mezzanine_module"] = {
        "parts": len(design.instances),
        "island_roots": list(alpha15_carrier.ISLAND_ROOTS),
        "boundary_nets": len(crossing),
        "fingers_used": sum(len(v) for v in net_positions.values()),
        "fingers_available": FINGER_POSITIONS,
        "not_carried": sorted(unallocated),
        "outline_mm": list(MODULE_MM),
        "nets_dropped_with_the_carrier": len(dropped),
    }
    design.name = design.name + " mezzanine"
    return design, pkg, spec


if __name__ == "__main__":
    d, _p, _s = build()
    m = d.metadata["mezzanine_module"]
    print("mezzanine: %d parts, %d nets on a %g x %g mm card"
          % (m["parts"], len(d.nets), *m["outline_mm"]))
    print("fingers: %d of %d used" % (m["fingers_used"],
                                      m["fingers_available"]))
    print("nets the interface could not carry: %d" % len(m["not_carried"]))
