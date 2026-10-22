"""Stackup for the ALPHA15-on-PolarFire board.

Driven by three things, in this order:

1. **BGA escape.** A 784-ball 0.8 mm-pitch package with 28 rows. Dogbone vias
   at 0.8 mm pitch leave roughly one routing channel between via pads, so a
   signal layer gets you about two ball rows. The used banks sit in the outer
   rows, but DDR (bank 6) and the fabric banks together still need four signal
   layers to escape without resorting to via-in-pad.

2. **Reference integrity.** Every signal layer needs a plane on both sides, or
   return current has nowhere to go when a trace changes layer. That is what
   sets the layer count as much as the escape does.

3. **Impedance targets** already declared in the netlist's net classes:
   100 ohm differential for LVDS and SGMII, 40 ohm single-ended and 80 ohm
   differential for DDR4, 50 ohm single-ended elsewhere.

Ten layers is the smallest stack that satisfies all three. Eight would force
either a signal layer with a single reference or via-in-pad under the BGA.

**Superseded in part, D-024.** The escape claim above -- "four signal layers
reach eight ball rows, enough for the banks in use" -- does not survive
measurement: 19 signals sit at ball rings 8-10, among them ``DDR_A10/A11/A16``,
``DDR_BA0/BA1``, both SGMII pairs and ``MSS_REFCLK_IN_P/N``. Those are MSS
balls, clustered near the die centre by the package rather than by any choice
made here, and a dogbone escape cannot reach them in eight rows.

The resolution is the one this docstring rules out: **via-in-pad is now
declared**, filled and capped, and the board stays at ten layers. Fourteen was
the alternative and it is worse -- it takes the board to ~2.34 mm, which puts
the 0.20 mm escape via at 11.7:1 aspect ratio against 8.0:1 today, past
ordinary plating, to avoid a process that is ordinary. The geometry below is
unchanged; what changed is that the deep MSS balls drop straight through their
own pads instead of dogboning out.
"""
from __future__ import annotations

from bdgen.stackup import (Layer, Stackup, differential_z0, solve_diff,
                           solve_width, stripline_z0, microstrip_z0)

#: 0.8 mm pitch, 28 x 28 grid, 23 x 23 mm body
BGA = dict(pitch_mm=0.8, rows=28, body_mm=23.0)

#: escape geometry that follows from the pitch
ESCAPE = dict(
    via_drill_mm=0.20,        # 8 mil laser/mechanical
    via_pad_mm=0.42,        # 0.45 until D-027: see the hole-to-copper rule
    antipad_mm=0.65,
    trace_mm=0.09,            # 3.5 mil between via pads at 0.8 mm pitch
    clearance_mm=0.09,
    # -- the fabricator this geometry is solved against (D-083) -----------
    # A 0.8 mm ball field is threadable with through vias only if one trace
    # fits between two via holes 0.8 mm apart: 0.8 - drill - 2 x (hole to
    # copper) >= trace.  JLCPCB's published 10-layer rule is 0.20 mm hole
    # edge to copper, which leaves 0.20 mm for a 0.10 mm trace; PCBWay's
    # standard tier publishes no 10-layer number and its advanced tier's
    # 0.254 mm leaves 0.092 mm, which is no trace at all (D-078).  The
    # hole-to-hole figure is PCBWay's 0.5 mm kept deliberately: JLCPCB allows
    # 0.2, and packing vias that close measured 0.8 points *worse*.
    fab="JLCPCB",
    hole_clearance_mm=0.20,   # via hole edge to track edge
    hole_to_hole_mm=0.50,     # via hole edge to via hole edge, other nets
    dru="references/JLCPCB_ALPHA15.kicad_dru",
)


#: Numbers taken from the vendor rule file, rather than from a default that
#: looks plausible.  They originate in ``references/PCBWay_ALPHA15.kicad_dru``
#: and are carried unchanged into ``references/JLCPCB_ALPHA15.kicad_dru``
#: (the file :data:`ESCAPE` now names), where JLCPCB publishes nothing
#: stricter.  Each is the rule text it comes from:
#:
#: ===================  =======================================  ========
#: key                  rule                                     value
#: ===================  =======================================  ========
#: pad_clearance_mm     "Pad to Track clearance"                 0.20 mm
#: inner_track_min_mm   "Minimum Trace Width ... (inner layer)"  0.10 mm
#: min_clearance_mm     "... Spacing (inner layer)"              0.09 mm
#: ===================  =======================================  ========
#:
#: ``edge_clearance_mm`` is the project's ``min_copper_edge_clearance``, which
#: the emitter writes from the same 0.3 mm the vendor's "Trace to Outline"
#: rule states.  The thermal spoke width is *not* here, because it is not a
#: vendor number -- see :meth:`bdgen.layout.pour.PourOptions.from_escape` for
#: the sweep that fixed it and why the ``power`` net class width is the wrong
#: answer.
VENDOR_RULES = dict(
    min_clearance_mm=0.09,
    pad_clearance_mm=0.20,
    inner_track_min_mm=0.10,
    edge_clearance_mm=0.30,
)


