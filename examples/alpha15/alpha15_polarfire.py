"""ALPHA15 re-targeted from the Zynq-7020 onto a Microchip PolarFire SoC.

The analogue signal chain is carried over unchanged -- same LTC2387-18 pair,
same AD9747, same LMK04906, same AD5686, same expansion contract.  Everything
that touches the programmable device is rebuilt:

  * the Zynq PS (Cortex-A9, MIO bank 0, DDR3) becomes the PolarFire MSS
    (quad U54 RISC-V, MSSIO banks 2/4, DDR4 on bank 6, SGMII on bank 5);
  * the two PL banks become PolarFire fabric banks, at the voltages the bind
    plan chose;
  * the power tree is rebuilt for VDD/VDD18/VDD25 with the vendor's power-up
    order, replacing the Zynq VCCINT/VCCAUX/VCCP* set;
  * the SRAM FPGA's configuration flash is no longer needed for the bitstream,
    because PolarFire fabric is flash-configured -- the SPI-NOR now carries
    only the Hart Software Services boot payload.

Seven things the capture used to get wrong about the *original* board, all now
closed against the user guide and the published pinout -- see DECISIONS
D-012..D-017:

  * ``REF_4V096`` came out of an LDO.  It is now an ADR4540B precision
    reference at 2 ppm/degC, with the 2.5 V rail derived from it through a
    ratio-matched divider and a zero-drift buffer, which is what "ratiometric
    tracking between them" actually requires (D-012);
  * the debug console went to the JTAG header.  It now leaves the board on a
    micro USB receptacle through an FT230X USB-UART bridge, with J11 JTAG-only
    (D-013);
  * the micro SD sat directly on the MSS SDIO pins.  It now goes through a
    TXS02612 SDIO translator (D-014);
  * nothing was ESD protected.  Both USB ports, the SD card I/O and all 31
    digital expansion lines now are (D-015);
  * the barrel jack was a 2.1 mm / 5.5 mm part against a specified
    1.95 mm / 6 mm (D-016);
  * the expansion connector was a 2x30 against the real 2x29, with an invented
    pin order.  The real 58-position pinout is transcribed (D-017);
  * ``EXP_IOA``/``EXP_IOB`` were flat single-ended nets.  They are now 5 and 8
    differential pairs, on true P/N pin pairs, tagged so the router can
    length-match them (D-017).

Target part: **MPFS095T-1FCVG784I**.  The package is not the smallest the die is
offered in, and that is deliberate -- see ``examples/alpha15/DECISIONS.md`` D-001.  In
short: the board needs 2.5 V and 3.3 V fabric I/O simultaneously, and the
FCVG484 bonds out only one bank able to supply either.

``build()`` still accepts ``package="FCVG484"`` on purpose.  It produces a
design the rule engine rejects with ``fpga.bind_plan``, and the test suite
asserts that it does -- that is the regression guard on the decision.
"""
from __future__ import annotations

from bdgen import synth
from bdgen.library import footprints as _fp
from bdgen.builder import BoardBuilder, resolve_ownership
from bdgen.library import standard_library
from bdgen.model import IOStandard as IO
from bdgen.port import bind

from alpha15_spec import alpha15_spec


# Board rails, in power-up order.  PolarFire SoC wants VDD, then VDD18, then
# VDD25; everything else may come up in any order (UG "Power-Up and Resets").
RAILS = [
    # name,            V,     parent,        kind,   budget mA, seq
    ("VIN_12V",       12.0,   "",            "input",   3000, 0),
    ("VDD_6V0",        6.0,   "VIN_12V",     "dcdc",    1000, 0),
    ("VDD_5V0",        5.0,   "VIN_12V",     "dcdc",    2500, 0),
    # 3.3 V comes straight off the 12 V input rather than cascading through
    # the 5 V rail.  Everything digital hangs off 3.3 V, and double-converting
    # 12->5->3.3 put >4 A through the 5 V buck for no benefit.
    ("VDD_3V3",        3.3,   "VIN_12V",     "dcdc",    5000, 0),
    ("VDD_1V05",       1.05,  "VDD_3V3",     "dcdc",    6000, 1),
    ("VDD_1V8",        1.8,   "VDD_3V3",     "dcdc",    2000, 2),
    ("VDD_2V5",        2.5,   "VDD_3V3",     "dcdc",    1500, 3),
    ("VDD_1V2_DDR",    1.2,   "VDD_3V3",     "dcdc",    2000, 4),
    # Parent is VDD_3V3, not VDD_1V2_DDR. The MCP16502's two LDOs are supplied
    # from its own LVIN pin, which is on 3.3 V; the 0.6 V VTT rail is the DDR
    # termination *reference* and is derived from 1.2 V logically, but its
    # current does not come from there. `power.budget` reflects load through
    # `Rail.parent`, so the logical relationship in this field would charge the
    # 1.2 V rail for current the 3.3 V rail actually supplies. Found by
    # power.rail_parent_matches_wiring.
    ("VDD_0V6_VTT",    0.6,   "VDD_3V3",     "ldo",      500, 5),
    # low-noise analogue rails, linear-regulated off the switchers
    ("VDD_5V0_ADC",    5.0,   "VDD_6V0",     "ldo",      300, 6),
    ("VDD_2V5_ADC",    2.5,   "VDD_3V3",     "ldo",      200, 6),
    ("VDD_3V3_DAC",    3.3,   "VDD_5V0",     "ldo",      400, 6),
    ("VDD_3V3_CLK",    3.3,   "VDD_5V0",     "ldo",      600, 6),
    ("VDD_2V5_REF",    2.5,   "VDD_3V3",     "ldo",      200, 6),
    ("VDD_1V0_PHY",    1.0,   "VDD_1V8",     "ldo",      400, 6),
    # expansion connector contract, carried over from the ALPHA15
    ("VDD_3V3_EXP",    3.3,   "VDD_3V3",     "dcdc",    1000, 7),
    # 650 mA was sized for the expansion connector alone -- Koheron publishes
    # a 500 mA limit on the -3.3 V pin -- but the rail has a second customer
    # now.  The RF analogue front end needs a negative supply (the ADA4817
    # buffers on both the DAC outputs and the ADC inputs handle bipolar
    # signals, and the ADG419 range switch has to pass them), which is 88 mA
    # of quiescent current at the datasheet maximum.  At 650 mA that put the
    # rail at 90% of budget with no margin for the connector's stated draw.
    ("VDD_N3V3_EXP",  -3.3,   "VIN_12V",     "dcdc",     800, 7),
    ("VDD_5V0_EXP",    5.0,   "VDD_5V0",     "dcdc",    1300, 7),
]

#: which board rail carries each bank voltage
RAIL_FOR_VOLTAGE = {
    1.05: "VDD_1V05",
    1.2:  "VDD_1V2_DDR",
    1.8:  "VDD_1V8",
    2.5:  "VDD_2V5",
    3.3:  "VDD_3V3",
}

#: PolarFire SoC device rails -> board rails
CORE_SUPPLY_MAP = {
    "VDD":          "VDD_1V05",
    "VDD18":        "VDD_1V8",
    "VDD25":        "VDD_2V5",
    "VDDA":         "VDD_1V05",
    "VDDA25":       "VDD_2V5",
    "VDD_XCVR_CLK": "VDD_2V5",
    "XCVR_VREF":    "VDD_XCVR_VREF",
}


#: The expansion connector, position by position.
#:
#: Transcribed from ``references/P+R references/ALPHA15_expansion-connector.png``
#: -- 58 positions, 2 rows of 29, odd on the left and even on the right.  The
#: guide's own signal names map onto this design's nets as follows:
#: ``PRECISION_DACn`` -> ``EXP_DACn``, ``VREF_4V096`` -> ``REF_4V096``,
#: ``VREF_2V5`` -> ``REF_2V5``, ``VCCIO_2V5`` -> ``VDD_2V5`` (the bank-1
#: supply), ``VCCIO_3V3`` -> ``VDD_3V3_EXP``, ``-3V3`` -> ``VDD_N3V3_EXP``,
#: ``5V`` -> ``VDD_5V0_EXP``, ``12V`` -> ``VIN_12V``.
EXPANSION_PINOUT = {
    1: "GND",            2: "GND",
    3: "EXP_DAC1",       4: "EXP_DAC0",
    5: "EXP_DAC3",       6: "EXP_DAC2",
    7: "REF_4V096",      8: "REF_2V5",
    9: "GND",           10: "GND",
    11: "EXP_CLK_P",    12: "EXP_CLK_N",
    13: "GND",          14: "GND",
    15: "EXP_IOA0_P",   16: "EXP_IOA0_N",
    17: "EXP_IOA1_P",   18: "EXP_IOA1_N",
    19: "EXP_IOA2_P",   20: "EXP_IOA2_N",
    21: "GND",          22: "GND",
    23: "EXP_IOA3_P",   24: "EXP_IOA3_N",
    25: "EXP_IOA4_P",   26: "EXP_IOA4_N",
    27: "GND",          28: "VDD_2V5",
    29: "GND",          30: "GND",
    31: "EXP_IOB0_P",   32: "EXP_IOB0_N",
    33: "EXP_IOB1_P",   34: "EXP_IOB1_N",
    35: "EXP_IOB2_P",   36: "EXP_IOB2_N",
    37: "EXP_IOB3_P",   38: "EXP_IOB3_N",
    39: "GND",          40: "GND",
    41: "EXP_IOB4_P",   42: "EXP_IOB4_N",
    43: "EXP_IOB5_P",   44: "EXP_IOB5_N",
    45: "EXP_IOB6_P",   46: "EXP_IOB6_N",
    47: "EXP_IOB7_P",   48: "EXP_IOB7_N",
    49: "GND",          50: "GND",
    51: "I2C1_SDA",     52: "I2C1_SCL",
    53: "I2C1_INT_N",   54: "VDD_3V3_EXP",
    55: "GND",          56: "VDD_N3V3_EXP",
    57: "VDD_5V0_EXP",  58: "VIN_12V",
}


#: The selected part.  See examples/alpha15/DECISIONS.md D-001 before changing this.
TARGET_PACKAGE = "FCVG784"


#: The FCVG484 has one bank able to exceed 1.8 V, so it can only host this
#: board if the DAC bus leaves the 3.3 V domain and the expansion connector is
#: level-translated.  Both are applied automatically for that package.
COMPACT = dict(dac="ad9783", expansion="translated")


