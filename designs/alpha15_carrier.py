"""The ALPHA15 as a *carrier* board, with the SoC on a mezzanine.

The real ALPHA15 does not carry its processor. The assembly render in
``references/P+R references/koheron_ALPHA15_V1_REV1.pdf`` shows a heatsink
covering the middle of the board with a fine-pitch connector strip beside it,
and the processor underneath on a separate card. This module builds that
arrangement from the monolithic capture in :mod:`alpha15_polarfire`, rather than
being a second copy of the design.

Why a transformation and not a second design
--------------------------------------------
Two captures of the same board diverge. The monolithic design is where parts,
pinouts and provenance live and where every rule already runs; expressing the
partition as a function of it means the split can be re-derived after any change
upstream, and it means the *boundary* is computed rather than transcribed. The
143 nets that cross it are not a number anybody typed in -- they fall out of
which parts moved.

What moves, and why each one has to
-----------------------------------
``U1`` the MPFS095T, ``U7`` the DDR4, ``U9`` the boot flash and ``U20`` the PMIC,
together with every part the capture recorded as belonging to one of them: 112
parts, 1118 mm2 of courtyard, 28.9% of the design.

* ``U7`` is not a judgement call. A fly-by DDR4 bus has to stay within inches of
  its controller, so the memory goes wherever the controller goes or the
  interface does not close timing. Splitting them was never an option.
* ``U9`` is read only by the SoC, at power-on, over a dedicated SPI. Nothing on
  the carrier ever addresses it.
* ``U20`` is the interesting one, and the reason this module carries a decision
  rather than just a filter. The MCP16502 is the PMIC Microchip ships
  specifically to sequence PolarFire SoC rails, and four of its six outputs
  (``VDD_0V6_VTT``, ``VDD_1V05``, ``VDD_1V2_DDR``, ``VDD_XCVR_VREF``) have
  exactly zero carrier users -- they exist only for U1 and U7.

  The remaining two do not: ``VDD_1V8`` has nine carrier users and ``VDD_2V5``
  has sixteen, including the DAC, both USB devices and the two headers. So the
  naive move strands them.

  Leaving U20 on the carrier instead is worse, and measurably so: the island
  draws 5165 mA, of which 3200 mA is ``VDD_1V05`` at 1.05 V. Pushing 3.2 A of a
  1.05 V core rail across a 0.5 mm mezzanine connector means both an
  unaffordable IR drop against the tolerance and a return-current problem in the
  connector. Regulating locally and shipping 5 V across is the reason SoMs are
  built the way they are.

  So U20 travels with the SoC, and the two shared rails are *exported back*
  across the connector from the mezzanine PMIC. That needs no new regulator on
  either side, which is what makes it the right answer rather than merely a
  workable one: the alternative was inventing two carrier LDOs.

The connector
-------------
Hirose FX10A-120S-SV, 0.5 mm pitch, 2 x 60, 38.5 x 8.7 mm -- two of them, 240
positions. The measured strip on the real board is a ~0.6 mm pitch, ~100
position, 62.5 mm run (counted off the render at 9.96 px/mm), so a single
standard FX10 is not quite it; the largest available is 2 x 84. Two 2 x 60 parts
give 240 positions against a requirement of about 222, and two connectors is
also the more sensible mechanical answer for a card this size.

Position budget, as built:

==============================  ======
138 signal nets                    138
ground, interleaved 1 per 2         69
5 V in, 7 contacts                   7
ground return, 7 contacts            7
2.5 V and 1.8 V exported back        3
3.3 V in                             1
==============================  ======
total                              225
of 240 available                    94%

Power contacts are sized by what actually crosses, derated by two. The 5 V
figure is *derived* rather than declared: the island's rail draws come to
6.48 W, which at 85% switcher efficiency is 1526 mA in at 5 V. No such current
exists anywhere in the monolithic capture, because in the monolithic design
those rails are generated on the same board that uses them.
"""
from __future__ import annotations

import collections

import alpha15_polarfire
from bdgen.layout.model import Board
from bdgen.model import Instance, Load, Part, Pin, PinType as P

#: The parts that exist only because the MPFS095T does. Everything the capture
#: recorded as belonging to one of these travels with it.
ISLAND_ROOTS = ("U1", "U7", "U9", "U20")