def pour_options():
    """Plane-pour geometry for this board, derived from :data:`ESCAPE`.

    Separate from the stackup itself because a pour is a property of the
    board's rules, not of its layer order -- but it lives in this module so
    the antipad the escape was solved with and the clearance the plane is
    poured to are one number in one place.  See
    :meth:`bdgen.layout.pour.PourOptions.from_escape` for each derivation.
    """
    from bdgen.layout.pour import PourOptions
    return PourOptions.from_escape(ESCAPE, **VENDOR_RULES)


def alpha15_stackup() -> Stackup:
    # 0.1 mm prepreg outer, 0.2 mm cores inside; 1.6 mm finished
    return Stackup(
        name="ALPHA15-PolarFire 10-layer",
        finished_thickness_mm=1.60,
        material="FR-4, Dk 4.3 / Df 0.02 at 1 GHz (Isola 370HR class)",
        layers=[
            Layer("L1_TOP",     "signal", "components, BGA escape, RF in/out",
                  dielectric_mm=0.100),
            Layer("L2_GND1",    "plane",  "reference for L1 and L3",
                  dielectric_mm=0.100, pour=("GND",)),
            Layer("L3_SIG2",    "signal", "DDR4 byte lanes, LVDS pairs",
                  dielectric_mm=0.200),
            # The low-voltage core rails share this layer. VDD_1V2_DDR and
            # VDD_1V0_PHY were poured by nothing and routed by nothing --
            # `BoardContext` drops a net from `routable_nets` on its name and
            # pad count alone and cannot know whether a layer pours it, so 216
            # pads across eight rails had no copper at all (D-052).
            Layer("L4_PWR1",    "plane",  "VDD_1V05 / VDD_1V2_DDR / "
                                          "VDD_1V0_PHY core flood",
                  dielectric_mm=0.100,
                  pour=("VDD_1V05", "VDD_1V2_DDR", "VDD_1V0_PHY")),
            Layer("L5_GND2",    "plane",  "reference for L4 and L6",
                  dielectric_mm=0.200, pour=("GND",)),
            # Was `L6_GND3`, "analog ground island under the converters" --
            # which it never was. An island is a second ground net, copper the
            # analogue section references and switching return current cannot
            # enter, and `alpha15_polarfire.py` gives the whole board one `GND`
            # with 621 connections. Splitting one net into two regions changes
            # no circuit, so this poured as a plain fourth GND plane: L2, L5,
            # L6 and L9 all solid ground, with L5 and L6 adjacent.
            #
            # It is now the second power plane, and the trade is recorded
            # because it is real and reversible. Cramming the six orphan
            # 2.5-5 V rails onto L7 beside its existing three took
            # `isolated_copper` 20 -> 55, and the damage was not confined to
            # the newcomers: VDD_1V8 went to 14 fragments and VDD_2V5 to 13.
            # Nine splits on one layer is not nine power planes -- a rail in
            # fifteen fragments is fifteen nodes with the regulator feeding
            # one. On their own layer: 55 -> 28.
            #
            # The competing claim on this layer is D-050's fifth *signal*
            # layer, worth +4.2 points of routing completion. It cannot be
            # both. Power distribution wins because 216 pads with no copper
            # outrank 4.2 points, and because the day an `AGND` net exists in
            # the capture this layer is spoken for by the analogue ground
            # island it was always meant to be.
            Layer("L6_PWR3",    "plane",  "2.5-5 V rails; was the analogue "
                                          "ground island",
                  dielectric_mm=0.100,
                  # VIN_12V joins this layer, and it is the *reason* the
                  # layer is worth crowding. It budgets 3000 mA across 25
                  # pads and the design declares it a plane net -- but no
                  # layer poured it, so `LayoutContext` excluded it from
                  # routing as a plane and `route()` picked it up as an
                  # unpoured extra and emitted it at the grid's 0.10 mm.
                  # IPC-2221 wants **0.90 mm** for 3 A at a 20 C rise in 1 oz
                  # copper; 0.10 mm carries 0.61 A. Widening the trace to
                  # 0.90 mm was tried and the net then failed to route at all
                  # (D-068) -- which is the correct answer to "carry 3 A on a
                  # trace across a 49%-congested board": don't.
                  #
                  # This layer rather than L7_PWR2 because these are the
                  # rails VIN_12V feeds -- the 5 V and 6 V regulators are
                  # physically here, so the island lands where the current is
                  # already going.
                  pour=("VDD_5V0", "VDD_5V0_ADC", "VDD_3V3_CLK",
                        "VDD_3V3_DAC", "VDD_2V5_ADC", "VDD_N3V3_EXP",
                        "VIN_12V")),
            Layer("L7_PWR2",    "plane",  "VDD_3V3 / VDD_2V5 / VDD_1V8 split",
                  dielectric_mm=0.200,
                  pour=("VDD_3V3", "VDD_2V5", "VDD_1V8")),
            Layer("L8_SIG3",    "signal", "DDR4 address-command, MSSIO",
                  dielectric_mm=0.100),
            Layer("L9_GND4",    "plane",  "reference for L8 and L10",
                  dielectric_mm=0.100, pour=("GND",)),
            Layer("L10_BOTTOM",  "signal", "decoupling, expansion, slow I/O"),
        ],
        # Through vias only -- and this was measured, not assumed.  Declaring
        # blind L1-L3 / L8-L10 vias first read +3.7 points (61.05%), then, once
        # the escape handoff was confined to the layers a blind via actually
        # reaches, 53.16% against 57.37% for through vias (D-081).  The gain
        # was ~30 phantom routes ending on L8 at vias that stop at L3.  The
        # capability stays (`Stackup.via_technology`); this board does not use
        # it, and stays on the standard multilayer tier.
        via_technology=(),
        notes=(
            "L6 is a second ground rather than a power plane so the analogue\n"
            "section has a reference that carries no switching return current.\n"
            "Split it as an island under the ADC/DAC/clock region, stitched to\n"
            "the main ground at a single point beneath the converters.\n"
            "\n"
            "L4 is a dedicated core-supply flood: 14 VDD balls at up to 3.8 A\n"
            "want a plane, not a fill. L7 carries the rest, split by region so\n"
            "each split sits over solid ground on L5 or L9."
        ),
    )