def build(package: str = TARGET_PACKAGE, lib=None, dac: str = "",
          expansion: str = ""):
    """Construct the ported board.  Returns (design, bind_result, spec).

    ``package`` selects the target; FCVG484 implies the COMPACT variant unless
    ``dac`` and ``expansion`` are given explicitly.
    """
    defaults = COMPACT if package == "FCVG484" else {}
    dac = dac or defaults.get("dac", "ad9747")
    expansion = expansion or defaults.get("expansion", "native")
    spec = alpha15_spec(dac=dac, expansion=expansion)
    lib = lib or standard_library()
    fpga_key = "mpfs095t_%s" % package.lower()
    fpga_part = lib.get(fpga_key)
    plan = bind(spec, fpga_part)

    b = BoardBuilder(
        "alpha15-polarfire-%s" % package.lower(), lib,
        "Koheron ALPHA15 signal chain on a Microchip PolarFire SoC "
        "MPFS095T-%s" % package)
    d = b.design
    d.metadata.update({
        "ported_from": "Koheron ALPHA15 (XC7Z020-2CLG400I)",
        "target_device": fpga_part.mpn,
        "package": package,
        "decision_record": "examples/alpha15/DECISIONS.md#d-001",
        "variant_dac": dac,
        "variant_expansion": expansion,
        "package_is_default": package == TARGET_PACKAGE,
        "bind_feasible": plan.feasible,
        "unplaced_groups": list(plan.unplaced),
        "bind_blockers": [f.to_dict() for f in plan.errors()],
        "spec_source": spec.metadata.get("source", ""),
    })

    # ------------------------------------------------------------------
    # Power tree
    # ------------------------------------------------------------------
    for name, volts, parent, kind, budget, seq in RAILS:
        b.rail(name, volts, parent=parent, kind=kind, budget_ma=budget,
               sequence_group=seq)

    # A 0.9 V transceiver reference; XCVR0 is unused on this board but the
    # supply pins still have to go somewhere sane.
    # Parent VDD_3V3 for the same reason as VDD_0V6_VTT: this is the PMIC's
    # second LDO output and LVIN is on 3.3 V.
    b.rail("VDD_XCVR_VREF", 0.9, parent="VDD_3V3", kind="ldo", budget_ma=50,
           sequence_group=6)

    # The ALPHA15 jack is specified as "1.95 mm center pin and 6 mm outer
    # diameter".  Nothing in the installed KiCad footprint libraries is a
    # 6 mm-class jack, so this is the closest real part -- CUI PJ-063AH,
    # 2.0 mm centre pin / 6.5 mm outer, 24 V 8 A, shielded.  See D-016: the
    # part it replaced was a 2.1 mm / 5.5 mm jack, a different plug family
    # altogether, which a 6 mm plug does not engage at all.
    b.place("conn_dc_jack", ref="J1", value="12 V, 2.0 mm / 6.5 mm")
    b.wire("VIN_12V", ("J1", "1"))
    # terminal 2 is the sleeve; MP is the shield/mounting tab
    b.wire("GND", ("J1", "2"), ("J1", "MP"))
    d.rails["VIN_12V"].source_ref = "J1"

    # The PMIC provides the sequenced core rails; it is what makes the
    # VDD -> VDD18 -> VDD25 order enforceable in hardware.
    b.place("mcp16502", ref="U20", value="PMIC, sequenced")
    # The PMIC runs from 3.3 V, not 5 V, and the two were inconsistent for a
    # long time in a way nothing could see. `RAILS` declares all four PMIC
    # outputs with `parent="VDD_3V3"`, and the comment there gives the reason:
    # everything digital hangs off 3.3 V, and double-converting 12->5->3.3 put
    # over 4 A through the 5 V buck for no benefit. The wiring said `VDD_5V0`
    # anyway.
    #
    # The declared tree is what `power.budget` reflects load through, so the
    # SoC's 7.00 W of output rails was charged upstream to VDD_3V3 (budget
    # 5000 mA, which absorbed it) while the rail the copper actually drew from,
    # VDD_5V0, was charged 54 mA. The rule could not catch it: it trusts
    # `Rail.parent` and never compares it against where the regulator's input
    # pins really go. So a 1650 mA error sat on the 5 V rail and `bdgen check`
    # reported zero errors.
    #
    # It surfaced only when `alpha15_carrier.py` moved the PMIC to a mezzanine
    # and had to state the input current explicitly to size the connector
    # contacts -- at which point VDD_5V0 went 3129 mA against a 2500 mA budget.
    # The over-budget was real and had always been real; the mis-parented rails
    # hid it.
    #
    # MCP16502 accepts 2.8-5.5 V, so 3.3 V is in range, and the lower
    # conversion ratio is better for buck efficiency at these outputs.
    synth.wire_named(b, "U20", {
        # separate analogue, power-stage and LDO inputs
        "SVIN": "VDD_3V3", "LVIN": "VDD_3V3",
        "PVIN1": "VDD_3V3", "PVIN2": "VDD_3V3",
        "PVIN3": "VDD_3V3", "PVIN4": "VDD_3V3",
        "SGND": "GND", "PGND1": "GND", "PGND2": "GND",
        "PGND3": "GND", "PGND4": "GND", "EP": "GND",
        # each buck switches into an inductor and senses at the load
        "SW1": "SW_1V05", "OUT1": "VDD_1V05",
        "SW2": "SW_1V8",  "OUT2": "VDD_1V8",
        "SW3": "SW_2V5",  "OUT3": "VDD_2V5",
        "SW4": "SW_1V2",  "OUT4": "VDD_1V2_DDR",
        "LOUT1": "VDD_0V6_VTT", "LOUT2": "VDD_XCVR_VREF",
        "SCL": "I2C0_SCL", "SDA": "I2C0_SDA",
        "nRSTO": "PWR_GOOD", "nINTO": "PMIC_INT_N",
        "nSTRTO": "PMIC_START_N", "nSTRT": "PMIC_START_N",
        "PWRHLD": "PWR_HOLD", "LPM": "GND", "HPM": "GND",
        "SELV2": "GND", "SELVL1": "GND",
    })
    # the switching node of each buck reaches its rail through an inductor
    for _sw, _rail, _l in (("SW_1V05", "VDD_1V05", "1uH"),
                           ("SW_1V8", "VDD_1V8", "2.2uH"),
                           ("SW_2V5", "VDD_2V5", "2.2uH"),
                           ("SW_1V2", "VDD_1V2_DDR", "1uH")):
        b.inductor(_l, _sw, _rail)
    # nSTRT/nSTRTO are logic pins of the MCP16502, whose own supply here is
    # VDD_3V3; `references/MCP16502-Data-Sheet-DS20006275.pdf` rates its
    # digital pins against that rail.
    b.capacitor("1uF", "PMIC_START_N", working_v=3.3)
    b.decouple("VDD_3V3", ["4.7uF", "1uF", "2.2uF"])
    for rail in ("VDD_1V05", "VDD_1V8", "VDD_2V5", "VDD_1V2_DDR",
                 "VDD_0V6_VTT", "VDD_XCVR_VREF"):
        d.rails[rail].source_ref = "U20"
    # `power.budget` reflects a child rail's load up through `Rail.parent`, so
    # declaring an input load here as well would double-count. It is stated in
    # the metadata instead, because it is the number a mezzanine partition needs
    # and the number that was missing when the 5 V rail looked comfortable.
    d.metadata["pmic_input"] = {
        "ref": "U20", "rail": "VDD_3V3",
        "output_w": 7.00,
        "input_ma_at_85pct": round(7.00 / (3.3 * 0.85) * 1000),
        "note": "7.00 W across six sequenced outputs; see the wiring comment",
    }

    # Switchers for the high-current and legacy rails.
    #
    # These six were `ldo_adp7118` placements -- `mpn_placeholder` symbols
    # taken for their real KiCad pin data and never replaced, despite the value
    # strings below saying "buck" and "inverting". `power.source_current_rating`
    # reports what that cost: a 200 mA linear part on a 5000 mA rail (25x, and
    # 43.5 W if it were real), and a *positive* regulator on a -3.3 V rail.
    # See D-053 and `examples/alpha15/REGULATOR_INTAKE.md`.
    #
    # Feedback dividers are computed per part and the two references differ --
    # LT8645S regulates FB to **0.97 V** and LT8610AC to **0.800 V**. Assuming
    # one family value would have put the wrong voltage on every rail.
    def _buck(ref, part, rail, vin, vfb, r_top, r_bot, ind, note):
        b.place(part, ref=ref, value=note)
        sw, bst = "SW_" + rail, "BST_" + rail
        synth.wire_named(b, ref, {
            "VIN": vin, "GND": "GND", "SW": sw, "BST": bst,
            # "Tie to VIN if the shutdown feature is not used" -- and it cannot
            # be tied to PWR_GOOD here: VDD_3V3 feeds the PMIC that generates
            # PWR_GOOD, so gating this buck on it would not start.
            "EN/UV": vin,
            # BIAS from the output: "for output voltages of 3.3V to 25V this
            # pin should be tied to VOUT", which lowers the internal
            # regulator's draw from VIN.
            "BIAS": rail,
            "FB": rail + "_FB", "RT": rail + "_RT",
            # All three bucks share one open-drain power-good node, which is
            # what open-drain outputs are for: the net is low until every one
            # of them is in regulation. Wired to its own net per buck first,
            # which left three single-pin nets and three KiCad
            # `isolated_pin_label` warnings -- an open-drain output with no
            # pull-up and no reader is not a signal.
            "PG": "SUPPLY_PG", "TR/SS": rail + "_SS",
            "SYNC/MODE": "GND", "SYNC": "GND",
        })
        # Owned by the regulator, which is a placement statement as much as a
        # bookkeeping one: `attributes["decouples"]` is what the floorplanner
        # and the association cost term read to keep a support part with the
        # device it serves (D-048). Left unowned, the 21 parts these three
        # bucks add scattered into the power block and took block cohesion
        # from 8 of 12 blocks tightening to 6.
        with b.owned_by(ref):
            b.inductor(ind, sw, rail)
            # The bootstrap capacitor sits *across* BST-SW, not to ground, so
            # its working voltage is the boost rail and not the 12 V the SW
            # node swings to. Both datasheets bound it directly: "BST Pin
            # Above SW Pin ... 4V" absolute maximum.
            b.capacitor("100nF", bst, sw, working_v=4.0)
            b.resistor(r_top, rail, rail + "_FB")
            b.resistor(r_bot, rail + "_FB", "GND")
            b.resistor("100k", rail + "_RT", "GND")
            # TR/SS is inside the 4 V group of the absolute maximum table --
            # "FB, TR/SS, RT, INTVCC ... 4V" -- and the pin is driven by an
            # internal 1.9 uA pull-up to INTVCC, so 4 V bounds it.
            b.capacitor("10nF", rail + "_SS", working_v=4.0)
        d.rails[rail].source_ref = ref

    # The shared power-good pull-up. To VDD_3V3 because that rail is up
    # whenever the board is, and because pulling a 3.3 V-referenced open-drain
    # node to 12 V would exceed the PG pin's 42 V rating on the LT8645S but not
    # the LT8610AC's -- a difference not worth relying on.
    b.resistor("100k", "SUPPLY_PG", "VDD_3V3", ref="R381")

    # 12 V -> 3.3 V at 5 A. Nine child rails hang off this one and the PMIC
    # alone draws about 2.5 A, so the 5 A is not padded. VIN abs max 65 V.
    # 0.97 x (1 + 240/100) = 3.298 V.
    _buck("U22", "buck_lt8645s", "VDD_3V3", "VIN_12V", 0.97,
          "240k 1%", "100k 1%", "2.2uH", "12 V -> 3.3 V buck, 5 A")
    # 0.800 x (1 + 523/100) = 4.984 V.
    _buck("U21", "buck_lt8610ac", "VDD_5V0", "VIN_12V", 0.800,
          "523k 1%", "100k 1%", "2.2uH", "12 V -> 5 V buck")
    # 0.800 x (1 + 649/100) = 5.992 V.
    _buck("U31", "buck_lt8610ac", "VDD_6V0", "VIN_12V", 0.800,
          "649k 1%", "100k 1%", "2.2uH", "12 V -> 6 V buck")

    # The two expansion rails are 3.3 V from 3.3 V and 5 V from 5 V. They were
    # never regulator problems -- nothing can regulate at zero dropout -- and
    # what a user-accessible connector needs is current limiting. RILM sets the
    # limit: the datasheet gives 487 ohm -> 4.17 A, 1780 -> 1.17 A,
    # 4420 -> 0.49 A, so ILIMIT ~ 2060/R, set here above each rail's budget.
    for ref, part, rail, parent, rilm, note in (
            ("U23", "efuse_tps259521", "VDD_3V3_EXP", "VDD_3V3", "1.37k 1%",
             "3.3 V expansion eFuse, ~1.5 A limit"),
            ("U25", "efuse_tps259531", "VDD_5V0_EXP", "VDD_5V0", "1.02k 1%",
             "5 V expansion eFuse, ~2.0 A limit")):
        b.place(part, ref=ref, value=note)
        synth.wire_named(b, ref, {
            "IN": parent, "OUT": rail, "GND": "GND",
            "EN/UVLO": "PWR_GOOD", "ILM": rail + "_ILM",
            "FLT": rail + "_FLT", "dVdt": rail + "_DVDT"})
        with b.owned_by(ref):
            b.resistor(rilm, rail + "_ILM", "GND")
            # TPS2595 absolute maximum table, verbatim: "VdVdt  dVdt pin
            # capacitor voltage rating  dVdt  4 V".
            b.capacitor("2.2nF", rail + "_DVDT", working_v=4.0)
            b.resistor("100k", rail + "_FLT", parent)
        d.rails[rail].source_ref = ref

    # U24: -3.3 V at 800 mA, from the 12 V jack. Was an ADP7118 placeholder --
    # a positive linear regulator, which cannot make a negative rail at any
    # current, and `power.source_current_rating` reported it as an ERROR.
    #
    # The ADP5074 named in the earlier note was abandoned twice over: its
    # datasheet could not be retrieved from any source, and its 15 V maximum
    # input is thin against a jack sitting at 13.2 V with a +10% adapter.
    #
    # This is the LT3581 in the **dual-inductor inverting** topology of its own
    # TA09a typical application (references/LT3581.pdf page 32), which is drawn
    # for -5 V and rated "0.9A (VIN = 3.3V), 1.5A (VIN = 12V), 1.6A (VIN =
    # 16V)". This rail needs 800 mA from 12 V, so it is that circuit at roughly
    # half its stated output, and only R(FB) changes. Component values are the
    # reference circuit's, each named below.
    #
    # In an inverting topology the part's GND pin sits at VOUT, so the IC sees
    # VIN + |VOUT| = 15.3 V nominal, 16.5 V at +10% -- inside the 22 V
    # operating range, which the ADP5074's 15 V would not have been.
    b.place("inverting_lt3581", ref="U24", value="-3.3 V @ 1.5 A inverting")
    NEG = "VDD_N3V3_EXP"
    synth.wire_named(b, "U24", {
        "VIN": "VIN_12V",
        # GND pin to the negative output: this is what makes the topology
        # inverting, and it is why every "to ground" component below goes to
        # the rail instead. Wiring them to board GND would be the classic
        # error and would short the output through the compensation network.
        "GND": NEG,
        "SW1": "SW_N3V3", "SW2": "SW_N3V3",
        "FB": NEG + "_FB", "VC": NEG + "_VC", "SS": NEG + "_SS",
        "RT": NEG + "_RT", "SHDN": NEG + "_SHDN",
        # SYNC is a free-running part here; the datasheet says "Do not float
        # this pin" of SHDN and RT, and SYNC is tied off for the same reason.
        "SYNC": NEG,
        # GATE drives an optional external PMOS for output disconnect, and
        # FAULT is bidirectional and needs a pull-up "to pull it above 1V in
        # the absence of a fault" (page 7). No PMOS is fitted, so GATE is left
        # unconnected deliberately and FAULT gets its 100k as the reference
        # circuit shows.
        "FAULT": NEG + "_FAULT",
        # GATE and CLKOUT are deliberately absent from this map, not mapped to
        # "": an empty net name creates a net *called* "" and puts both pins
        # on it, which is a two-pin net joining a gate driver to a clock
        # output. Omitting them leaves them unconnected, which is what
        # "no PMOS fitted, nothing to synchronise" means.
    })
    with b.owned_by("U24"):
        # L1/L2: the reference uses one coupled 3.3 uH pair (Coilcraft
        # MSD7342-332MLB). Entered as two 3.3 uH inductors because the library
        # has no coupled-inductor part; the BOM line is therefore two parts
        # where the reference buys one, which is a substitution worth seeing
        # rather than hiding.
        l1 = b.inductor("3.3uH", "SW_N3V3", "VIN_12V")
        l2 = b.inductor("3.3uH", NEG + "_MID", NEG)
        # C2, the flying capacitor between the two inductors: 1 uF 50 V X7R
        # 1206. It stands off VIN + |VOUT|, which is why the reference rates it
        # at 50 V and not at the output voltage.
        b.capacitor("1uF", "SW_N3V3", NEG + "_MID", working_v=50.0,
                    footprint="Capacitor_SMD:C_1206_3216Metric")
        # D1 from the mid node to the switch: cathode at the mid node, anode
        # at the negative output, so it conducts when SW pulls the mid node
        # below the rail.
        dio = b.place("schottky_ssb44", ref="D24", value="SSB44")
        d.connect(NEG + "_MID", ("D24", "1"))
        d.connect(NEG, ("D24", "2"))
        # `owned_by` only tags what `capacitor()`, `resistor()` and
        # `inductor()` create, so a part placed with `place()` needs the
        # association stated. It matters more here than for a decoupling cap:
        # the datasheet's layout section asks to "keep length of loop (high
        # speed switching path) governing switch, flying capacitor C1, diode
        # D1, and ground return as short as possible", and `decouples` is what
        # the floorplanner and the association cost term read (D-048). Left
        # unowned, the diode in a 700 kHz switching loop is free to land
        # anywhere on the board.
        for part in (dio, l1, l2):
            part.attributes["decouples"] = "U24"
        # C1 input, C3 output: 22 uF, the reference's 25 V and 16 V parts.
        b.capacitor("22uF", "VIN_12V", "GND", working_v=25.0,
                    footprint="Capacitor_SMD:C_1210_3225Metric")
        b.capacitor("22uF", NEG, "GND", working_v=16.0,
                    footprint="Capacitor_SMD:C_1210_3225Metric")
        # R(FB) from FB to VOUT. Page 22: R(FB) = |VOUT - VFB| / 83.3 uA with
        # VFB = 5 mV typical for inverting topologies, so -3.3 V wants
        # 39.6 kohm. The nearest E96 values are 39.2k (-3.26 V) and 40.2k
        # (-3.34 V); 40.2k is taken because a slightly more negative rail is
        # headroom for the ADA4817 buffers on it, not a shortfall.
        b.resistor("40.2k", NEG + "_FB", NEG)
        # RT 124k sets 700 kHz, the frequency the reference circuit's output
        # current figures were measured at.
        b.resistor("124k", NEG + "_RT", NEG)
        # VC compensation, and the 56pF the -5 V circuit uses (the boost and
        # SEPIC variants use 100pF).
        b.resistor("6.19k", NEG + "_VC", NEG + "_VC_C")
        b.capacitor("2.2nF", NEG + "_VC_C", NEG)
        b.capacitor("56pF", NEG + "_VC", NEG)
        # SS: 0.1 uF. SS is inside the 2.5 V absolute-maximum group
        # ("SS, FB Voltage -0.3V to 2.5V", page 2) and referenced to the
        # part's GND, which is the rail.
        b.capacitor("100nF", NEG + "_SS", NEG, working_v=2.5)
        # SHDN and FAULT pull-ups, both 100k in the reference. SHDN is
        # referenced to the part's GND and must be driven above 1.33 V to
        # start; tying it to the 12 V input through 100k gives the datasheet's
        # UVLO behaviour and satisfies "do not float this pin".
        b.resistor("100k", NEG + "_SHDN", "VIN_12V")
        b.resistor("100k", NEG + "_FAULT", "VIN_12V")
    d.rails[NEG].source_ref = "U24"

    # Low-noise LDOs for the analogue chain.  The LT3045 is what the original
    # board uses this class of part for: 0.8 uVrms, high PSRR at RF.
    for ref, rail in (("U26", "VDD_5V0_ADC"), ("U27", "VDD_2V5_ADC"),
                      ("U28", "VDD_3V3_DAC"), ("U29", "VDD_3V3_CLK"),
                      ("U30", "VDD_2V5_REF"), ("U33", "VDD_1V0_PHY")):
        b.place("ldo_lt3045", ref=ref, value="low-noise LDO")
        synth.wire_named(b, ref, {"IN": d.rails[rail].parent,
                                  "OUT": rail, "OUTS": rail, "GND": "GND",
                                  "EN/UV": "PWR_GOOD", "SET": rail + "_SET",
                                  "ILIM": rail + "_ILIM", "PG": "ANALOG_PG",
                                  "PGFB": rail})
        # LT3045 programs its output with a single resistor from SET to
        # ground, and its current limit likewise from ILIM.
        b.resistor("%.0fk" % (d.rails[rail].voltage * 10), rail + "_SET", "GND")
        b.resistor("18k", rail + "_ILIM", "GND")
        # The SET capacitor sits across the SET resistor, so it stands off the
        # SET pin voltage -- which is the rail's own output. That follows from
        # the line above without needing the datasheet: the resistor is sized
        # `V x 10k`, i.e. V / 100 uA, and the LT3045 servos OUT to match SET.
        # Taken from the rail rather than written as a literal so it stays
        # correct if a rail voltage changes.
        b.capacitor("4.7uF", rail + "_SET",
                    working_v=d.rails[rail].voltage)
        d.rails[rail].source_ref = ref

    # VDD_3V3_CLK draws 600 mA from a 500 mA part, which
    # `power.source_current_rating` reports and no other rule sees --
    # `power.budget` compares declared loads against the declared budget, never
    # the budget against what the regulator can deliver.
    #
    # Paralleled rather than replaced. An ADM7172 would fix the current in one
    # line item, but its 6 uVrms noise is 7.5x the LT3045's 0.8 -- on the clock
    # generator's supply, on a 15-bit acquisition board. The LT3045 datasheet
    # documents paralleling for exactly this: tie the SET pins together, tie
    # the IN pins together, and join the OUT pins through small PCB-trace
    # ballast resistors to share current. ADI's own DC2637A parallels four of
    # them for 2 A with 20 mOhm ballasts, "better than 20% accurate output
    # current sharing at full load". Noise falls as well, by root-N.
    #
    # 20 mOhm at 300 mA is 6 mV of drop, which is why the offset matters: the
    # LT3045's worst-case 2 mV device-to-device offset is what keeps a ballast
    # this small effective.
    _clk = "VDD_3V3_CLK"
    b.place("ldo_lt3045", ref="U80", value="low-noise LDO, parallel with U29")
    synth.wire_named(b, "U80", {
        "IN": d.rails[_clk].parent, "OUT": _clk + "_B", "OUTS": _clk,
        "GND": "GND", "EN/UV": "PWR_GOOD",
        # SET and IN tied to U29's, per the datasheet's paralleling note; the
        # shared SET node is what makes the two track.
        "SET": _clk + "_SET", "ILIM": _clk + "_ILIM",
        "PG": "ANALOG_PG", "PGFB": _clk})
    with b.owned_by("U80"):
        b.resistor("20m 1%", _clk + "_B", _clk, ref="R380")
    d.metadata.setdefault("parallel_regulators", {})[_clk] = ["U29", "U80"]

    for name, _v, _p, _k, _b, _s in RAILS:
        b.decouple(name, ["22uF", "100nF", "100nF"])
    b.decouple("VDD_XCVR_VREF", ["10uF", "100nF"])

    # ------------------------------------------------------------------
    # The programmable device
    # ------------------------------------------------------------------
    b.place(fpga_key, ref="U1", value=fpga_part.mpn)
    synth.apply_bank_plan(b, "U1", plan)

    # Banks the fabric does not use still need a legal supply.
    inst = d.instances["U1"]
    inst.bank_voltages.setdefault("2", 1.8)    # MSSIO: USB ULPI, GEM MDIO, I2C
    inst.bank_voltages.setdefault("4", 3.3)    # MSSIO: SD card, QSPI
    inst.bank_voltages.setdefault("3", 2.5)    # JTAG
    inst.bank_voltages.setdefault("5", 2.5)    # SGMII
    inst.bank_voltages.setdefault("6", 1.2)    # DDR4
    for bank_id in inst.part.attributes.get("fabric_io", {}):
        bank = inst.part.banks.get(bank_id)
        if bank is not None and bank.ties_to:
            continue                       # follows its root bank, set above
        inst.bank_voltages.setdefault(bank_id, 1.8)

    # Banks whose supply is tied in the substrate must match their root.
    for bid, bank in inst.part.banks.items():
        if bank.ties_to and bank.ties_to in inst.bank_voltages:
            inst.bank_voltages[bid] = inst.bank_voltages[bank.ties_to]

    synth.connect_core_supplies(b, "U1", CORE_SUPPLY_MAP)
    synth.connect_bank_supplies(b, "U1", RAIL_FOR_VOLTAGE)
    # Each GPIO/MSSIO bank also has an auxiliary supply that tracks it.
    synth.connect_aux_supplies(b, "U1", RAIL_FOR_VOLTAGE)
    # Banks the design does not use still need their supplies tied off.
    synth.connect_unused_bank_supplies(b, "U1", RAIL_FOR_VOLTAGE,
                                       default_v=1.8)
    synth.ground_device(b, "U1")

    # Decoupling scaled to the pin count of each supply group.
    for supply, caps in (("VDD", 24), ("VDD18", 6), ("VDD25", 4),
                         ("VDDI1", 6), ("VDDI9", 6), ("VDDI0", 4),
                         ("VDDI6", 8), ("VDDI2", 3), ("VDDI4", 3)):
        pins = inst.part.power_pins(supply)
        if not pins:
            continue
        net = d.net_of("U1", pins[0].number)
        if net is None:
            continue
        with b.owned_by("U1"):
            for _ in range(caps):
                b.capacitor("100nF", net.name)

    # JTAG and reset.  Each TAP signal is its own wire_named call, at its
    # own net_class, so that class is never also stamped onto JTAGSEL/
    # DEVRST_N's nets (VDD_2V5, DEV_RESET_N) -- both shared nets connected
    # from many other places in this file, and ``Design.net()`` sets a class
    # by ``setattr`` on whichever call passes one, last write wins. Bundling
    # a rail into a classification call meant for five programming pins
    # would have reclassified the rail from wherever else in the file
    # happened to run first.
    #
    # Four of the five signals get four *distinct* tiers rather than one
    # shared one. TCK alone (ctrl_clk) fixed TCK specifically -- it had
    # routed once, been evicted to make room for TMS under "equal
    # criticality counts as a victim", and lost the fight for the same
    # corridor on retry -- but left TMS/TDI/TDO at one shared tier, still
    # free to evict each other. An unrelated fix elsewhere on the board
    # (correcting a mislabelled net class) shifted the routing order enough
    # that TDI then failed the identical way. The corridor was proven able
    # to hold all five at once, so the fix is to stop the four contesting
    # each other, not to find yet another one to promote.
    #
    # TRST_N is the one left at the shared "ctrl" tier, deliberately: it is
    # the only TAP signal with a hardware fallback, a 10 k pull-up to
    # VDD_2V5 a few lines below that holds it inactive by default with no
    # drive from the header at all, so it is the one signal this board can
    # most defensibly lose a corridor fight it cannot always win.
    #
    # Rip-up tuning was measured, not assumed, before this ranking existed,
    # and made things worse (61.1% -> 58.0% board-wide, JTAG 4/5 -> 2/5):
    # more rounds let an eviction cascade run further rather than resolving
    # it. Ranking fixes what rip-up parameters cannot, because the failure
    # is about who gets evicted, not how many chances a net gets to fight
    # for the same slot. See D-029/D-030.
    synth.wire_named(b, "U1", {"TCK": "JTAG_TCK"}, net_class="ctrl_clk")
    synth.wire_named(b, "U1", {"TMS": "JTAG_TMS"}, net_class="ctrl_tms")
    synth.wire_named(b, "U1", {"TDI": "JTAG_TDI"}, net_class="ctrl_tdi")
    synth.wire_named(b, "U1", {"TDO": "JTAG_TDO"}, net_class="ctrl_tdo")
    synth.wire_named(b, "U1", {"TRSTB": "JTAG_TRST_N"}, net_class="ctrl")
    synth.wire_named(b, "U1", {
        "JTAGSEL": "VDD_2V5", "DEVRST_N": "DEV_RESET_N",
    })

    # A programming header, without which the JTAG inputs have no driver.
    # JTAG-only: the console leaves the board on the micro USB through a
    # USB-UART bridge, as the ALPHA15 does, so DBG_UART_TX/RX are no longer
    # duplicated onto pins 14 and 16 here.  Two headers driving one UART is a
    # contention waiting to happen, and the user guide describes exactly one
    # console path.  See D-013.
    b.place("conn_header_2x10", ref="J11", value="JTAG / programming")
    # Same split as U1's side, same reason: a routing-priority class must
    # land on only the one TAP net it names, not on every GND/VDD pin this
    # header also carries.
    synth.wire_named(b, "J11", {"P4": "JTAG_TCK"}, net_class="ctrl_clk")
    synth.wire_named(b, "J11", {"P2": "JTAG_TMS"}, net_class="ctrl_tms")
    synth.wire_named(b, "J11", {"P8": "JTAG_TDI"}, net_class="ctrl_tdi")
    synth.wire_named(b, "J11", {"P6": "JTAG_TDO"}, net_class="ctrl_tdo")
    synth.wire_named(b, "J11", {"P10": "JTAG_TRST_N"}, net_class="ctrl")
    synth.wire_named(b, "J11", {
        "P1": "VDD_2V5", "P3": "GND",
        "P5": "GND", "P7": "GND",
        "P9": "GND", "P11": "GND",
        "P12": "DEV_RESET_N", "P13": "GND", "P14": "GND",
        "P15": "GND", "P16": "GND", "P17": "GND",
        "P18": "PWR_GOOD", "P19": "GND", "P20": "VDD_3V3"})
    b.resistor("10k", "JTAG_TRST_N", "VDD_2V5")

    # ------------------------------------------------------------------
    # Fabric signal groups, on the pins the bind plan allocated
    # ------------------------------------------------------------------
    synth.realise_groups(b, "U1", spec, plan)

    # ------------------------------------------------------------------
    # Analogue signal chain -- carried over from the ALPHA15 unchanged
    # ------------------------------------------------------------------
    # J2..J7 run in physical top-to-bottom order on the left edge:
    # OUT0, OUT1, IN0, IN1, CLKI, CLKO.  Worth the renumbering -- a reference
    # designator that reads in board order is one less thing to hold in your
    # head when probing, and the SMAs are the connectors most often probed.
    for ch, uref, jref in ((0, "U2", "J4"), (1, "U3", "J5")):
        b.place("ltc2387_18", ref=uref, value="LTC2387-18")
        b.place("conn_sma", ref=jref, value="IN%d" % ch)
        # The SMA no longer lands on the converter.  What used to be here was
        # a single-ended coaxial input wired directly onto a differential SAR
        # input with IN- undriven and a 10 kOhm bias resistor holding it at
        # VCM: not an amplifier chain, just a connector bolted to a pin.  The
        # front end that belongs between them is captured below and in D-018.
        b.wire("RF_ADC%d_IN" % ch, (jref, _pn(lib, "conn_sma", "In")))
        b.wire("GND", (jref, _pn(lib, "conn_sma", "Ext")))
        # net_class="lvds" belongs on the four true 100-ohm differential
        # lanes and nowhere else in this pin map.  The one call this used to
        # be also carried GND/EPAD/REFGND and the three supply pins, and
        # ``Design.net()`` sets a class by ``setattr`` on the shared ``Net``
        # -- last call to touch it wins.  GND is connected from hundreds of
        # places across this file; whichever ADC channel's wire_named call
        # happened to run last decided its class, and it decided "lvds".
        # See D-029, which found this while verifying an unrelated fix.
        synth.wire_named(b, uref, {
            "CLK+": "RF_ADC%d_CLK_P" % ch, "CLK-": "RF_ADC%d_CLK_N" % ch,
            "DA+": "RF_ADC%d_DA_P" % ch, "DA-": "RF_ADC%d_DA_N" % ch,
            "DB+": "RF_ADC%d_DB_P" % ch, "DB-": "RF_ADC%d_DB_N" % ch,
            "DCO+": "RF_ADC%d_DCO_P" % ch, "DCO-": "RF_ADC%d_DCO_N" % ch,
        }, net_class="lvds")
        synth.wire_named(b, uref, {
            "IN+": "RF_ADC%d_AIN_P" % ch,
            "IN-": "RF_ADC%d_AIN_N" % ch,
            # three supplies: 5 V analog, 2.5 V analog, 2.5 V LVDS output
            "VDD": "VDD_5V0_ADC", "VDDL": "VDD_2V5_ADC",
            "OVDD": "VDD_2V5_ADC",
            "GND": "GND", "EPAD": "GND", "REFGND": "GND",
            "REFIN": "ADC%d_REFIN" % ch,
            "REFBUF": "ADC%d_REFBUF" % ch,
            "VCM": "ADC%d_VCM" % ch,
            # conversion clock comes from the clock generator, not the fabric
            "CNV+": "RF_ADC%d_CNV_P" % ch, "CNV-": "RF_ADC%d_CNV_N" % ch,
            "TESTPAT": "RF_ADC%d_TESTPAT" % ch,
            "TWOLANES": "RF_ADC%d_2LANES" % ch,
            "PD": "RF_ADC%d_EN" % ch,
        })
        # --------------------------------------------------------------
        # Stage 0: the 1 MOhm input, tapped for the +-1 V / +-4 V ranges
        # --------------------------------------------------------------
        # `ALPHA15_adc-afe.png` draws one resistor from each SMA to ground
        # labelled 1 MOhm, then an amplifier whose gain RF_ADCn_RANGE_SEL
        # sets, then a single-ended-in / differential-out driver with an
        # enable, then the converter.  The 1 MOhm here *is* that resistor --
        # 249k + 562k + 187k in series is 998 kOhm from the SMA pin to
        # ground, 0.2% of the drawn value -- but it is tapped twice, and the
        # range switch picks a tap rather than sitting in the amplifier's
        # feedback network.  That is a deliberate departure from the literal
        # reading of the drawing, and the reason is arithmetic rather than
        # taste:
        #
        #   the ADA4817's input common mode reaches from -VS to +VS - 2.7 V,
        #   and its total supply may not exceed 10 V.  A +-4 V input at unity
        #   gain therefore needs +VS >= 6.7 V *and* -VS <= -4 V, which is
        #   10.7 V of supply -- past the absolute maximum.  No supply pair
        #   exists on which the buffer can accept the +-4 V range directly,
        #   so the +-4 V range has to be attenuated *before* the amplifier,
        #   whatever the block diagram shows.
        #
        # Given that, the switch is better placed on the attenuator than on
        # the feedback network.  Attenuating by 4 first and making it back up
        # with gain 4 was tried on paper and rejected: it puts the divider's
        # 751 kOhm Thevenin noise (111 nV/rtHz) ahead of a 4x stage on the
        # *sensitive* range, which is 12 dB worse than tapping the divider.
        #
        # Tap ratios are 0.7505 and 0.18737, a ratio of 4.005, so the two
        # ranges land within 0.13% of the same level at the buffer -- one
        # stage-2 gain serves both.  The 0.75 rather than 1.0 on the +-1 V
        # range is not slack: with the range switch running on +5 V / -3.3 V,
        # the *unselected* tap still has to stay inside its own rails, and on
        # the +-4 V range the 1X tap sits at +-3.0 V.  A tap at 1.0 would put
        # +-4 V on an off-channel whose V- is -3.3 V, which is past the
        # ADG419's absolute maximum, not merely out of its signal range.
        b.resistor("249k 1%", "RF_ADC%d_IN" % ch,
                   "RF_ADC%d_ATTEN_1X" % ch)
        b.resistor("562k 1%", "RF_ADC%d_ATTEN_1X" % ch,
                   "RF_ADC%d_ATTEN_4X" % ch)
        b.resistor("187k 1%", "RF_ADC%d_ATTEN_4X" % ch, "GND")
        # A megohm-class divider is a low-pass filter unless every arm has the
        # same RC.  These three are 4.98, 5.11 and 5.05 ns, so the division
        # ratio holds flat to well past the 7.5 MHz Nyquist of a 15 Msps
        # converter.  Without them the 187 kOhm arm and a few pF of tap and
        # switch capacitance roll the +-4 V range off around 100 kHz, which
        # would read as a beautifully linear, entirely wrong gain.  The values
        # assume the ADA4817's 1.3 pF and the ADG419's off-capacitance are
        # part of the shunt arm; on a real board the top arm is trimmed.
        # 4 V: the largest signal any node of this attenuator carries, from
        # the design's own range taps -- S1 is the +-1 V range and S2 the
        # +-4 V range (see the ADG419 wiring below). Every one of these three
        # sits between two nodes inside that swing.
        b.capacitor("20pF", "RF_ADC%d_IN" % ch, "RF_ADC%d_ATTEN_1X" % ch,
                    working_v=4.0)
        b.capacitor("9.1pF", "RF_ADC%d_ATTEN_1X" % ch,
                    "RF_ADC%d_ATTEN_4X" % ch, working_v=4.0)
        b.capacitor("27pF", "RF_ADC%d_ATTEN_4X" % ch, "GND", working_v=4.0)

        # The +-1 V / +-4 V range select drives an analogue switch in the
        # front end; without it RANGE_SEL is a fabric output into thin air.
        #
        # Two pin errors are corrected here as well.  RANGE_SEL was on pin 1
        # and an analogue tap on pin 6, which is the wrong way round: the
        # ADG419 symbol types pin 6 INPUT because pin 6 *is* IN, the logic
        # control, and pins 1 / 2 / 8 are S1 / D / S2.  So the old capture
        # drove a switch throw with a fabric output and fed the logic input
        # with the signal.  And V- was tied to GND on a switch that has to
        # pass a bipolar input: everything below 0 V was outside the signal
        # range of the part.  V- now comes from the -3.3 V rail.
        sw = b.place("analog_switch_adg419", ref="U4%d" % ch,
                     value="range select ch%d" % ch)
        synth.wire_named(b, sw.ref, {
            "V+": "VDD_5V0_ADC", "V-": "VDD_N3V3_EXP", "GND": "GND",
            "VL": "VDD_2V5",
            "6": "RF_ADC%d_RANGE_SEL" % ch,          # logic control, IN
            "1": "RF_ADC%d_ATTEN_1X" % ch,           # S1: +-1 V range tap
            "8": "RF_ADC%d_ATTEN_4X" % ch,           # S2: +-4 V range tap
            "2": "RF_ADC%d_BUF_IN" % ch})            # D: common, to the buffer
        # Which state selects which tap follows the ADG419 truth table and is
        # a firmware fact, not a schematic one; both taps are terminated, so
        # either state is defined.
        # 10 uA max on each supply.  Declared anyway: the switch has just
        # acquired a second rail, and a rail pin with no declared load is
        # current that leaves the budget silently.
        b.load("VDD_5V0_ADC", sw.ref, 0.05, "ADG419 quiescent, 10 uA max")
        b.load("VDD_N3V3_EXP", sw.ref, 0.05, "ADG419 quiescent, 10 uA max")

        # --------------------------------------------------------------
        # Stage 1: the high-impedance buffer
        # --------------------------------------------------------------
        # A FET-input part because the node behind it is a megohm divider: a
        # bipolar-input amplifier's bias current across 187 kOhm would be an
        # offset measured in millivolts and a tempco to go with it.  The
        # ADA4817's 2 pA gives 0.4 uV.  Unity gain, and the ADA4817 is unity-
        # gain stable, so the feedback network is a wire from FB to -IN --
        # FB rather than the output pin, which is what that pin is for: it
        # keeps the summing node off the output trace.
        buf = b.place("opamp_ada4817", ref="U4%d" % (2 + ch),
                      value="IN%d input buffer" % ch)
        synth.wire_named(b, buf.ref, {
            "+": "RF_ADC%d_BUF_IN" % ch,
            "FB": "RF_ADC%d_BUF_FB" % ch,
            "-": "RF_ADC%d_BUF_FB" % ch,
            "7": "RF_ADC%d_STG1" % ch,
            # PD is an active-low disable and the datasheet says not to leave
            # it floating.  The input buffer is never powered down
            # independently -- RF_ADCn_EN takes the driver and the converter
            # down together -- so it is tied to +VS.
            "~{PD}": "VDD_5V0_ADC",
            "+V_{S}": "VDD_5V0_ADC", "-V_{S}": "VDD_N3V3_EXP",
            # the LFCSP paddle floats internally on this part, so it goes to
            # the ground plane for the thermal path rather than onto -VS
            "EP": "GND"})
        # 0.1 uF and 10 pF on each rail: the ADA4817 datasheet's own
        # recommendation, and the 10 pF is not decoration on a 1 GHz part --
        # an 0402 100 nF is inductive well below the amplifier's own
        # bandwidth, so above ~20 MHz the small cap is the only local supply
        # bypass there is.
        with b.owned_by(buf.ref):
            b.decouple("VDD_5V0_ADC", ["100nF", "10pF"])
            b.decouple("VDD_N3V3_EXP", ["100nF", "10pF"])
        # 19 mA typical, 22 mA maximum, and it flows through both rails.
        b.load("VDD_5V0_ADC", buf.ref, 22, "ADA4817 quiescent, max")
        b.load("VDD_N3V3_EXP", buf.ref, 22, "ADA4817 quiescent, max")

        # --------------------------------------------------------------
        # Stage 2: single-ended to differential, and the ADC's own enable
        # --------------------------------------------------------------
        # The LTC2387-18 wants +-4.096 V *differential* about a 2.048 V
        # common mode -- that is what its VCM pin publishes -- so something
        # has to turn one wire into two.  The ADA4940 is built for exactly
        # this job and carries the enable the drawing shows on this stage.
        #
        # Gain 4.64 (4.64k / 1.00k) takes the buffer's +-0.75 V to +-3.48 V
        # differential, which is 85% of the converter's full scale.  The
        # missing 15% is a supply limit, stated rather than fudged: the
        # ADA4940 runs on a single +5 V because its absolute maximum total
        # supply is 7 V, so +5 V / -3.3 V would destroy it; on 5 V and 0 V
        # each output can only reach 0.27 V from a rail, and with the common
        # mode pinned at 2.048 V by the converter that caps the differential
        # swing at +-3.56 V.  Reaching the last 1.5 dB needs a small negative
        # rail for the driver alone, which this board does not have.
        drv = b.place("diffamp_ada4940", ref="U4%d" % (4 + ch),
                      value="IN%d differential driver" % ch)
        b.resistor("1.00k 1%", "RF_ADC%d_STG1" % ch,
                   "RF_ADC%d_DRV_INN" % ch)
        # The unused side of a single-ended-in differential amplifier is not
        # left open: it needs the same source resistance as the driven side
        # or the two halves have different gains and the output is no longer
        # balanced.
        b.resistor("1.00k 1%", "GND", "RF_ADC%d_DRV_INP" % ch)
        rf_n = b.resistor("4.64k 1%", "RF_ADC%d_AIN_P" % ch,
                          "RF_ADC%d_DRV_FBN" % ch)
        rf_p = b.resistor("4.64k 1%", "RF_ADC%d_AIN_N" % ch,
                          "RF_ADC%d_DRV_FBP" % ch)
        for _r in (rf_n, rf_p):
            _r.attributes["decouples"] = drv.ref
            _r.attributes["owner_source"] = "stated"
        synth.wire_named(b, drv.ref, {
            # -IN/-FB is one summing node brought out on two pins so the
            # feedback resistor need not share a pad with the input resistor;
            # it drives +OUT.  +IN/+FB is the mirror, driving -OUT.
            "-IN": "RF_ADC%d_DRV_INN" % ch,
            "-FB": "RF_ADC%d_DRV_FBN" % ch,
            "+IN": "RF_ADC%d_DRV_INP" % ch,
            "+FB": "RF_ADC%d_DRV_FBP" % ch,
            "+OUT": "RF_ADC%d_AIN_P" % ch,
            "-OUT": "RF_ADC%d_AIN_N" % ch,
            # the output common mode is taken from the converter's own VCM
            # pin, not from a divider: they then track by construction
            "VOCM": "ADC%d_VCM" % ch,
            # the drawing shows RF_ADCn_EN reaching this stage's enable and
            # the converter's PD, both drawn active low, so one net serves
            # both.  bdgen's ltc2387_18 model carries no pin polarity, so
            # nothing here can check that -- see D-018.
            "~{DISABLE}": "RF_ADC%d_EN" % ch,
            "+Vs": "VDD_5V0_ADC", "-Vs": "GND", "EP": "GND"})
        # One 100 nF, which is what the ADA4940 datasheet shows: it is a
        # 1.25 mA, 260 MHz part on a single supply, not a 19 mA 1 GHz one.
        with b.owned_by(drv.ref):
            b.decouple("VDD_5V0_ADC", ["100nF"])
        b.load("VDD_5V0_ADC", drv.ref, 2, "ADA4940 quiescent, 1.6 mA max")

        # Every value, case size and working voltage below is from
        # `references/LTC2387-18.pdf` (238718fa), not chosen here.
        #
        #   REFBUF (pins 7, 8): "the output voltage of the internal 2x gain
        #     reference buffer, nominally 4.096V ... The two pins should be
        #     shorted together and bypassed to REFGND with a 10uF (X7R, 0805
        #     size) ceramic capacitor."
        #   REFIN (pin 9): "nominally 2.048V ... bypass this pin to GND using
        #     a 0.1uF or larger ceramic capacitor." Absolute maximum 2.8 V,
        #     which is the bound used: this board ties REFIN low through 0 ohm
        #     to power down the internal buffer, so the part sees ~0 V in
        #     normal operation and 2.8 V is what it must survive if that
        #     changes.
        #   VCM (pin 32): "nominally 2.048V ... Bypass to GND with a 0.1uF
        #     ceramic capacitor close to the pin."
        #
        # **The 0805 was in the datasheet and had been dropped in
        # transcription** -- the comment above this block used to cite "10 uF
        # X7R on REFBUF" and omit the case size, so `capacitor()`'s package
        # table picked 0603. That is not cosmetic: MLCC capacitance falls with
        # DC bias and falls further in a smaller case, and this capacitor is
        # what supplies the per-conversion charge to a 15 Msps 18-bit ADC's
        # reference.
        with b.owned_by(uref):
            b.capacitor("10uF", "ADC%d_REFBUF" % ch, working_v=4.096,
                        footprint="Capacitor_SMD:C_0805_2012Metric")
            b.capacitor("100nF", "ADC%d_REFBUF" % ch, working_v=4.096)
            b.capacitor("100nF", "ADC%d_REFIN" % ch, working_v=2.8)
            b.capacitor("100nF", "ADC%d_VCM" % ch, working_v=2.048)
            b.decouple("VDD_5V0_ADC", ["10uF", "100nF", "1nF"])
            b.decouple("VDD_2V5_ADC", ["10uF", "100nF"])
        b.load("VDD_5V0_ADC", uref, 42)
        # VDDL (30 mA, 2.5 V analogue) and OVDD (25 mA, 2.5 V LVDS outputs)
        # are both on VDD_2V5_ADC.  Only OVDD was budgeted, so 30 mA per ADC
        # was off the books.
        b.load("VDD_2V5_ADC", uref, 55)

    # ------------------------------------------------------------------
    # Precision voltage references -- 4.096 V and 2.5 V
    # ------------------------------------------------------------------
    # The user guide: "Two voltage references 4.096 V and 2.5 V. This
    # references have ratiometric tracking between them and with the data
    # converters references", low-drift at 3 ppm/degC.  This block used to be
    # an ADP7118 LDO, which is a regulator: its output tolerance is +-0.8% and
    # it publishes no temperature coefficient at all.  See D-012.
    #
    # 4.096 V master: ADR4540B, 2 ppm/degC max, +-0.02% initial, 10 mA out.
    # It runs off VDD_5V0_ADC, the quietest rail on the board (LT3045,
    # 0.8 uVrms) and 904 mV above its own output against a 300 mV dropout.
    b.place("vref_adr4540", ref="U32", value="4.096 V, 2 ppm/degC")
    synth.wire_named(b, "U32", {"IN": "VDD_5V0_ADC", "OUT": "REF_4V096",
                                "GND": "GND"})
    with b.owned_by("U32"):
        b.capacitor("100nF", "VDD_5V0_ADC")
        # The ADR4540's output, 4.096 V by definition of the part.
        b.capacitor("100nF", "REF_4V096", working_v=4.096)
        b.capacitor("4.7uF", "REF_4V096", working_v=4.096)
    # ADR4540 quiescent is 950 uA max; the load is 2 x LTC2387 REFBUF at
    # 0.5-1.6 mA each (datasheet 238718fa: "the external reference must be
    # able to drive the 0.5mA to 1.6mA load at the REFBUF pin"), the divider
    # below, and the expansion connector pin.  ~6 mA of 10 mA.
    b.load("VDD_5V0_ADC", "U32", 8, "ADR4540 quiescent plus reference load")

    # Tying REFIN low powers down the internal buffer, so the shared external
    # 4.096 V reference drives REFBUF directly -- the datasheet's own option.
    # The 10 uF at each REFBUF supplies the per-conversion charge; the
    # reference only has to hold the average.
    for _ch in (0, 1):
        b.resistor("0", "ADC%d_REFIN" % _ch, "GND")
        b.resistor("0", "ADC%d_REFBUF" % _ch, "REF_4V096")

    # 2.5 V: a ratio-matched divider off the same reference, buffered.  This
    # is what makes the two references *track*: the ratio is set by a resistor
    # pair, not by a second reference with its own independent drift.  Two
    # separate ADR45xx parts would each be 2 ppm/degC and would track each
    # other to about 2.8 ppm/degC RSS -- worse than either alone, and not
    # "ratiometric" in any useful sense.
    # 12.9k / (8.25k + 12.9k) x 4.096 V = 2.4983 V, 0.07% low of nominal.
    b.resistor("8.25k 0.1%", "REF_4V096", "REF_2V5_DIV")
    b.resistor("12.9k 0.1%", "REF_2V5_DIV", "GND")
    # A zero-drift buffer, because the divider cannot drive the AD5686's VREF
    # pin or an off-board load without its output impedance becoming the
    # error term.  OPA188: 0.03 uV/degC offset drift, 6 uV offset.
    b.place("opamp_opa188", ref="U34", value="2.5 V reference buffer")
    b.wire("REF_2V5_DIV", ("U34", "3"))                 # + input
    b.wire("REF_2V5_BUF", ("U34", "6"))                 # raw output
    b.wire("REF_2V5_FB", ("U34", "2"))                  # - input
    synth.wire_named(b, "U34", {"V+": "VDD_5V0_ADC", "V-": "GND"})
    # In-loop compensation, because REF_2V5 carries bulk capacitance and feeds
    # an off-board pin.  A precision amp in plain unity gain into ~1 uF rings;
    # feeding the bulk cap through 10 ohm with the feedback taken from the far
    # side puts the load pole outside the loop at high frequency (through the
    # 100 pF) while still correcting the resistor's drop at DC (through the
    # 10k, which carries only the amp's input bias current).  Without it the
    # choice is an unstable buffer or 10 mV of load regulation error on a
    # reference specified to 0.02%.
    b.resistor("10", "REF_2V5_BUF", "REF_2V5")
    b.resistor("10k", "REF_2V5", "REF_2V5_FB")
    # Working voltages from `references/OPA188.pdf` (SBOS642) and the divider
    # itself. The absolute maximum table bounds every signal pin at
    # "(V-) - 0.5" to "(V+) + 0.5"; U34 runs single-supply from VDD_5V0_ADC
    # with V- at ground, so 5.5 V bounds anything on its pins. The reference
    # nodes themselves sit at the 2.5 V the divider makes.
    b.capacitor("100pF", "REF_2V5_BUF", "REF_2V5_FB", owner="U34",
                working_v=5.5)
    with b.owned_by("U34"):
        b.capacitor("100nF", "VDD_5V0_ADC")
        b.capacitor("1uF", "REF_2V5", working_v=2.5)
        b.capacitor("100nF", "REF_2V5", working_v=2.5)
        b.capacitor("100nF", "REF_2V5_DIV", working_v=2.5)  # divider filter
    b.load("VDD_5V0_ADC", "U34", 3, "OPA188 quiescent plus reference load")

    # RF DAC
    dac_key = "ad9783" if dac == "ad9783" else "ad9747"
    b.place(dac_key, ref="U4", value=dac_key.upper())
    # ------------------------------------------------------------------
    # DAC output stage, one per channel
    # ------------------------------------------------------------------
    # `ALPHA15_rf-dac.png` draws IOUT2 into an amplifier into OUT0, and IOUT1
    # into an amplifier into OUT1.  Three separate things were wrong with the
    # capture this replaces, and only one of them looks like a wiring mistake:
    #
    #   * IOUTnP went *straight* to the SMA.  The AD9747's outputs are
    #     complementary current sinks, nominally 20 mA full scale, with an
    #     output compliance window of +-1 V.  A current source into a coaxial
    #     connector has no defined output voltage at all: the level depends on
    #     whatever the cable happens to be terminated into, and driving an
    #     unterminated cable walks the pin outside its compliance window and
    #     the DAC out of its own linearity specification.
    #   * IOUTnN was left dangling.  A current-steering DAC steers a *fixed*
    #     total current between its two legs; with one leg unloaded that
    #     current has nowhere to go, the internal switch pair no longer sees
    #     a balanced load, and the even-order distortion the differential
    #     topology exists to cancel comes straight back.  The dummy load is
    #     therefore not tidiness -- it is what makes the specified SFDR real.
    #   * the mapping was inverted: IOUT1 went to OUT0 and IOUT2 to OUT1.
    #
    # Net names stay 0-based to match the user guide's OUT0/OUT1; the DAC's
    # own pin names stay 1-based because that is what its datasheet says.
    # U40..U47 is the whole RF analogue front end in one contiguous run:
    # 40/41 the ADC range switches, 42/43 the ADC input buffers, 44/45
    # the differential drivers, 46/47 the DAC output buffers.  U50/U51
    # are the FCVG484 variant's expansion translators and are not free.
    for jref, ch, dch, aref in (("J2", 0, 2, "U46"), ("J3", 1, 1, "U47")):
        b.place("conn_sma", ref=jref, value="OUT%d" % ch)
        amp = b.place("opamp_ada4817", ref=aref,
                      value="OUT%d output buffer" % ch)
        iout = "RF_DAC_IOUT%d_P" % ch
        b.wire(iout, ("U4", _pn(lib, dac_key, "IOUT%dP" % dch)))
        b.wire("GND", (jref, _pn(lib, "conn_sma", "Ext")))
        # 49.9 ohm to ground on both legs.  20 mA full scale across 49.9 ohm
        # is 0.998 V, just inside the +-1 V compliance window, and the same
        # resistor on the complementary leg keeps the two legs' loads equal
        # over the whole code range.
        rl = b.resistor("49.9 1%", iout, "GND")
        rn = b.resistor("49.9 1%", "RF_DAC_OUT%d_N" % ch, "GND")
        # A single-ended buffer, because the drawing shows one input line into
        # each triangle.  It would be entirely possible to build a
        # differential-to-single-ended stage off IOUTnP/IOUTnN and get 6 dB
        # and the even-order cancellation for free, and that is what most
        # AD974x application circuits do -- but it is not what this board
        # does, and inventing a topology the reference does not show would
        # make the capture disagree with the thing it is a capture of.
        #
        # Gain 2 into a 49.9 ohm back-match: the amplifier swings 0..2.0 V,
        # the series resistor and a terminated 50 ohm load halve it, and the
        # SMA delivers 0..1.0 V into 50 ohm with a matched source. Without the
        # back-match a 1 GHz amplifier drives an unterminated cable and every
        # reflection comes back into its output stage.
        rf = b.resistor("499 1%", "RF_DAC_OUT%d_FB" % ch,
                        "RF_DAC_OUT%d_SUM" % ch)
        rg = b.resistor("499 1%", "RF_DAC_OUT%d_SUM" % ch, "GND")
        rs = b.resistor("49.9 1%", "RF_DAC_OUT%d_AMP" % ch,
                        "RF_DAC_OUT%d" % ch)
        b.wire("RF_DAC_OUT%d" % ch, (jref, _pn(lib, "conn_sma", "In")))
        # These five resistors are the output stage; they belong beside the
        # amplifier and inside the shield can with it, and a two-terminal part
        # carries no placement signal of its own, so say so here rather than
        # leave `bdgen.layout` to reconstruct it (DECISIONS D-009).
        for _r in (rl, rn, rf, rg, rs):
            _r.attributes["decouples"] = aref
            _r.attributes["owner_source"] = "stated"
        synth.wire_named(b, amp.ref, {
            "+": iout,
            # the feedback network hangs off FB rather than the output pin:
            # that is what the pin is for, and it keeps the summing node off
            # the trace going to the connector
            "FB": "RF_DAC_OUT%d_FB" % ch,
            "-": "RF_DAC_OUT%d_SUM" % ch,
            "7": "RF_DAC_OUT%d_AMP" % ch,
            "~{PD}": "VDD_5V0",
            # +5 V from the main rail, not from VDD_5V0_ADC.  The buffer's
            # supply current is large-signal and follows the output at up to
            # 125 MHz; putting that on the LT3045 rail that carries the ADC
            # front end and the 4.096 V reference is a DAC-to-ADC crosstalk
            # path through the regulator, on a board whose whole point is
            # 18-bit acquisition.
            "+V_{S}": "VDD_5V0", "-V_{S}": "VDD_N3V3_EXP",
            "EP": "GND"})
        # 0.1 uF and 10 pF per rail, as the ADA4817 datasheet asks for
        with b.owned_by(amp.ref):
            b.decouple("VDD_5V0", ["100nF", "10pF"])
            b.decouple("VDD_N3V3_EXP", ["100nF", "10pF"])
        b.load("VDD_5V0", amp.ref, 22, "ADA4817 quiescent, max")
        b.load("VDD_N3V3_EXP", amp.ref, 22, "ADA4817 quiescent, max")

    dac_map = {
        "AVDD33": "VDD_3V3_DAC", "DVDD33": "VDD_3V3_DAC",
        "DVDD18": "VDD_1V8", "CVDD18": "VDD_1V8",
        "CLKP": "RF_DAC_CLK_P", "CLKN": "RF_DAC_CLK_N",
        "RESET": "DEV_RESET_N",
        "SDIO": "CFG_SPI_SDI", "SCLK": "CFG_SPI_SCK",
        "SDO": "CFG_SPI_SDO", "CSB": "CFG_SPI_CS_DAC",
        "REFIO": "DAC_REFIO",
    }
    if dac_key == "ad9783":
        dac_map.update({
            "AVSS": "GND", "DVSS": "GND", "CVSS": "GND", "EPAD": "GND",
            "FSADJ": "DAC_FSADJ1",
            # IOUT2 is OUT0 and IOUT1 is OUT1 -- the drawing's
            # mapping, and the inverse of what this used to say
            "IOUT2N": "RF_DAC_OUT0_N", "IOUT1N": "RF_DAC_OUT1_N",
            "AUX1P": "DAC_AUX1P", "AUX1N": "DAC_AUX1N",
            "AUX2P": "DAC_AUX2P", "AUX2N": "DAC_AUX2N",
            # the fabric sources DCI with the data and receives DCO back
            "DCIP": "RF_DAC_DCI_P", "DCIN": "RF_DAC_DCI_N",
            "DCOP": "RF_DAC_DCO_P", "DCON": "RF_DAC_DCO_N",
        })
        for i in range(16):
            dac_map["D%dP" % i] = "RF_DAC_D%d_P" % i
            dac_map["D%dN" % i] = "RF_DAC_D%d_N" % i
        synth.wire_named(b, "U4", dac_map)
        # IOUTFS = 32 x VREFIO / RSET, and VREFIO is 1.2 V, so RSET
        # sets the full-scale current the output stage is designed
        # around.  This was 10 kOhm, which is 3.84 mA -- 0.19 V
        # across the 49.9 ohm load, a fifth of the level the buffer
        # and its 6 dB of gain assume, and 14 dB of signal-to-noise
        # thrown away at the very first stage.  1.91 kOhm gives
        # 20.1 mA, the datasheet nominal.
        b.resistor("1.91k 1%", "DAC_FSADJ1", "GND")
        for net in ("DAC_AUX1P", "DAC_AUX1N", "DAC_AUX2P", "DAC_AUX2N"):
            b.resistor("10k", net, "GND")
        b.load("VDD_3V3_DAC", "U4", 74)
        b.load("VDD_1V8", "U4", 66)
    else:
        dac_map.update({
            "AVSS": "GND", "DVSS": "GND", "CVSS": "GND", "EPAD": "GND",
            "IQSEL": "GND",
            "FSADJ": "DAC_FSADJ1",
            # IOUT2 is OUT0 and IOUT1 is OUT1 -- the drawing's
            # mapping, and the inverse of what this used to say
            "IOUT2N": "RF_DAC_OUT0_N", "IOUT1N": "RF_DAC_OUT1_N",
            "AUX1P": "DAC_AUX1P", "AUX1N": "DAC_AUX1N",
            "AUX2P": "DAC_AUX2P", "AUX2N": "DAC_AUX2N",
        })
        for i in range(16):
            dac_map["P1D%d" % i] = "RF_DAC_P1D%d" % i
            dac_map["P2D%d" % i] = "RF_DAC_P2D%d" % i
        synth.wire_named(b, "U4", dac_map)
        # IOUTFS = 32 x VREFIO / RSET, and VREFIO is 1.2 V, so RSET
        # sets the full-scale current the output stage is designed
        # around.  This was 10 kOhm, which is 3.84 mA -- 0.19 V
        # across the 49.9 ohm load, a fifth of the level the buffer
        # and its 6 dB of gain assume, and 14 dB of signal-to-noise
        # thrown away at the very first stage.  1.91 kOhm gives
        # 20.1 mA, the datasheet nominal.
        b.resistor("1.91k 1%", "DAC_FSADJ1", "GND")
        for _n in ("DAC_AUX1P", "DAC_AUX1N", "DAC_AUX2P", "DAC_AUX2N"):
            b.resistor("10k", _n, "GND")
        b.load("VDD_3V3_DAC", "U4", 103)
        b.load("VDD_1V8", "U4", 42)

    with b.owned_by("U4"):
        # `references/AD9747.pdf`, pin 55: "REFIO Reference Input/Output.
        # Connect a 0.1 uF capacitor to AVSS" -- the value this design already
        # uses. Absolute maximum on that pin is "AVSS -0.3 V to AVDD33 + 0.3 V",
        # and AVDD33 is the 3.3 V analogue supply, so 3.6 V bounds it.
        b.capacitor("100nF", "DAC_REFIO", working_v=3.6)
        b.decouple("VDD_3V3_DAC", ["22uF", "100nF", "100nF", "1nF"])
    # The complementary legs are loaded in the per-channel output stage
    # above, beside the amplifier and inside the shield can, rather than
    # as an afterthought here with no recorded owner.

    # Clock generation
    b.place("lmk04906", ref="U5", value="LMK04906")
    b.place("XTAL_VCXO", ref="Y1", value="ABLNO-V 100 MHz VCXO")
    b.place("conn_sma", ref="J6", value="CLKI")
    b.place("conn_sma", ref="J7", value="CLKO")
    synth.wire_named(b, "Y1", {"VDD": "VDD_3V3_CLK", "GND": "GND",
                               "OUT": "TCXO_100M", "VC": "TCXO_VC"})
    # Split the same way the ADC wiring above was: net_class="lvds" on only
    # the genuinely differential clock lines, never on the pins bundled in
    # the same dict for convenience. The un-split version stamped "lvds" --
    # a 100-ohm-differential, 0.181 mm trace class -- onto every one of the
    # 13 VDD_3V3_CLK power-pin connections in the same call, which is the
    # instance of D-029's GND-mislabelling bug that lives on this net rather
    # than on GND itself.
    diff_map = {
        "OSCin": "TCXO_100M", "OSCin*": "TCXO_AC_RET",
        "CLKin0": "CLKI_EXT", "CLKin0*": "CLKI_EXT_RET",
        "CLKin1": "FPGA_CLK_OUT", "CLKin1*": "FPGA_CLK_OUT_RET",
        # converter clocks are generated here, never in the fabric
        "CLKout0": "RF_ADC0_CNV_P", "CLKout0*": "RF_ADC0_CNV_N",
        "CLKout1": "RF_ADC1_CNV_P", "CLKout1*": "RF_ADC1_CNV_N",
        "CLKout2": "RF_DAC_CLK_P", "CLKout2*": "RF_DAC_CLK_N",
        "CLKout3": "FPGA_CLK_IN_P", "CLKout3*": "FPGA_CLK_IN_N",
        "CLKout4": "EXP_CLK_P", "CLKout4*": "EXP_CLK_N",
        "CLKout5": "CLKO_EXT", "CLKout5*": "CLKO_EXT_N",
    }
    synth.wire_named(b, "U5", diff_map, net_class="lvds")

    clk_map = {
        "GND": "GND", "DAP": "GND",
        "CLKuWire": "CFG_SPI_SCK", "DATAuWire": "CFG_SPI_SDI",
        "LEuWire": "CFG_SPI_CS_CLKGEN",
        "Status_LD": "CLKGEN_LD", "SYNC": "CLKGEN_SYNC",
        "Status_Holdover": "CFG_SPI_SDO",
        "CPout1": "CLK_CP1", "CPout2": "CLK_CP2",
        "LDObyp1": "CLK_LDOBYP1", "LDObyp2": "CLK_LDOBYP2",
    }
    for _v in range(1, 14):
        clk_map["Vcc%d" % _v] = "VDD_3V3_CLK"
    synth.wire_named(b, "U5", clk_map)
    # single-ended drive into a differential input: the complementary side is
    # AC-bypassed to ground rather than tied hard
    # Working voltage for every LMK04906 capacitor below is 3.6 V, from the
    # part's own absolute maximum table in `references/LMK04906.pdf`
    # (SNAS589F): "VCC Supply voltage -0.3 to 3.6 V", footnoted "Never to
    # exceed 3.6 V", and "VIN Input voltage -0.3 to (VCC + 0.3) V". Every pin
    # on the device is bounded by that, and U5 runs from VDD_3V3_CLK.
    _LMK_V = 3.6
    for _n in ("TCXO_AC_RET", "CLKI_EXT_RET", "FPGA_CLK_OUT_RET"):
        b.capacitor("100nF", _n, working_v=_LMK_V)
    with b.owned_by("U5"):
        # The datasheet states these two values as well as the voltage:
        # "LDObyp1 ... LDO Bypass, bypassed to ground with 10 uF capacitor"
        # and "LDObyp2 ... bypassed to ground with a 0.1 uF capacitor".
        b.capacitor("10uF", "CLK_LDOBYP1", working_v=_LMK_V)
        b.capacitor("100nF", "CLK_LDOBYP2", working_v=_LMK_V)
    sma_in, sma_gnd = _pn(lib, "conn_sma", "In"), _pn(lib, "conn_sma", "Ext")
    b.wire("CLKI_EXT", ("J6", sma_in))
    b.wire("GND", ("J6", sma_gnd))
    b.wire("CLKO_EXT", ("J7", sma_in))
    b.wire("GND", ("J7", sma_gnd))
    with b.owned_by("U5"):
        for net, r, c in (("CLK_CP1", "1k", "10nF"),
                          ("CLK_CP2", "220", "4.7nF")):
            b.resistor(r, net, net + "_F")
            # Loop-filter capacitors on the charge-pump outputs. CPout swings
            # within the supply, so the same VCC + 0.3 bound applies.
            b.capacitor(c, net + "_F", working_v=_LMK_V)
            b.capacitor("470pF", net, working_v=_LMK_V)
    b.resistor("10k", "TCXO_VC", "REF_2V5")
    # TCXO_VC is the VCXO's tuning input, pulled to the 2.5 V reference
    # through 10k; CLKO_EXT_N is the complementary side of an LMK output.
    b.capacitor("100nF", "TCXO_VC", working_v=2.5)
    b.capacitor("100nF", "CLKO_EXT_N", working_v=_LMK_V)
    b.decouple("VDD_3V3_CLK", ["22uF", "100nF", "100nF", "100nF", "1nF"],
               owner="U5")
    b.load("VDD_3V3_CLK", "U5", 300)
    b.load("VDD_3V3_CLK", "Y1", 35)   # datasheet max at 100 MHz

    # Precision DAC
    b.place("ad5686", ref="U6", value="AD5686R")
    synth.wire_named(b, "U6", {
        "VDD": "VDD_2V5_REF", "VLOGIC": "VDD_2V5", "GND": "GND",
        "VREF": "REF_2V5", "SYNC": "PDAC_CS", "SCLK": "PDAC_SCK",
        "SDIN": "PDAC_SDI", "SDO": "PDAC_SDO", "LDAC": "PDAC_LDAC",
        "RESET": "DEV_RESET_N",
        # GAIN low gives a 0..VREF span; RSTSEL low powers up at zero scale
        "GAIN": "GND", "RSTSEL": "GND",
        "VOUTA": "EXP_DAC0", "VOUTB": "EXP_DAC1",
        "VOUTC": "EXP_DAC2", "VOUTD": "EXP_DAC3",
    })
    b.decouple("VDD_2V5_REF", ["10uF", "100nF"], owner="U6")
    b.load("VDD_2V5_REF", "U6", 5)

    # ------------------------------------------------------------------
    # MSS peripherals -- this is what the Zynq PS used to do
    # ------------------------------------------------------------------
    # DDR4 on bank 6, replacing the Zynq PS DDR3 controller.
    b.place("ddr4_mt40a512m16", ref="U7", value="MT40A512M16 (1 GB x16)")
    _wire_ddr4(b, "U1", "U7")
    b.resistor("240 1%", "DDR_ZQ", "GND")
    b.resistor("1k 1%", "VDD_1V2_DDR", "DDR_VREF")
    b.resistor("1k 1%", "DDR_VREF", "GND")
    # DDR_VREF is the midpoint of the matched 1k/1k divider on the two lines
    # above, so it sits at VDD_1V2_DDR / 2 = 0.6 V by construction.
    b.capacitor("100nF", "DDR_VREF", owner="U7", working_v=0.6)
    b.load("VDD_1V2_DDR", "U7", 700)
    b.decouple("VDD_1V2_DDR", ["47uF", "22uF"] + ["100nF"] * 10, owner="U7")

    # Gigabit Ethernet.  On the Zynq this was PS ENET0 + RGMII; here GEM0
    # drives the bank 5 SGMII SerDes into the PHY, with MDIO over MSSIO.
    b.place("phy_dp83867", ref="U8", value="DP83867IS SGMII PHY")
    b.place("conn_rj45", ref="J8", value="RJ45 + magnetics")
    synth.wire_mss_peripheral(b, "U1", "GEM0", {
        "GEM0_MDC": "ETH_MDC", "GEM0_MDIO": "ETH_MDIO"})
    for cands, net in (
            (("MSS_SGMII_TXP0", "SGMII0_TXP"), "ETH_SGMII_TX_P"),
            (("MSS_SGMII_TXN0", "SGMII0_TXN"), "ETH_SGMII_TX_N"),
            (("MSS_SGMII_RXP0", "SGMII0_RXP"), "ETH_SGMII_RX_P"),
            (("MSS_SGMII_RXN0", "SGMII0_RXN"), "ETH_SGMII_RX_N"),
            (("MSS_REFCLK_IN_P", "SGMII_REFCLKP"), "ETH_REFCLK_P"),
            (("MSS_REFCLK_IN_N", "SGMII_REFCLKN"), "ETH_REFCLK_N")):
        pin = _find(d.instances["U1"].part, *cands)
        if pin is not None:
            b.wire(net, ("U1", pin.number), net_class="sgmii")
    # The bank 5 SerDes and the PHY share one 125 MHz reference.  The LMK is
    # already fully committed to the converter clocks, so this gets its own.
    b.place("XTAL_LVDS", ref="Y3", value="125 MHz LVDS reference")
    synth.wire_named(b, "Y3", {"OUT+": "ETH_REFCLK_P",
                               "OUT-": "ETH_REFCLK_N",
                               "VDD": "VDD_2V5", "GND": "GND",
                               # pin 2 is a no-connect; grounding it is the
                               # datasheet's own suggestion for heat spreading
                               "NC": "GND",
                               "OE": "ETH_REFCLK_OE"})
    # datasheet: 10k or less pull-up on OE when it is not externally driven
    b.resistor("10k", "ETH_REFCLK_OE", "VDD_2V5")
    # 0.1 uF required, plus 10 uF for best phase jitter
    b.capacitor("100nF", "VDD_2V5", owner="Y3")
    b.capacitor("10uF", "VDD_2V5", owner="Y3")
    b.load("VDD_2V5", "Y3", 40)
    b.design.nets["ETH_REFCLK_P"].net_class = "sgmii"
    b.design.nets["ETH_REFCLK_N"].net_class = "sgmii"
    b.design.nets["ETH_REFCLK_P"].diff_pair = "ETH_REFCLK"
    b.design.nets["ETH_REFCLK_P"].polarity = "P"
    b.design.nets["ETH_REFCLK_N"].diff_pair = "ETH_REFCLK"
    b.design.nets["ETH_REFCLK_N"].polarity = "N"
    b.resistor("100", "ETH_REFCLK_P", "ETH_REFCLK_N")
    b.decouple("VDD_2V5", ["10uF", "100nF"])
    b.resistor("100", "ETH_SGMII_TX_P", "ETH_SGMII_TX_N")
    b.resistor("100", "ETH_SGMII_RX_P", "ETH_SGMII_RX_N")

    _wire_phy(b, "U8", "J8")

    # USB 2.0 host, SD card, debug UART, and the two I2C buses.
    synth.wire_mss_peripheral(b, "U1", "USB", {
        "USB_CLK": "USB_CLK", "USB_DIR": "USB_DIR", "USB_NXT": "USB_NXT",
        "USB_STP": "USB_STP",
        **{"USB_DATA%d" % i: "USB_DATA%d" % i for i in range(8)}})
    synth.wire_mss_peripheral(b, "U1", "SDIO", {
        "SDIO_CLK": "SD_CLK", "SDIO_CMD": "SD_CMD",
        **{"SDIO_DATA%d" % i: "SD_DATA%d" % i for i in range(4)},
        })
    # Bank 4 bonds out only 14 MSSIO, and SDIO + I2C1 + QSPI want 15.  Card
    # detect is a slow mechanical contact, so it moves to a fabric pin in the
    # 3.3 V bank and reaches the MSS through the fabric.
    _fab = inst.part.attributes.get("fabric_io", {})
    _cd_bank = next((k for k, v in sorted(inst.bank_voltages.items())
                     if k in _fab and abs(v - 3.3) < 0.011),
                    next((k for k in sorted(_fab)
                          if k in inst.bank_voltages), ""))
    try:
        _cd = b.allocate("U1", _cd_bank, 1)[0] if _cd_bank else None
    except RuntimeError:
        _cd = None
    if _cd is not None:
        b.wire("SD_CD", ("U1", _cd.number))
        inst.io_standards[_cd.number] = (
            IO.LVCMOS33 if abs(inst.bank_voltages[_cd_bank] - 3.3) < 0.011
            else IO.LVCMOS25)
    else:
        d.metadata.setdefault("unplaced_signals", []).append(
            {"group": "sdio_optional", "signal": "SD_CD",
             "bank": _cd_bank or "?", "detail": "no free fabric pin"})
        plan.feasible = False
        d.metadata["bind_feasible"] = False
    synth.wire_mss_peripheral(b, "U1", "MMUART0", {
        "MMUART0_TXD": "DBG_UART_TX", "MMUART0_RXD": "DBG_UART_RX"})
    synth.wire_mss_peripheral(b, "U1", "I2C0", {
        "I2C0_SCL": "I2C0_SCL", "I2C0_SDA": "I2C0_SDA"})
    synth.wire_mss_peripheral(b, "U1", "I2C1", {
        "I2C1_SCL": "I2C1_SCL", "I2C1_SDA": "I2C1_SDA"})
    # Boot flash for the Hart Software Services payload.  Note the change of
    # role: on the Zynq this part also held the fabric bitstream.
    synth.wire_mss_peripheral(b, "U1", "QSPI", {
        "QSPI_CLK": "BOOT_SPI_CLK", "QSPI_SS": "BOOT_SPI_CS_N",
        "QSPI_DATA0": "BOOT_SPI_D0", "QSPI_DATA1": "BOOT_SPI_D1",
        "QSPI_DATA2": "BOOT_SPI_D2", "QSPI_DATA3": "BOOT_SPI_D3"})

    # The MSS USB controller speaks ULPI, so the link needs a ULPI
    # transceiver -- a UTMI+ part would not talk to it.
    #
    # USB3320C-EZK, QFN-32 at 0.5 mm pitch, replacing the STULPI01A (D-084).
    # The STULPI01A is a uTFBGA-36 at 0.5 mm pitch: its interior balls have
    # no legal escape on a through-via fabrication tier -- seven of U15's nets
    # were sealed by geometry on an *empty* board (D-083's wall
    # classification) -- and ST's datasheet was never in `references/`.  A
    # 32-lead QFN has every terminal on the perimeter.  Every fact below is
    # from references/USB3320C.pdf (DS00001792F); the pin table is
    # vendor/pinouts/usb_phy_usb3320c.csv, transcribed from its Table 2-1.
    b.place("usb_phy_usb3320c", ref="U15", value="USB3320C ULPI PHY")
    synth.wire_named(b, "U15", {
        # ULPI output-clock mode: the PHY generates the 60 MHz link clock.
        "CLKOUT": "USB_CLK", "DIR": "USB_DIR", "NXT": "USB_NXT",
        "STP": "USB_STP",
        # 5.5.2: no internal pull-down; the Link drives it, low until VDD18
        # and VDDIO are stable.  The board reset does exactly that.
        "RESETB": "DEV_RESET_N",
        # Figure 5-7, external 3.3 V supply: VBAT (the internal LDO input)
        # and VDD33 tied together.  Feeding VBAT 5 V (Figure 5-6) would make
        # VDD33 an LDO *output* that cannot also be VDD_3V3.
        "VBAT": "VDD_3V3", "VDD33": "VDD_3V3",
        # 1.8 V core (two pins) and 1.8 V ULPI I/O from one rail; 5.5.3 asks
        # for VDD18 before VDDIO unless they are tied, which they are.  The
        # STULPI01A's own 1.2 V regulator output (USB_1V2) has no counterpart.
        "VDD18": "VDD_1V8", "VDDIO": "VDD_1V8", "GND": "GND",
        "DP": "USB_DP", "DM": "USB_DM",
        # A dedicated Type-A host port is the A-device: ID grounded.
        "ID": "GND",
        # VBUS is sensed through a series RVBUS (Table 5-7), not wired to the
        # connector directly.
        "VBUS": "USB_VBUS_SENSE",
        "RBIAS": "USB_RREF",
        # 24 MHz single-ended reference on REFCLK, REFSEL[2:0] = 111 (Table
        # 5-10).  Table 4-4 allows REFCLK VIH up to VDD33, so the 3.3 V
        # oscillator drives the 1.8 V-I/O part directly.  XO floats with an
        # external clock (5.4).  XI is gone: the pin is REFCLK.
        "REFCLK": "USB_XTAL_IN",
        "REFSEL0": "VDD_1V8", "REFSEL1": "VDD_1V8", "REFSEL2": "VDD_1V8",
        # Active-high VBUS power enable, asserted by the ULPI DrvVbus bits
        # (5.6.2).  Opposite polarity to the STULPI01A's ~{PSW}, which drove
        # a P-FET gate directly; this drives an eFuse's enable instead.
        "CPEN": "USB_VBUS_EN",
        # SPK_L / SPK_R "should not be connected" when the audio switches are
        # unused (5.6.3); NC is open.  Neither is in this map.
        **{"DATA%d" % i: "USB_DATA%d" % i for i in range(8)}})
    with b.owned_by("U15"):
        # RBIAS: 8.06 k 1% to ground, close to the part (Table 4-9).
        b.resistor("8.06k 1%", "USB_RREF", "GND")
        # RVBUS, host port (Table 5-7); CVBUS sits on the connector side.
        b.resistor("10k", "USB_VBUS_SENSE", "USB_VBUS")
        # VDD33 bypass: 2.2 uF, < 1 ohm ESR (Table 4-9); 0.1 uF at each of
        # the two VDD18 pins and at VDDIO.
        b.decouple("VDD_3V3", ["2.2uF", "100nF"], owner="U15")
        b.decouple("VDD_1V8", ["100nF", "100nF", "100nF"], owner="U15")
    # Table 4-1, Hi-Speed: I33 11.1 mA; I18 29.4 mA + IIO 5.9 mA.
    b.load("VDD_3V3", "U15", 12)
    b.load("VDD_1V8", "U15", 36)
    b.place("XTAL", ref="Y4", value="24 MHz")
    synth.wire_named(b, "Y4", {"OUT": "USB_XTAL_IN", "GND": "GND",
                               "VDD": "VDD_3V3", "VC": "GND"})

    # Host port: a P-FET load switch gates 5 V onto VBUS, as the ALPHA15 does.
    # VBUS is a switched rail in its own right, so declare it as one; the
    # power tree and the ERC both need to know where it comes from.
    b.rail("USB_VBUS", 5.0, parent="VDD_5V0_EXP", kind="switch",
           source_ref="U16", budget_ma=500, sequence_group=7)
    # Was a DMG2301L P-FET with its gate on the STULPI01A's active-low ~{PSW}.
    # The USB3320C's CPEN is active-high (low on power-on reset), so the same
    # eFuse the expansion rails use switches VBUS: active-high enable, and a
    # current limit a user-accessible port should have had anyway.  RILM per
    # the datasheet figures above (ILIMIT ~ 2060/R): 3.32 k -> ~0.62 A,
    # above the 500 mA budget.  The 5.7 V-clamp variant, for a 5 V rail.
    b.place("efuse_tps259531", ref="U16", value="VBUS eFuse, ~0.6 A limit")
    synth.wire_named(b, "U16", {
        "IN": "VDD_5V0_EXP", "OUT": "USB_VBUS", "GND": "GND",
        "EN/UVLO": "USB_VBUS_EN", "ILM": "USB_VBUS_ILM",
        "FLT": "USB_VBUS_FLT", "dVdt": "USB_VBUS_DVDT"})
    with b.owned_by("U16"):
        b.resistor("3.32k 1%", "USB_VBUS_ILM", "GND")
        b.capacitor("2.2nF", "USB_VBUS_DVDT", working_v=4.0)
        b.resistor("100k", "USB_VBUS_FLT", "VDD_5V0_EXP")
    b.capacitor("10uF", "USB_VBUS")
    b.place("conn_usb_a", ref="J12", value="USB 2.0 host, type A")
    synth.wire_named(b, "J12", {"VBUS": "USB_VBUS", "D+": "USB_DP",
                                "D-": "USB_DM", "GND": "GND",
                                "Shield": "GND"})
    for net in ("USB_DP", "USB_DM"):
        b.resistor("15k", net, "GND")
    # "The power and data pins are ESD protected" -- user guide, USB 2.0.
    # One part covers VBUS and both data lines, which is what a real board
    # fits here; a discrete diode per line costs three parts and more
    # capacitance on a 480 Mbps pair.  See D-015.
    b.place("esd_usb_usblc6", ref="U18", value="USB host ESD")
    synth.wire_named(b, "U18", {"VBUS": "USB_VBUS", "GND": "GND",
                                "I/O1": "USB_DP", "I/O2": "USB_DM"})

    # ------------------------------------------------------------------
    # Debug console: micro USB 2.0 -> USB-UART bridge -> MSS MMUART0
    # ------------------------------------------------------------------
    # "Micro USB 2.0 -- Connects to the UART0 PS core via a FTDI device. It is
    # used as a debugging serial interface. The power and data pins are ESD
    # protected."  There is no PS and no UART0 on a PolarFire SoC: the
    # equivalent is MMUART0 in the MSS, which lands on MSSIO bank 2 at 1.8 V,
    # and that is what sets the bridge's VCCIO.  See D-013.
    b.place("conn_usb_micro_b", ref="J13", value="micro USB, console")
    synth.wire_named(b, "J13", {"VBUS": "MUSB_VBUS", "D+": "MUSB_DP",
                                "D-": "MUSB_DM", "GND": "GND",
                                "Shield": "GND"})
    b.place("esd_usb_usblc6", ref="U19", value="micro USB ESD")
    synth.wire_named(b, "U19", {"VBUS": "MUSB_VBUS", "GND": "GND",
                                "I/O1": "MUSB_DP", "I/O2": "MUSB_DM"})

    b.place("usb_uart_ft230x", ref="U17", value="FT230X USB-UART bridge")
    synth.wire_named(b, "U17", {
        # Self-powered from the board, not bus-powered.  A bus-powered bridge
        # is live whenever a host is plugged in, and would drive TXD into an
        # unpowered MSSIO bank; VBUS is sensed instead, which is FTDI's own
        # arrangement for a self-powered FT-X design.
        "VCC": "VDD_5V0",
        # VCCIO is 1.62-3.63 V on this part (datasheet FT_000566 table 5.3),
        # so it can sit at 1.8 V and talk to MSSIO bank 2 directly.  No level
        # translator, and no 3.3 V console pins on a 1.8 V bank.
        "VCCIO": "VDD_1V8",
        "GND": "GND",
        "3V3OUT": "FTDI_3V3OUT",
        "USBDP": "MUSB_DP", "USBDM": "MUSB_DM",
        # crossed, as a UART must be: the bridge's TXD is the SoC's RXD
        "TXD": "DBG_UART_RX", "RXD": "DBG_UART_TX",
        # no hardware flow control on the MSS side, so CTS is held asserted
        "~{CTS}": "GND",
        "~{RESET}": "FTDI_RESET_N",
        "CBUS3": "FTDI_VBUS_SENSE",
    })
    with b.owned_by("U17"):
        # 3V3OUT is the internal regulator; it needs its own 100 nF even when
        # nothing else uses it, or the bridge's analogue section is unbypassed
        # 3V3OUT is the FT230X's own internal regulator output; MUSB_VBUS is
        # USB bus power, which USB 2.0 bounds at 5.25 V.
        b.capacitor("100nF", "FTDI_3V3OUT", working_v=3.3)
        b.capacitor("4.7uF", "MUSB_VBUS", working_v=5.25)
        b.decouple("VDD_5V0", ["10uF", "100nF"])
        b.decouple("VDD_1V8", ["100nF"])
    b.resistor("10k", "FTDI_RESET_N", "FTDI_3V3OUT")
    # VBUS detect: CBUS3 configured as VBUS_Sense, divided down so a 5 V bus
    # presents a legal level to a 1.8 V I/O cell.
    b.resistor("47k", "MUSB_VBUS", "FTDI_VBUS_SENSE")
    b.resistor("27k", "FTDI_VBUS_SENSE", "GND")
    b.load("VDD_5V0", "U17", 10, "FT230X VCC, 8.3 mA max")
    b.load("VDD_1V8", "U17", 2, "FT230X VCCIO")

    # ------------------------------------------------------------------
    # micro SD, through a level translator
    # ------------------------------------------------------------------
    # "The micro SD card is connected to the SD0 PS core via a level-shifter."
    # The library's SN74AVC8T245 cannot do this job: it has one DIR pin for
    # all eight bits, while SD CLK is unidirectional and CMD/DAT0-3 reverse
    # direction inside every transaction, and the MSS SDIO controller exposes
    # no direction signal to drive it with.  The TXS02612 is the SDIO-specific
    # part -- auto-direction on CMD/DAT, buffered unidirectional CLK.  D-014.
    b.place("xlat_sdio", ref="U35", value="TXS02612 SDIO translator")
    synth.wire_named(b, "U35", {
        "V_{CCA}": "VDD_3V3", "VCC_{B0}": "VDD_3V3", "VCC_{B1}": "VDD_3V3",
        "GND": "GND", "EPAD": "GND",
        # SEL low selects card port 0; port 1 is not fitted
        "SEL": "GND",
        "CLKA": "SD_CLK", "CMDA": "SD_CMD",
        **{"DAT%dA" % i: "SD_DATA%d" % i for i in range(4)},
        "CLK_{B0}": "SDC_CLK", "CMD_{B0}": "SDC_CMD",
        **{"DAT%d_{B0}" % i: "SDC_DATA%d" % i for i in range(4)},
    })
    with b.owned_by("U35"):
        b.decouple("VDD_3V3", ["1uF", "100nF", "100nF"])
    b.load("VDD_3V3", "U35", 5, "TXS02612 translator")

    b.place("conn_microsd", ref="J9", value="micro SD")
    synth.wire_named(b, "J9", {
        "CLK": "SDC_CLK", "CMD": "SDC_CMD", "DAT0": "SDC_DATA0",
        "DAT1": "SDC_DATA1", "DAT2": "SDC_DATA2", "DAT3/CD": "SDC_DATA3",
        "VDD": "VDD_3V3", "VSS": "GND", "DET": "SD_CD", "SHIELD": "GND"})
    # "The SD card I/Os are ESD protected."  Seven card-side lines plus card
    # detect, on one 8-channel array.
    b.place("esd_array_8ch", ref="U36", value="micro SD ESD")
    synth.wire_named(b, "U36", {
        "A": "GND", "K1": "SDC_CLK", "K2": "SDC_CMD",
        "K3": "SDC_DATA0", "K4": "SDC_DATA1", "K5": "SDC_DATA2",
        "K6": "SDC_DATA3", "K7": "SD_CD", "K8": "GND"})

    b.place("spi_flash_w25q128", ref="U9", value="W25Q128 (HSS payload)")
    synth.wire_named(b, "U9", {
        "CLK": "BOOT_SPI_CLK", "~{CS}": "BOOT_SPI_CS_N",
        "DI/IO_{0}": "BOOT_SPI_D0", "DO/IO_{1}": "BOOT_SPI_D1",
        "~{WP}/IO_{2}": "BOOT_SPI_D2",
        "~{HOLD}/~{RESET}/IO_{3}": "BOOT_SPI_D3",
        "VCC": "VDD_3V3", "GND": "GND"})
    b.decouple("VDD_3V3", ["100nF"])

    # ------------------------------------------------------------------
    # Housekeeping -- unchanged from the ALPHA15
    # ------------------------------------------------------------------
    b.place("eeprom_24lc64", ref="U10", value="24AA64 (calibration)")
    synth.wire_named(b, "U10", {
        "SCL": "I2C0_SCL", "SDA": "I2C0_SDA", "VCC": "VDD_3V3",
        "GND": "GND", "A0": "GND", "A1": "GND", "A2": "VDD_3V3",
        "WP": "GND"})
    for ref, value in (("U11", "T0 near reference"),
                       ("U12", "T1 near clock generator")):
        b.place("tmp116", ref=ref, value=value)
        synth.wire_named(b, ref, {
            "V+": "VDD_3V3", "GND": "GND", "SCL": "I2C0_SCL",
            "SDA": "I2C0_SDA", "ALERT": "TEMP_ALERT_N",
            "ADD0": "GND" if ref == "U11" else "VDD_3V3"})
        b.decouple("VDD_3V3", ["100nF"])
    for ref, rail, value in (("U13", "VIN_12V", "12 V rail monitor"),
                             ("U14", "VDD_3V3_CLK", "clock rail monitor")):
        b.place("ina219", ref=ref, value=value)
        # IN+ sits on the rail itself, not on a separate `_SENSE_P` net.
        #
        # It used to be wired to `<rail>_SENSE_P` here and then to `<rail>`
        # again two lines later, which put **one pin on two nets**. That is
        # one node with two names: bdgen's netlist listed the pin under both,
        # the schematic could only carry one label so the other net silently
        # lost the connection, and the router saw two nets where the board has
        # one node. `erc.pin_one_net` now catches the shape -- it is the same
        # one D-012 found on `U32`'s VOUT and fixed without adding a guard.
        synth.wire_named(b, ref, {
            "VS": "VDD_3V3", "GND": "GND", "SCL": "I2C0_SCL",
            "SDA": "I2C0_SDA", "IN+": rail,
            "IN-": rail + "_SENSE_N", "A0": "GND", "A1": "GND"})
        b.resistor("10m 1%", rail, rail + "_SENSE_N")

    # Reset tree: the PMIC power-good gates the SoC reset, which in turn
    # releases the PHY and the precision DAC.
    b.resistor("10k", "DEV_RESET_N", "VDD_2V5")
    # DEV_RESET_N is pulled up to VDD_2V5 through R93 ten lines below, so
    # 2.5 V is the highest it reaches.
    b.capacitor("100nF", "DEV_RESET_N", working_v=2.5)
    b.resistor("10k", "PWR_HOLD", "VDD_3V3")
    b.resistor("0", "PWR_GOOD", "DEV_RESET_N")

    # I2C pull-ups
    for net in ("I2C0_SCL", "I2C0_SDA", "I2C1_SCL", "I2C1_SDA",
                "ETH_MDIO", "TEMP_ALERT_N", "PWR_GOOD", "PMIC_INT_N",
                "ETH_INT_N", "I2C1_INT_N", "SD_CD", "RF_DAC_IRQ",
                "BOOT_SPI_CS_N", "CFG_SPI_SDO", "PDAC_SDO", "ANALOG_PG",
                "DDR_ALERT_N") + (
                    ("RF_DAC_IRQ",) if dac_key == "ad9747" else ()):
        r = b.place("R", value="4k7")
        b.wire(net, (r.ref, "1"))
        b.wire("VDD_3V3", (r.ref, "2"))

    # ------------------------------------------------------------------
    # Expansion connector -- the real 58-pin pinout
    # ------------------------------------------------------------------
    # 2 rows of 29, position by position from
    # `references/P+R references/ALPHA15_expansion-connector.png`.  Sixteen of
    # the 58 positions are ground, interleaved between the differential groups,
    # which is what makes the connector usable for paired I/O at all -- and is
    # exactly the information a "same contract, different pin order"
    # approximation throws away.  See D-017.
    #
    # The two "rows" are the two *faces* of a card edge: odd pins are the
    # component-face fingers, even pins the solder-face ones, and pins 2k-1 and
    # 2k share position k. That is why the pinout drawing pairs them left and
    # right down the page.
    b.place("conn_expansion_cardedge_2x29", ref="J10",
            value="expansion card edge, 2x29")
    contract = dict(EXPANSION_PINOUT)
    if expansion == "translated":
        # The FPGA side of EXP_IOB sits at 2.5 V; two direction-controlled
        # translators restore the connector's published 3.3 V levels.  A
        # 3.3 V daughterboard driving a 2.5 V PolarFire input would exceed
        # its 2.625 V limit, so this is mandatory inbound, not cosmetic.
        contract = {pin: (("EXP_IOB_C%s" % n[len("EXP_IOB"):])
                          if n.startswith("EXP_IOB") else n)
                    for pin, n in contract.items()}
        for k in (0, 1):
            ref = "U5%d" % k
            b.place("xlat_8bit", ref=ref,
                    value="2.5 V <-> 3.3 V, bank %d" % k)
            synth.wire_named(b, ref, {
                "VCCA": "VDD_2V5", "VCCB": "VDD_3V3_EXP", "GND": "GND",
                "DIR": "EXP_IOB_DIR%d" % k, "~{OE}": "EXP_IOB_OE_N"})
            for bit in range(8):
                # eight consecutive connector lines per translator; the lines
                # are P/N halves of four pairs, so bit 0..7 of group k covers
                # pairs 4k..4k+3
                idx = k * 8 + bit
                suffix = "%d_%s" % (idx // 2, "P" if idx % 2 == 0 else "N")
                b.wire("EXP_IOB" + suffix, (ref, "A%d" % (bit + 1)))
                b.wire("EXP_IOB_C" + suffix, (ref, "B%d" % (bit + 1)))
            b.decouple("VDD_2V5", ["100nF"])
            b.decouple("VDD_3V3_EXP", ["100nF"])
        # direction and output-enable are fabric-controlled
        for net in ("EXP_IOB_DIR0", "EXP_IOB_DIR1", "EXP_IOB_OE_N"):
            try:
                pin = b.allocate("U1", "1", 1)[0]
            except RuntimeError as exc:
                d.metadata.setdefault("unplaced_signals", []).append(
                    {"group": "exp_iob_ctrl", "signal": net,
                     "bank": "1", "detail": str(exc)})
                plan.feasible = False
                d.metadata["bind_feasible"] = False
                continue
            b.wire(net, ("U1", pin.number))
            d.instances["U1"].io_standards[pin.number] = IO.LVCMOS25
        b.resistor("10k", "EXP_IOB_OE_N", "VDD_2V5")

    synth.wire_named(b, "J10",
                     {str(pin): net for pin, net in sorted(contract.items())})

    # "All the expansion connector I/Os are ESD protected."  Four 8-channel
    # arrays over the 31 digital lines, grouped so one array serves one
    # logical group rather than being scattered a diode at a time.
    #
    # The precision-DAC outputs and the two reference pins are deliberately
    # *not* protected: a TVS on a 4.096 V / 2 ppm-per-degC reference adds
    # leakage and capacitance directly in the path of the accuracy the
    # reference exists to provide, and those pins are outputs of precision
    # analogue parts rather than bidirectional logic.  See D-015.
    esd_groups = [
        ("U60", "EXP_IOA pairs 0-3",
         [contract[p] for p in (15, 16, 17, 18, 19, 20, 23, 24)]),
        ("U61", "EXP_IOA pair 4, clock, I2C1",
         [contract[p] for p in (25, 26, 11, 12, 51, 52, 53)]),
        ("U62", "EXP_IOB pairs 0-3",
         [contract[p] for p in (31, 32, 33, 34, 35, 36, 37, 38)]),
        ("U63", "EXP_IOB pairs 4-7",
         [contract[p] for p in (41, 42, 43, 44, 45, 46, 47, 48)]),
    ]
    for ref, what, lines in esd_groups:
        b.place("esd_array_8ch", ref=ref, value="expansion ESD: " + what)
        mapping = {"A": "GND"}
        for ch in range(8):
            # a spare channel is tied to ground rather than left floating
            mapping["K%d" % (ch + 1)] = (lines[ch] if ch < len(lines)
                                         else "GND")
        synth.wire_named(b, ref, mapping)

    b.load("VDD_3V3_EXP", "J10", 800)
    b.load("VDD_N3V3_EXP", "J10", 500)
    b.load("VDD_5V0_EXP", "J10", 1000)
    # VCCIO_2V5 (pin 28) and 12 V (pin 58) are brought out to the connector.
    # Koheron publishes a current limit for the 3.3 V, -3.3 V and 5 V pins and
    # not for these two, so these are stated estimates rather than quoted
    # figures -- but a rail pin with no declared load is current that vanishes
    # from the budget entirely, which is worse than an estimate.
    b.load("VDD_2V5", "J10", 150, "expansion VCCIO_2V5 pin (estimate)")
    b.load("VIN_12V", "J10", 100, "expansion 12 V pin (estimate)")

    # Device-level load estimates for the budget check.
    #
    # Bank I/O current is a real load on the bank rail and is easy to forget:
    # driving a bus costs the *driver's* supply, not the receiver's.  For a
    # CMOS output the dynamic draw is C x V x f per line.  Bank 9 drives the
    # DAC's 32-bit bus at up to 125 MHz toggle into roughly 10 pF of trace and
    # input capacitance:  32 x 10 pF x 3.3 V x 125 MHz ~= 130 mA, plus the 16
    # slow expansion lines.
    b.load("VDD_3V3", "U1", 140, "bank 9 output switching current")
    # Bank 1 is mostly LVDS: two ADC clock pairs at ~3.5 mA each plus the
    # low-rate LVCMOS25 control and SPI lines.
    b.load("VDD_2V5", "U1", 25, "bank 1 output switching current")

    b.load("VDD_1V05", "U1", 3200)
    b.load("VDD_1V8", "U1", 300)
    b.load("VDD_2V5", "U1", 200)
    b.load("VDD_1V2_DDR", "U1", 600)

    # Board artwork: fiducials and rail probe points.
    #
    # Neither is a component, and neither existed until the first real
    # manufacturing package was assembled and the assembler's side of the
    # question got asked (DECISIONS D-035).
    #
    # Three fiducials, not two: a pick-and-place camera solves for board
    # rotation as well as offset, and two points only fix translation. They
    # carry no net -- the footprint's pad is unnamed and must stay
    # unconnected, or a plane pour reaches it and destroys the optical
    # contrast the camera is looking for.
    for ref in ("FID1", "FID2", "FID3"):
        b.place("fiducial_1mm", ref=ref, value="fiducial")

    # `power.test_points` reports any regulated rail with no probe-accessible
    # point that is not already fanned out to six or more places. These two
    # are the ones it names: the DDR4 VTT termination reference and the
    # transceiver reference, both low-current rails whose whole purpose is to
    # sit at a precise voltage, which is exactly what you want to be able to
    # measure.
    for ref, rail in (("TP1", "VDD_0V6_VTT"), ("TP2", "VDD_XCVR_VREF")):
        b.place("test_point_pad", ref=ref, value=rail)
        b.wire(rail, (ref, "1"))

    # Order-line requirements that no Gerber can express, and that therefore
    # never happen unless the order asks for them. `fab.card_edge_finish`
    # checks the first two are present whenever a card-edge part is placed.
    d.metadata["fab_notes"] = [
        "J10 gold fingers: hard electroplated gold, 30 microinch minimum over "
        "100-150 microinch nickel, selective to the finger area. ENIG is the "
        "board default and is wrong here -- it is soft and wears through in "
        "tens of insertions on a sliding contact.",
        "J10 insertion edge: 30 degree bevel (chamfer) on both faces, to the "
        "depth of the finger contact area.",
        "Board surface finish elsewhere: ENIG, for the 0.8 mm-pitch BGA.",
        "Via-in-pad under U1: filled and capped. See DECISIONS D-024 -- this "
        "is what keeps the board at ten layers and the escape via at 8:1 "
        "rather than 11.7:1.",
        "Impedance control to the four targets in the stackup: 50 ohm single "
        "ended, 100 ohm differential, 40 ohm DDR4 single ended, 80 ohm DDR4 "
        "differential.",
    ]

    # Only ever ship a footprint that actually exists in the libraries.
    d.metadata["footprint_substitutions"] = _fp.apply_to_design(d)

    # Support parts carry no placement signal in the netlist -- a decap's only
    # nets are a rail and a plane.  Anything not stated at the call site is
    # resolved here, so the layout stage gets associations rather than 179
    # isolated nodes.
    resolve_ownership(d)

    # Must come *after* `resolve_ownership`: the schematic pages are built by
    # following `attributes["decouples"]`, and before that call most of it has
    # not been recorded yet.
    d.metadata["schematic_blocks"] = dict(SCHEMATIC_BLOCKS)

    return d, plan, spec


#: The functional blocks of the schematic, in page order.  Consumed by
#: ``kicad.build_hierarchical_schematic``; see DECISIONS D-041 and D-042.
#:
#: **Anchors only.**  329 of this board's 436 instances are decoupling that
#: already records the part it serves (D-009), and the emitter follows that
#: record to put a cap on its IC's page.  Listing them here would be 329 lines
#: of duplicated fact that would rot the first time a decap was added.
#:
#: Anything left over -- the handful of pull-ups and bulk caps that belong to
#: no single device -- lands on a final ``unassigned`` page, and the emitter
#: asserts that the pages together hold every instance exactly once.
#:
#: **A block is not a page.**  A block is what a reviewer reads as a unit; the
#: page is however much of it fits on paper small enough to read.  The emitter
#: caps every sheet at ``kicad.PAGE_CAP_MM`` and spills a block that needs more
#: room onto ``power (1 of 9)`` ... ``power (9 of 9)``, adjacent in page order,
#: so nothing here has to know or care how large a block has grown.  Page 1 is
#: a contents sheet listing all of them (D-042).
#:
#: The grouping is the parts' own descriptions, read back: each entry is a
#: circuit somebody would review as a unit.
SCHEMATIC_BLOCKS = {
    # the FPGA and its DDR4
    "soc": ["U1", "U7"],
    # ADC channel 0: LTC2387-18, its driver, reference buffer, and SMA in
    "adc_ch0": ["U2", "U40", "U42", "U44", "J4"],
    "adc_ch1": ["U3", "U41", "U43", "U45", "J5"],
    # the DAC and its two output SMAs
    "rf_dac": ["U4", "U46", "U47", "J2", "J3"],
    # clock generator, crystals, fanout, and the external clock SMAs
    "clocking": ["U5", "Y1", "Y3", "U12", "U14", "J6", "J7"],
    # voltage references and the trim DAC that sets them
    "reference": ["U32", "U34", "U6", "U11"],
    # everything between the barrel jack and the rails
    "power": ["U20", "U21", "U22", "U23", "U24", "U25", "U26", "U27", "U28",
              "U29", "U30", "U31", "U33", "U13", "L1", "L2", "L3", "L4", "J1"],
    "ethernet": ["U8", "Y2", "J8"],
    "usb_console": ["U15", "U16", "U17", "U18", "U19", "J12", "J13", "Y4"],
    "storage_config": ["U9", "U10", "U35", "U36", "J9"],
    "expansion_debug": ["J10", "J11", "U60", "U61", "U62", "U63"],
    # fiducials and test pads: artwork and probe points, not a circuit
    "board_features": ["FID1", "FID2", "FID3", "TP1", "TP2"],
}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _pn(lib, part_key: str, pin_name: str) -> str:
    """Pin *number* for a named pin of a library part."""
    return lib.get(part_key).pin(pin_name).number


def _find(part, *candidates):
    """First pin matching any of the candidate names, or None.

    The structural device model and the real ball map name the same pin
    differently -- ``DDR_DQ3`` against ``MSS_DDR_DQ3``, ``SGMII0_TXP`` against
    ``MSS_SGMII_TXP0``.  Resolving through a candidate list keeps the design
    file working against either, instead of silently wiring nothing.
    """
    for name in candidates:
        hits = part.pins_named(name)
        if hits:
            return hits[0]
        # the real map suffixes special functions after a slash
        for pin in part.pins:
            if pin.name == name or pin.name.split("/")[0] == name:
                return pin
    return None


def _wire_ddr4(b, fpga_ref: str, mem_ref: str) -> None:
    """Wire the MSS DDR4 controller to a x16 DDR4 device.

    The PolarFire MSS controller is x32-capable; this board fits one x16 part,
    so the upper byte lanes stay unconnected and the controller is configured
    for x16.  DQ/DQS/DM are declared as matched groups for layout.
    """
    d = b.design
    fpga = d.instances[fpga_ref].part
    mem = d.instances[mem_ref].part

    def mem_pin(name):
        p = mem.pins_named(name)
        return p[0].number if p else None

    for i in range(16):
        fp = _find(fpga, "MSS_DDR_DQ%d" % i, "DDR_DQ%d" % i)
        mp = mem_pin("DQ%d" % i)
        if fp and mp:
            n = d.connect("DDR_DQ%d" % i, (fpga_ref, fp.number),
                          (mem_ref, mp), net_class="ddr4_data")
            n.notes = "group:ddr4_dq%d" % (i // 8)

    for lane, (dqs_p, dqs_n, dm) in enumerate(
            [("LDQS_t", "LDQS_c", "NF/~{LDM}/~{LDBI}"),
             ("UDQS_t", "UDQS_c", "NF/~{UDM}/~{UDBI}")]):
        fp = _find(fpga, "MSS_DDR_DQS_P%d" % lane, "DDR_DQS%dP" % lane)
        fn = _find(fpga, "MSS_DDR_DQS_N%d" % lane, "DDR_DQS%dN" % lane)
        mp, mn = mem_pin(dqs_p), mem_pin(dqs_n)
        if fp and mp:
            d.connect("DDR_DQS%d_P" % lane, (fpga_ref, fp.number),
                      (mem_ref, mp), net_class="ddr4_clk",
                      diff_pair="DDR_DQS%d" % lane, polarity="P")
        if fn and mn:
            d.connect("DDR_DQS%d_N" % lane, (fpga_ref, fn.number),
                      (mem_ref, mn), net_class="ddr4_clk",
                      diff_pair="DDR_DQS%d" % lane, polarity="N")
        fdm = _find(fpga, "MSS_DDR_DM%d" % lane, "DDR_DM%d" % lane)
        mdm = mem_pin(dm)
        if fdm and mdm:
            d.connect("DDR_DM%d" % lane, (fpga_ref, fdm.number),
                      (mem_ref, mdm), net_class="ddr4_data")

    # A10, A12 and A14-A16 carry a second command function in DDR4.
    addr_alias = {10: "A10/AP", 12: "A12/~{BC}", 14: "A14/~{WE}",
                  15: "A15/~{CAS}", 16: "A16/~{RAS}"}
    for i in range(17):
        fp = _find(fpga, "MSS_DDR_A%d" % i, "DDR_A%d" % i)
        mp = mem_pin(addr_alias.get(i, "A%d" % i))
        if fp and mp:
            n = d.connect("DDR_A%d" % i, (fpga_ref, fp.number),
                          (mem_ref, mp), net_class="ddr4_addr")
            n.notes = "group:ddr4_addr"

    ctrl = {
        "DDR_BA0":     (("MSS_DDR_BA0", "DDR_BA0"), "BA0"),
        "DDR_BA1":     (("MSS_DDR_BA1", "DDR_BA1"), "BA1"),
        "DDR_BG0":     (("MSS_DDR_BG0", "DDR_BG0"), "BG0"),
        "DDR_CS_N":    (("MSS_DDR_CS0", "DDR_CS_N"), "~{CS}"),
        "DDR_ODT":     (("MSS_DDR_ODT0", "DDR_ODT"), "ODT"),
        "DDR_CKE":     (("MSS_DDR_CKE0", "DDR_CKE"), "CKE"),
        "DDR_ACT_N":   (("MSS_DDR_ACT_N", "DDR_ACT_N"), "~{ACT}"),
        "DDR_RESET_N": (("MSS_DDR_RAM_RST_N", "DDR_RESET_N"), "~{RESET}"),
        "DDR_PARITY":  (("MSS_DDR_PARITY", "DDR_PARITY"), "PAR"),
        "DDR_ALERT_N": (("MSS_DDR_ALERT_N", "DDR_ALERT_N"), "~{ALERT}"),
    }
    for fname, (cands, mname) in ctrl.items():
        fp = _find(fpga, *cands)
        mp = mem_pin(mname)
        if fp and mp:
            n = d.connect(fname, (fpga_ref, fp.number), (mem_ref, mp),
                          net_class="ddr4_addr")
            n.notes = "group:ddr4_addr"

    for pol, real, mname in (("P", "MSS_DDR_CK0", "CK_t"),
                             ("N", "MSS_DDR_CK_N0", "CK_c")):
        fp = _find(fpga, real, "DDR_CK%s" % pol)
        mp = mem_pin(mname)
        if fp and mp:
            d.connect("DDR_CK_%s" % pol, (fpga_ref, fp.number),
                      (mem_ref, mp), net_class="ddr4_clk",
                      diff_pair="DDR_CK", polarity=pol)

    # memory supplies
    synth.wire_named(b, mem_ref, {
        "V_{DD}": "VDD_1V2_DDR", "V_{DDQ}": "VDD_1V2_DDR",
        "V_{PP}": "VDD_2V5",
        "V_{SS}": "GND", "V_{SSQ}": "GND",
        "ZQ": "DDR_ZQ", "TEN": "GND"})
    fv = _find(fpga, "MSS_DDR_VREF_IN", "DDR_VREF")
    if fv:
        d.connect("DDR_VREF", (fpga_ref, fv.number))
    fz = _find(fpga, "MSS_DDR_RZQ", "DDR_RZQ")
    if fz:
        d.connect("DDR_RZQ_FPGA", (fpga_ref, fz.number))
        b.resistor("240 1%", "DDR_RZQ_FPGA", "GND")


def _wire_phy(b, phy_ref: str, rj45_ref: str) -> None:
    """TI DP83867IS: SGMII to the MSS, copper MDI to the jack.

    The MSS SGMII is a dedicated PHY on bank 5 at 2.5 V and brings its own
    reference, so the DP83867's SGMII_COP/CON clock outputs are unused here.
    SGMII data is AC-coupled, as the datasheet requires.
    """
    synth.wire_named(b, phy_ref, {
        "VDD1P0": "VDD_1V0_PHY",
        "VDDA2P5": "VDD_2V5",
        "VDDA1P8": "VDD_1V8",
        # MDIO reaches MSS bank 2 at 1.8 V, so the I/O rail matches it
        "VDDIO": "VDD_1V8",
        "GND": "GND",
        "MDC": "ETH_MDC", "MDIO": "ETH_MDIO",
        "RESET_N": "DEV_RESET_N", "INT_PWDN_N": "ETH_INT_N",
        # XO deliberately absent -- see the note where its capacitor used to
        # be: "Must be left floating if a clock oscillator is used", and Y2 is
        # an oscillator.
        "XI": "ETH_XTAL_IN",
        "RBIAS": "ETH_RBIAS", "CLK_OUT": "ETH_CLK_OUT",
        "LED_0": "ETH_LED0", "LED_1": "ETH_LED1", "LED_2": "ETH_LED2",
        "GPIO_0": "ETH_GPIO0", "GPIO_1": "ETH_GPIO1",
        "JTAG_CLK": "GND", "JTAG_TMS": "GND", "JTAG_TDI": "GND",
    })

    # SGMII, AC-coupled both ways.  Pin names carry the RGMII alias after a
    # slash, so look them up by their full recorded name.
    for fpga_net, phy_name, pol in (
            ("ETH_SGMII_TX", "SGMII_SIP/TX_D1", "P"),
            ("ETH_SGMII_TX", "SGMII_SIN/TX_D0", "N"),
            ("ETH_SGMII_RX", "SGMII_SOP/RX_D2", "P"),
            ("ETH_SGMII_RX", "SGMII_SON/RX_D3", "N")):
        mid = "%s_%s_AC" % (fpga_net, pol)
        b.design.connect(mid, (phy_ref, _phy_pin(b, phy_ref, phy_name)),
                         net_class="sgmii", diff_pair=fpga_net + "_AC",
                         polarity=pol)
        # 2.1 V, and the basis is worth stating because it is a domain bound
        # rather than a pin spec: `references/DP83867IS.pdf`'s absolute
        # maximum table lists MDI, the MAC interface, JTAG and XI, and **does
        # not list the SGMII pins**. What it does give is the signal --
        # "VOD SGMII ... 300 800 mV Peak Differential" -- and the SerDes sits
        # in the 1.8 V analogue domain whose supply is rated "VDDA1P8 -0.3 to
        # 2.1 V". A series AC-coupling capacitor stands off the difference in
        # common mode between two ends that are both inside that domain.
        b.capacitor("100nF", "%s_%s" % (fpga_net, pol), mid, working_v=2.1)

    b.resistor("11k 1%", "ETH_RBIAS", "GND")
    # CLK_OUT is a VDDIO-referenced digital output and VDDIO is VDD_1V8 here,
    # so `references/DP83867IS.pdf` bounds it at VDDIO + 0.3 = 2.1 V.
    b.capacitor("100nF", "ETH_CLK_OUT", working_v=2.1)
    for _n in ("ETH_LED0", "ETH_LED1", "ETH_LED2"):
        b.resistor("330", _n, "VDD_1V8")
    for _n in ("ETH_GPIO0", "ETH_GPIO1"):
        b.resistor("10k", _n, "GND")

    # 25 MHz reference crystal for the PHY itself
    b.place("XTAL", ref="Y2", value="25 MHz")
    synth.wire_named(b, "Y2", {"OUT": "ETH_XTAL_IN", "GND": "GND",
                               "VDD": "VDD_3V3", "VC": "GND"})
    # No capacitor on XO. `references/DP83867IS.pdf`, pin 14: "CRYSTAL
    # OUTPUT: Second terminal for 25MHz crystal. **Must be left floating if a
    # clock oscillator is used.**" Y2 is a 4-pin SMD oscillator driving XI
    # from its OUT pin, so there is no crystal for XO to be the far end of,
    # and loading it is loading a floating pin the datasheet asks to leave
    # alone. Found by sourcing capacitor working voltages from the datasheets
    # of the parts they serve.

    # Copper MDI into the jack's integrated magnetics
    jack = b.design.instances[rj45_ref].part
    for i, pair in enumerate("ABCD"):
        for half, (suffix, pol) in enumerate((("P", "P"), ("M", "N"))):
            net = "ETH_MDI%d_%s" % (i, pol)
            b.design.connect(
                net,
                (phy_ref, _phy_pin(b, phy_ref, "TD_%s_%s" % (suffix, pair))),
                (rj45_ref, jack.pins[i * 2 + half].number),
                net_class="sgmii", diff_pair="ETH_MDI%d" % i, polarity=pol)

    b.load("VDD_1V0_PHY", phy_ref, 240)
    b.load("VDD_2V5", phy_ref, 110)
    b.load("VDD_1V8", phy_ref, 80)
    b.decouple("VDD_1V0_PHY", ["10uF"] + ["1uF", "100nF"] * 4, owner=phy_ref)
    b.decouple("VDD_2V5", ["1uF", "100nF", "1uF", "100nF"], owner=phy_ref)


def _phy_pin(b, ref: str, name: str) -> str:
    pins = b.design.instances[ref].part.pins_named(name)
    return pins[0].number if pins else "1"


# --------------------------------------------------------------------------
# Routing: this design opts in to the fine-pitch escape fanout
# --------------------------------------------------------------------------

def alpha15_fanout():
    """The BGA escape fanout this board needs, as :class:`FanoutOptions`.

    Opt-in rather than a router default, because the stage is only worth its
    keepout where the grid router cannot escape a package on its own, and that
    is a property of the *design* -- of the packages it actually contains -- not
    of the router.  A board of 1.0 mm-pitch BGAs and QFNs should not pay for
    this; this board has a 784-ball 0.8 mm FCVG784 carrying 195 connected
    signal balls and 194 of the design's 357 routable nets, and it was measured
    losing 131 of 172 unrouted nets to that one part.

    ``max_dogbone_ring`` is the one number here that is a choice and not a
    threshold, and it is measured, not assumed -- see D-044 for the sweep.  A
    dogbone via is not free: it lands on the gap lattice that every ring
    further in has to escape *through*, so pushing dogbones deeper trades an
    inner ball's escape against the outer rings' channels.

    ``via_in_pad`` is read off the board rather than set here.  D-024 chose ten
    layers *expecting* to need via-in-pad, and ``examples/alpha15/alpha15_layout.yaml``
    declares it; D-034 then found that nothing in ``bdgen`` ever read that flag
    -- the router permitted in-pad vias as an emergent fallback whether the
    board declared them or not.  This is the first stage that honours the
    declaration, which is also the first time turning it off changes anything.
    """
    from bdgen.layout.fanout import FanoutOptions
    from alpha15_layout import alpha15_layout_board

    return FanoutOptions(
        max_dogbone_ring=ALPHA15_MAX_DOGBONE_RING,
        via_in_pad=bool(alpha15_layout_board().via_in_pad),
        escape_only=True,
    )


#: 0 means "every ring that has a legal site gets a dogbone", and that is what
#: measured best -- narrowly.  Five seeds, same placements, D-044:
#:
#: ==================  ==========  ====
#: max_dogbone_ring    mean        best
#: ==================  ==========  ====
#: 0 (no limit)             55.9%  57.7%
#: 4                        55.7%  58.0%
#: (no fanout at all)       50.6%  52.9%
#: ==================  ==========  ====
#:
#: A 0.2-point difference in the mean over five seeds is not a result, so the
#: tie-break is that no limit needs no arbitrary cut and escapes every one of
#: U1's 195 connected balls. Do not read 58.0% as "ring 4 is better": it is one
#: seed, and its mean is lower.
ALPHA15_MAX_DOGBONE_RING = 0


# --------------------------------------------------------------------------
# Routing: and to the pad-to-plane vias, which the pours made necessary
# --------------------------------------------------------------------------

def alpha15_plane_vias():
    """Pad-to-plane connection vias for this board, as
    :class:`bdgen.layout.planevia.PlaneViaOptions`.

    Opt-in for the same reason the fanout is: it changes the via count on
    every board that turns it on, and every routing and DRC number recorded
    from D-025 to D-045 was measured without it.  Unlike the fanout it costs
    the router nothing, because it runs *after* the last search rather than
    before the first -- 57.7% on seed 0 either way, the same 206 of 357 nets.

    Both tiers are on, and that is measured rather than assumed.  Held against
    the D-045 board -- same placement, same 1655 segments, same pours -- the
    three policies reach these numbers of pads *electrically* joined to their
    own pour by KiCad's own connectivity:

    ==================  ======  ======  ======  =============  ===========
    policy              vias    in pad  necked  pads joined    unconnected
    ==================  ======  ======  ======  =============  ===========
    none                     0       0       0             21         1396
    in pad only            560     560       0            574          843
    short stub only        712       0     191            714          708
    both                   737     560      69            752          671
    ==================  ======  ======  ======  =============  ===========

    Stub-only looks competitive on pad count and is not: 191 of its 712 stubs
    have to neck to the 0.10 mm minimum trace width to fit between
    neighbouring balls.  DRC is 71 in every column.

    ``via_in_pad`` is read off the board rather than restated here.  D-024
    chose ten layers expecting to need in-pad vias, ``alpha15_layout.yaml``
    declares them, and D-034 found the flag had no readers at all -- a second
    literal in this file would be that defect a third time.  What it buys on
    this package is not pad count but conductor: refusing in-pad still reaches
    all 254 of U1's plane-net balls, by putting a 0.10 mm neck on 240 of
    them -- on the supply pins of a part drawing 3.8 A on its core rail.
    """
    from bdgen.layout.planevia import PlaneViaOptions
    from alpha15_layout import alpha15_layout_board

    return PlaneViaOptions(
        via_in_pad=bool(alpha15_layout_board().via_in_pad),
        max_stub_mm=ALPHA15_MAX_PLANE_STUB_MM,
    )


#: How far outside a pad a plane via may stand, with a trace back to the pad.
#: 0 turns the fallback off entirely.
#:
#: 0.8 mm is where the return stops: extending the search to 1.2 mm with twice
#: the directions and half the step finds **18 more vias out of 737** and takes
#: four times as long, which is not a result.  What it does not fix is the real
#: limit -- 82 of U1's 254 plane-net balls are blocked by the router's own
#: escape traces passing inside the 0.404 mm a 0.20 mm drill needs from a
#: track, and no stub length reaches past a trace that is in the way.
ALPHA15_MAX_PLANE_STUB_MM = 0.8