#: The mezzanine interface: a 200-position SO-DIMM edge socket.
#:
#: Selected by measurement rather than by preference, after two wrong guesses.
#: The contact strip on the assembly render is 62.54 mm long with an apparent
#: mark spacing of 0.599 mm, counted at 9.96 px/mm. Candidates, by how well their
#: real contact span matches that:
#:
#:   ==================  =========  =======  ==========  ========
#:   part                positions  pitch    span mm     error
#:   ==================  =========  =======  ==========  ========
#:   SO-DIMM 200         200        0.6      63.30       **+1.2%**
#:   DDR3 SO-DIMM 204    204        0.6      60.60       -3.1%
#:   DDR4 SO-DIMM 260    260        0.5      64.50       +3.1%
#:   Samtec MECF-60      120        1.27     74.93       +19.8%
#:   Samtec MECF-70      140        1.27     87.63       +40.1%
#:   ==================  =========  =======  ==========  ========
#:
#: The two MECF parts are the ones this module used before, and they are 20% and
#: 40% out. They were chosen on position count and on the *class* of part being
#: right -- a module standing in an edge socket -- which it is: a SO-DIMM stands
#: at an angle in an edge socket retained by clips, which is exactly what "looks
#: like a mini PCI-E" describes. The class was right and the part was wrong, and
#: position count is a bad way to choose a connector when the geometry is
#: measurable.
#:
#: The 0.300 mm pad step in the footprint also explains the measurement: the two
#: rows are interleaved by half a pitch, so at 9.96 px/mm adjacent contacts merge
#: and every second one resolves -- reading as the 0.6 mm apparent spacing that a
#: pixel count gives, not the 0.3 mm the pads actually sit on.
#:
#: **And it carries the interface.** 200 positions against the 198 this boundary
#: needs: 138 signal, about 14 supply contacts, 46 grounds. That the best
#: geometric match is also the first part that fits is the strongest evidence
#: available that it is the right one -- the previous 53-net shortfall was an
#: artefact of a connector 40% too short, not a finding about the partition.
#:
#: Two contacts of margin is *tight*, and worth stating plainly rather than
#: celebrating: one more differential pair across the boundary and it overflows.
#: `layout.interface_capacity` reports that if it happens.
#:
#: The 1.8 V key is mechanical. SoM vendors build on the 200-pin DDR2 SO-DIMM
#: form factor with their own pinouts -- a Zynq-7020 module in this shape is a
#: standard product -- so the keying says nothing about the rails crossing it.
#: This design feeds the module 3.3 V; see `_power_plan`.
MEZZ_SOCKET = {
    "ref": "J14",
    "mpn": "SO-DIMM-200",
    # The generated *socket*, not the stock card edge. Two reasons, and the
    # second is the one that mattered:
    #
    #   * ``SODIMM-200_1.8V_Card_edge`` is the **module** side -- the gold
    #     fingers on the SO-DIMM itself, 100 per face alternating every 0.300 mm.
    #     It even carries ``Edge.Cuts`` geometry, because it describes the
    #     module's own board outline. Placing it on the carrier would have put
    #     stray board outline into the emitted PCB.
    #   * its courtyard is 68.60 x 27.91 = 1915 mm2, and **93% of that depth
    #     contains no pad**. The depth is the module standing over the carrier,
    #     not the socket. Reserved as exclusive courtyard it made the carrier
    #     measure 3% *more* wirelength than the monolithic board after removing
    #     112 parts -- the comparison was against a socket that reserved more
    #     area than the SoC island freed.
    #
    # The generated socket keeps the verified contact x positions and puts the
    # courtyard around the socket body: 69.10 x 7.50 = 518 mm2, a 3.7x
    # reduction. The module envelope above it is a real constraint on *tall*
    # parts and is recorded in TODO.md, because every keepout this framework has
    # is exclusive and there is nowhere honest to put a height limit yet.
    "footprint": "bdgen_local:SODIMM_200_P0.6mm_Socket_ALPHA15",
    "positions": 200,
    "value": "SoC mezzanine, 200-pin SO-DIMM",
}

#: Reference designators, in allocation order.
MEZZ_REFS = (MEZZ_SOCKET["ref"],)

#: One ground per this many single-ended lines on the general connector.
GROUND_PER_SINGLE_ENDED = 4

#: One ground position after every this many signal positions. 0.5 mm pitch with
#: differential pairs among the signals wants a return close to every pair; 2 is
#: the coarsest ratio that still puts a ground adjacent to every pair.
GROUND_EVERY = 2