def impedance_plan(stack: Stackup) -> list:
    """Trace geometry for each net class, from the dielectric heights."""
    dk = 4.3
    rows = []

    # L1 microstrip over L2, 0.100 mm prepreg
    h_ms = 0.100
    w = solve_width(50, h_ms, dk, stripline=False)
    rows.append(dict(net_class="default / rf_analog / clock",
                     layer="L1 (microstrip)", target="50 ohm SE",
                     width_mm=w, gap_mm=None,
                     achieved=round(microstrip_z0(w, h_ms, 0.035, dk), 1)))

    # L3 stripline between L2 and L4: 0.100 + 0.200 plane-to-plane
    h_sl = 0.300
    s100 = 0.13
    w100, z100 = solve_diff(100, h_sl, s100, dk, stripline=True)
    rows.append(dict(net_class="lvds / sgmii / xcvr",
                     layer="L3 (stripline)", target="100 ohm diff",
                     width_mm=w100, gap_mm=s100, achieved=z100))

    w40 = solve_width(40, h_sl, dk, stripline=True)
    rows.append(dict(net_class="ddr4_data", layer="L3 (stripline)",
                     target="40 ohm SE", width_mm=w40, gap_mm=None,
                     achieved=round(stripline_z0(w40, h_sl, 0.035, dk), 1)))

    s80 = 0.20
    w80, z80 = solve_diff(80, h_sl, s80, dk, stripline=True)
    rows.append(dict(net_class="ddr4_clk", layer="L3 (stripline)",
                     target="80 ohm diff", width_mm=w80, gap_mm=s80,
                     achieved=z80))

    # L8 stripline between L7 and L9: 0.200 + 0.100
    h_sl8 = 0.300
    w40b = solve_width(40, h_sl8, dk, stripline=True)
    rows.append(dict(net_class="ddr4_addr", layer="L8 (stripline)",
                     target="40 ohm SE", width_mm=w40b, gap_mm=None,
                     achieved=round(stripline_z0(w40b, h_sl8, 0.035, dk), 1)))
    return rows


def report() -> str:
    stack = alpha15_stackup()
    out = [stack.text(), "", "IMPEDANCE PLAN", "=" * 78,
           "%-26s %-18s %-14s %-9s %-8s %s"
           % ("NET CLASS", "LAYER", "TARGET", "WIDTH", "GAP", "MODELLED")]
    for r in impedance_plan(stack):
        out.append("%-26s %-18s %-14s %-9s %-8s %s ohm"
                   % (r["net_class"], r["layer"], r["target"],
                      "%.3f mm" % r["width_mm"],
                      ("%.3f mm" % r["gap_mm"]) if r["gap_mm"] else "-",
                      r["achieved"]))
    out += ["", "BGA ESCAPE", "=" * 78]
    out.append("package        : %d x %d balls, %.1f mm pitch, %.0f mm body"
               % (BGA["rows"], BGA["rows"], BGA["pitch_mm"], BGA["body_mm"]))
    for k, v in ESCAPE.items():
        out.append("%-15s: %.2f mm" % (k.replace("_mm", ""), v))
    out.append("")
    out.append("At 0.8 mm pitch a 0.42 mm via pad leaves 0.38 mm between pads,")
    out.append("which fits one 0.09 mm trace with 0.09 mm clearance either")
    out.append("side. That is one escaped row per signal layer per side, so")
    out.append("the four signal layers reach eight ball rows -- enough for the")
    out.append("banks in use without via-in-pad.")
    return "\n".join(out)


if __name__ == "__main__":
    print(report())