#: Current one 0.5 mm FX10 contact is rated to carry, in mA.
CONTACT_MA = 500.0

#: Rails the mezzanine PMIC generates and exports *back* to the carrier. These
#: are the ones a naive partition strands: the PMIC leaves, and sixteen carrier
#: parts still want 2.5 V from it.
FEED_BACK = ("VDD_1V8", "VDD_2V5")


def _mezz_part(spec: dict) -> Part:
    """The card-edge socket as a part: N positions, numbered as the footprint."""
    n = spec["positions"]
    pins = [Pin(str(i), "P%d" % i, P.PASSIVE) for i in range(1, n + 1)]
    return Part(
        key="conn_mezzanine_%s" % spec["mpn"].lower().replace("-", "_"),
        mpn=spec["mpn"],
        manufacturer="generic SO-DIMM",
        description="%d-position 0.6 mm SO-DIMM edge socket; the SoC module "
                    "stands in it at an angle, retained by clips" % n,
        footprint=spec["footprint"],
        pins=pins,
        attributes={"provisional_pins": False,
                    "positions": n,
                    "pitch_mm": 0.6,
                    "contact_ma": CONTACT_MA,
                    "card_edge_socket": True,
                    "pin_source": "footprint pad set, positions 1..%d" % n,
                    "mates_with": "gold fingers on the SoC module"})


def island_refs(design) -> set:
    """Every ref that travels to the mezzanine.

    Ownership comes from what the capture recorded when each support part was
    created, not from a reconstruction of the netlist afterwards -- see
    DECISIONS D-009. That matters here more than it does for placement: a
    decoupling capacitor assigned to the wrong parent would be left behind on
    the carrier, 60 mm from the pin it decouples, and nothing downstream would
    notice.
    """
    from bdgen.layout import pipeline
    own = dict(pipeline.ownership_pairs(design))
    refs = set(ISLAND_ROOTS)
    refs |= {aux for aux, parent in own.items() if parent in ISLAND_ROOTS}
    return {r for r in refs if r in design.instances}


def boundary_nets(design, island: set) -> list:
    """Nets with connections on both sides, in a stable order.

    A net entirely inside the island goes to the mezzanine with it and never
    appears on the carrier. A net entirely outside is untouched. Only the ones
    that straddle need a connector position, and there is no way to know which
    those are without doing the partition first -- which is the argument for
    computing the boundary instead of declaring it.
    """
    out = []
    for name, net in sorted(design.nets.items()):
        refs = {c.ref for c in net.connections}
        if refs & island and refs - island:
            out.append(name)
    return out


#: Assumed efficiency of the mezzanine's own switchers, for turning its rail
#: draws back into an input current. Conservative for an MCP16502 at these
#: currents, which is the direction that costs contacts rather than reliability.
MEZZ_EFFICIENCY = 0.85

#: Derating on every power contact count. Two, because contact resistance rises
#: with mating cycles and because current does not share equally across parallel
#: contacts -- the outermost pair in a row carries more than its share.
CONTACT_MARGIN = 2.0


def _contacts(ma: float) -> int:
    """Parallel 0.5 mm contacts needed to carry ``ma``, derated."""
    if ma <= 0.0:
        return 1
    return max(1, int(-(-(ma * CONTACT_MARGIN) // CONTACT_MA)))


def _is_gnd(name: str) -> bool:
    n = (name or "").upper()
    return n.startswith("GND") or n in ("VSS", "AGND", "DGND", "PGND")


def _power_plan(design, island: set, crossing, island_loads) -> dict:
    """``{rail: contact_count}`` for everything crossing the connector.

    The first version of this sized each rail from its *regulator's* budget, on
    the general principle that copper should survive whatever the source can
    deliver. That principle is right for a trace and wrong here, and the error
    was visible in the output: ``VDD_3V3`` drew ten contacts to carry a 140 mA
    mezzanine load, because the carrier's 3.3 V budget covers the whole board.
    239 of 240 positions went to a partition that actually needs about 150.

    A feed to a daughter card is sized by what the daughter card takes, not by
    what the supply upstream could source into a short. So:

    * ``VDD_5V0`` is derived, not declared. The mezzanine's own rail draws give
      its power; that over the input voltage and the switcher efficiency gives
      the input current. Nothing in the capture states it, because in the
      monolithic design there is no such current.
    * ``VDD_3V3`` crosses at the island's own declared draw.
    * ``VDD_1V8`` and ``VDD_2V5`` cross the other way, so they are sized by what
      the *carrier* takes of them, which is what remains once the island's share
      is removed.
    """
    plan = {}

    # Total power the mezzanine has to generate, from its own rail draws.
    watts = 0.0
    for rail, ma in island_loads.items():
        r = design.rails.get(rail)
        v = float(getattr(r, "voltage", 0.0) or 0.0)
        watts += v * ma / 1000.0

    # Which rail feeds it is *derived*, not assumed. An earlier version named
    # ``VDD_5V0`` in a constant, and that was wrong twice over: it hardcoded a
    # fact about the design into the transformation, and the fact itself was
    # wrong -- the PMIC's input pins were on 5 V while all four of its outputs
    # declared ``parent="VDD_3V3"``. Once the wiring was corrected to match the
    # declared tree, a hardcoded 5 V feed kept sizing contacts for a rail the
    # mezzanine does not draw from, and kept reporting it over budget.
    #
    # So the feed is whatever the departing regulators actually take input
    # from: a crossing rail that the carrier still sources.
    feed = []
    for name in sorted(crossing):
        r = design.rails.get(name)
        if r is None or _is_gnd(name):
            continue
        if r.source_ref and r.source_ref not in island and name not in FEED_BACK:
            feed.append(name)
    # the highest-voltage feed carries the conversion load; any others are
    # housekeeping taps consumed directly
    feed.sort(key=lambda n: -float(getattr(design.rails[n], "voltage", 0) or 0))

    in_ma = 0.0
    primary = feed[0] if feed else ""
    for name in feed:
        v = float(getattr(design.rails[name], "voltage", 0.0) or 0.0)
        if name == primary and watts > 0.0 and v > 0.0:
            in_ma = watts / (v * MEZZ_EFFICIENCY) * 1000.0
            plan[name] = _contacts(in_ma)
        else:
            plan[name] = _contacts(island_loads.get(name, 0.0))

    for rail in FEED_BACK:
        carrier_ma = sum(l.current_ma for l in design.loads
                         if l.rail == rail and l.ref not in island)
        plan[rail] = _contacts(carrier_ma)

    plan["_watts"] = watts
    plan["_in_ma"] = in_ma
    plan["_primary"] = primary
    return plan


#: The carrier keeps the monolithic board's outline: it is the same product,
#: with the processor lifted onto a card, so the enclosure does not change.
CARRIER_MM = (102.0, 99.0)


def board() -> Board:
    """The carrier outline, for passing to ``pipeline.run(board=...)``.

    The layer count is the point of this function existing. Until it did, the
    carrier had no board declaration at all and inherited ``Board``'s default
    of four, while the mezzanine's docstring described the carrier as
    "four layer" in prose next door -- two statements of a number nobody had
    decided, with nothing comparing either to the design.

    Eight, and not by preference: ``bdgen.layercount`` puts the minimum at
    eight, and the term that sets it is **power distribution, not escape**.
    The carrier has no BGA -- the densest thing on it is a 200-pin SO-DIMM
    connector, which is two rows and escapes laterally -- but it does carry
    fifteen rails and twenty-nine controlled-impedance differential pairs. A
    four-layer stack offers one power layer, and splitting it fifteen ways
    leaves no region of it solid enough to reference an impedance-controlled
    pair against, which is the one defect that cannot be fixed later in
    routing. ``fab.layer_count`` checks this against the design rather than
    against this comment.
    """
    return Board(width_mm=CARRIER_MM[0], height_mm=CARRIER_MM[1],
                 margin_mm=1.0, layers=8,
                 origin_note="ALPHA15 carrier, 102 x 99 mm, eight layers: "
                             "15 rails and 29 impedance pairs, no BGA. "
                             "See bdgen.layercount and D-011.")


def build(package: str = "FCVG784", **kw) -> tuple:
    """The carrier board: the full design minus the SoC island.

    Returns the same ``(design, package, spec)`` triple as
    :func:`alpha15_polarfire.build`, so every rule, report and placement path
    takes it unchanged.
    """
    design, pkg, spec = alpha15_polarfire.build(package=package, **kw)
    island = island_refs(design)
    crossing = boundary_nets(design, island)

    # -- the connector ----------------------------------------------------
    part = _mezz_part(MEZZ_SOCKET)
    ref = MEZZ_SOCKET["ref"]
    design.add_instance(Instance(
        ref=ref, part=part, value=MEZZ_SOCKET["value"],
        attributes={"mezzanine_interface": True}))

    # One pool, allocated in priority order, and it is allowed to run out.
    #
    # Raising on overflow was the previous behaviour and it is wrong here: the
    # interface genuinely does not fit, and a build that refuses to complete
    # cannot be checked, placed or reported on. Dropping nets silently is worse.
    # So allocation stops when the socket is full and the remainder is recorded,
    # where `layout.mezzanine_capacity` reports it as an error against the
    # design rather than a paragraph in a document.
    #
    # Priority order matters because it decides *what* gets left out. Supplies
    # first -- a rail short of contacts is a thermal problem, not a routing one.
    # Then differential pairs with their returns, because a pair without an
    # adjacent ground is worse than a pair not carried at all. Single-ended
    # lines last, since those are the ones that can be muxed, serialised or
    # moved onto the module in a redesign.
    free = [(ref, str(i)) for i in range(1, MEZZ_SOCKET["positions"] + 1)]
    cursor = {"at": 0}
    unallocated = []

    def take():
        if cursor["at"] >= len(free):
            return None
        p = free[cursor["at"]]
        cursor["at"] += 1
        return p

    assigned = {}

    def place_net(name):
        p = take()
        if p is None:
            unallocated.append(name)
            return False
        design.connect(name, (p[0], p[1]))
        assigned.setdefault(name, []).append(int(p[1]))
        return True

    # Loads have to be totalled before the island is removed, because that is
    # what sizes the power contacts.
    island_loads = collections.Counter()
    for l in design.loads:
        if l.ref in island:
            island_loads[l.rail] += l.current_ma

    plan = _power_plan(design, island, crossing, island_loads)
    mezz_watts = plan.pop("_watts")
    mezz_in_ma = plan.pop("_in_ma")
    mezz_feed = plan.pop("_primary")
    power_map = {}
    ground_ref = "GND"
    for rail, n in sorted(plan.items()):
        if rail not in design.nets:
            continue
        got = []
        for _k in range(n):
            p = take()
            if p is None:
                break
            got.append(p)
            design.connect(rail, (p[0], p[1]))
            assigned.setdefault(rail, []).append(int(p[1]))
        power_map[rail] = got
    gnd_contacts = max([len(v) for v in power_map.values()] or [1])
    got = []
    for _k in range(gnd_contacts):
        p = take()
        if p is None:
            break
        got.append(p)
        design.connect(ground_ref, (p[0], p[1]))
        assigned.setdefault(ground_ref, []).append(int(p[1]))
    power_map[ground_ref] = got

    # -- signals, in priority order ---------------------------------------
    signal_nets = [n for n in crossing
                   if n not in power_map and n != ground_ref]
    diff = [n for n in signal_nets
            if getattr(design.nets[n], "diff_pair", "")]
    single = [n for n in signal_nets if n not in set(diff)]

    # Pairs kept together and each given its own ground. Grouping by
    # `diff_pair` rather than by name order is what makes that possible: the P
    # and N halves are not adjacent alphabetically for every naming scheme, and
    # a pair split across the socket has no usable return.
    by_pair = {}
    for n in diff:
        by_pair.setdefault(design.nets[n].diff_pair, []).append(n)
    for pair in sorted(by_pair):
        members = sorted(by_pair[pair])
        if cursor["at"] + len(members) + 1 > len(free):
            unallocated.extend(members)      # do not split a pair
            continue
        for n in members:
            place_net(n)
        g = take()
        if g is not None:
            design.connect(ground_ref, (g[0], g[1]))
            assigned.setdefault(ground_ref, []).append(int(g[1]))

    since = 0
    for name in sorted(single):
        if not place_net(name):
            continue
        since += 1
        if since >= GROUND_PER_SINGLE_ENDED:
            since = 0
            g = take()
            if g is not None:
                design.connect(ground_ref, (g[0], g[1]))

    used = cursor["at"]
    per_connector = {ref: {"used": used, "of": len(free),
                           "mpn": MEZZ_SOCKET["mpn"]}}

    # -- remove the island ------------------------------------------------
    for ref in island:
        design.instances.pop(ref, None)
    dropped = []
    for name in list(design.nets):
        net = design.nets[name]
        net.connections = [c for c in net.connections if c.ref not in island]
        if not net.connections:
            del design.nets[name]
            dropped.append(name)

    # Loads move with their parts, but the current still crosses the connector,
    # so the carrier's own view of it is re-declared against J14. Dropping it
    # outright would let the power tree balance against a board that no longer
    # exists -- the 5 V regulator would look 1.5 A less loaded than it is.
    for l in list(design.loads):
        if l.ref in island:
            design.loads.remove(l)
    # The 5 V feed is the real load the carrier now carries: the island's
    # low-voltage rails are generated on the far side of the connector, so the
    # carrier never sources them and must not be told that it does.
    if mezz_in_ma > 0.0 and mezz_feed and mezz_feed in design.nets:
        design.loads.append(Load(
            rail=mezz_feed, ref=MEZZ_REFS[0],
            current_ma=round(mezz_in_ma, 1),
            description="SoC mezzanine, %.1f W at %.0f%% efficiency"
                        % (mezz_watts, 100 * MEZZ_EFFICIENCY)))
    # The 3.3 V that crosses is drawn by real parts on the far side, so it
    # stays a declared load, just attributed to the connector.
    if island_loads.get("VDD_3V3") and "VDD_3V3" in design.nets:
        design.loads.append(Load(
            rail="VDD_3V3", ref=MEZZ_REFS[0],
            current_ma=island_loads["VDD_3V3"],
            description="SoC mezzanine 3.3 V housekeeping"))

    # Rails the departed PMIC sourced are now presented at the connector; the
    # ones nothing on the carrier uses leave with it.
    for name, rail in list(design.rails.items()):
        if rail.source_ref in island:
            if name in design.nets:
                rail.source_ref = MEZZ_REFS[0]
            else:
                del design.rails[name]

    design.metadata["mezzanine"] = {
        "roots": list(ISLAND_ROOTS),
        "parts_moved": len(island),
        "refs_moved": sorted(island),
        "boundary_nets": len(crossing),
        "signal_nets": len(signal_nets),
        "positions_used": used,
        "positions_available": sum(i["of"] for i in per_connector.values()),
        "connectors": per_connector,
        "differential_pairs": len(by_pair),
        "single_ended": len(single),
        "unallocated": sorted(unallocated),
        "shortfall": len(unallocated),
        # The net -> socket position map. Recorded because the module on the far
        # side has to mate with it: its finger N must carry the same net as this
        # socket's position N, and nothing else in the repository knows that
        # mapping. `alpha15_mezzanine` reads it.
        "net_positions": {k: sorted(v) for k, v in sorted(assigned.items())},
        "power_contacts": {k: len(v) for k, v in sorted(power_map.items())},
        "island_load_ma": dict(island_loads),
        "mezzanine_watts": round(mezz_watts, 2),
        "mezzanine_feed_rail": mezz_feed,
        "mezzanine_feed_ma": round(mezz_in_ma, 1),
        "nets_gone_with_the_island": dropped,
        "exported_back": list(FEED_BACK),
    }
    design.name = design.name + " carrier"
    return design, pkg, spec


if __name__ == "__main__":
    d, _p, _s = build()
    m = d.metadata["mezzanine"]
    print("carrier: %d parts, %d nets" % (len(d.instances), len(d.nets)))
    print("moved  : %d parts to the mezzanine" % m["parts_moved"])
    print("boundary: %d nets (%d signal)"
          % (m["boundary_nets"], m["signal_nets"]))
    for cref, info in sorted(m["connectors"].items()):
        print("%s %-22s %3d of %3d positions"
              % (cref, info["mpn"], info["used"], info["of"]))
    print("shortfall: %d nets could not be carried" % m["shortfall"])
    print("power contacts:", m["power_contacts"])
    print("island draw:", m["island_load_ma"])
    print("nets that left with the island: %d"
          % len(m["nets_gone_with_the_island"]))


# --------------------------------------------------------------------------
# Stackup
# --------------------------------------------------------------------------

def stackup():
    """The carrier's own eight-layer stack.

    Picked up by ``agent._stackup_for`` through the ``stackup()`` convention.
    Before that convention existed the export path imported
    ``alpha15_stackup`` unconditionally, so this board -- which has no BGA and
    two fewer layers -- would have been emitted on the monolith's ten-layer
    stack with nothing reporting the substitution.

    Eight layers, four of them signal. What the carrier does *not* have is the
    escape problem: the SoC and the DDR4 both left with the mezzanine, and the
    densest thing remaining is a 200-pin SO-DIMM socket, which is two rows and
    escapes sideways. What it does have is fifteen rails and twenty-nine
    controlled-impedance pairs, so the count is set by how many solid
    references the power distribution can leave intact -- see
    :mod:`bdgen.layercount`.
    """
    from bdgen.stackup import Layer, Stackup
    return Stackup(
        name="ALPHA15-PolarFire carrier 8-layer",
        finished_thickness_mm=1.60,
        material="FR-4, Dk 4.3 / Df 0.02 at 1 GHz (Isola 370HR class)",
        layers=[
            Layer("L1_TOP",    "signal", "components, RF in/out, SMA field",
                  dielectric_mm=0.100),
            Layer("L2_GND1",   "plane",  "reference for L1 and L3",
                  dielectric_mm=0.200, pour=("GND",)),
            Layer("L3_SIG2",   "signal", "LVDS and SGMII pairs",
                  dielectric_mm=0.100),
            Layer("L4_PWR1",   "plane",  "VDD_3V3 / VDD_2V5 / VDD_1V8 split",
                  dielectric_mm=0.200,
                  pour=("VDD_3V3", "VDD_2V5", "VDD_1V8")),
            # One GND net in the capture, so the island is a full ground
            # plane plus this note -- see the same comment on the monolithic
            # stackup, which is where the reasoning lives.
            Layer("L5_GND2",   "plane",  "analog island under the converters",
                  dielectric_mm=0.200, pour=("GND",)),
            Layer("L6_SIG3",   "signal", "mezzanine fan-out, slow I/O",
                  dielectric_mm=0.100),
            Layer("L7_GND3",   "plane",  "reference for L6 and L8",
                  dielectric_mm=0.100, pour=("GND",)),
            Layer("L8_BOTTOM", "signal", "decoupling, expansion, test"),
        ],
        notes=(
            "L5 is a second ground rather than a second power plane, for the\n"
            "same reason L6 is on the monolithic board: the analogue section\n"
            "needs a reference carrying no switching return current. Island it\n"
            "under the ADC/DAC/clock region and stitch at one point.\n"
            "\n"
            "Every signal layer has a plane on both sides. That is what costs\n"
            "the eighth layer, and it is not negotiable with 29 impedance\n"
            "pairs on the board -- a pair referenced to a plane that is split\n"
            "underneath it has no defined impedance at all, and no amount of\n"
            "routing care recovers it."
        ),
    )


def impedance_plan(stack) -> list:
    """Trace geometry per net class, from this stack's dielectric heights."""
    from bdgen.stackup import (solve_width, solve_diff, microstrip_z0,
                               stripline_z0)
    dk = 4.3
    rows = []

    # L1 microstrip over L2, 0.100 mm prepreg -- same geometry as the monolith
    h_ms = 0.100
    w = solve_width(50, h_ms, dk, stripline=False)
    rows.append(dict(net_class="default / rf_analog / clock",
                     layer="L1 (microstrip)", target="50 ohm SE",
                     width_mm=w, gap_mm=None,
                     achieved=round(microstrip_z0(w, h_ms, 0.035, dk), 1)))

    # L3 stripline between L2 and L4: 0.200 + 0.100
    h_sl = 0.300
    s100 = 0.13
    w100, z100 = solve_diff(100, h_sl, s100, dk, stripline=True)
    rows.append(dict(net_class="lvds / sgmii / xcvr",
                     layer="L3 (stripline)", target="100 ohm diff",
                     width_mm=w100, gap_mm=s100, achieved=z100))

    # The carrier keeps one ddr4_addr net -- the mezzanine's DDR is not here,
    # but the class survives the partition, so it still needs a geometry.
    w40 = solve_width(40, h_sl, dk, stripline=True)
    rows.append(dict(net_class="ddr4_addr", layer="L3 (stripline)",
                     target="40 ohm SE", width_mm=w40, gap_mm=None,
                     achieved=round(stripline_z0(w40, h_sl, 0.035, dk), 1)))

    # L6 stripline between L5 and L7: 0.200 + 0.100
    h_sl6 = 0.300
    w100b, z100b = solve_diff(100, h_sl6, s100, dk, stripline=True)
    rows.append(dict(net_class="usb", layer="L6 (stripline)",
                     target="100 ohm diff", width_mm=w100b, gap_mm=s100,
                     achieved=z100b))
    return rows
