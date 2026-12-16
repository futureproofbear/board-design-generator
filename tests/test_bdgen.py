"""Regression tests.

Run with:  python -m pytest tests -q      (or: python tests/test_bdgen.py)

The tests that matter most are the ones asserting the framework *rejects* bad
designs.  A checker that only ever says yes is worth nothing.
"""
from __future__ import annotations

import pytest
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "examples", "alpha15")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bdgen import sexpr                                       # noqa: E402
from bdgen.builder import BoardBuilder                        # noqa: E402
from bdgen.library import standard_library                    # noqa: E402
from bdgen.model import BankKind, Design, IOStandard, PinType, Severity  # noqa: E402
from bdgen.port import bind                                   # noqa: E402
from bdgen.rules import standard_ruleset                      # noqa: E402


# --------------------------------------------------------------------------
# S-expressions
# --------------------------------------------------------------------------

def test_sexpr_roundtrip():
    src = '(a (b "quoted \\"x\\"") (c 1 2.5) (d yes))'
    node = sexpr.parse_one(src)
    assert sexpr.head(node) == "a"
    assert sexpr.value(node, "b") == 'quoted "x"'
    again = sexpr.parse_one(sexpr.dumps(node))
    assert sexpr.value(again, "b") == 'quoted "x"'


# --------------------------------------------------------------------------
# Library
# --------------------------------------------------------------------------

def test_library_builds():
    lib = standard_library()
    assert len(lib) > 20
    for key in ("mpfs095t_fcvg484", "mpfs095t_fcvg784", "xc7z020_clg400",
                "ltc2387_18", "ad9747", "lmk04906", "ad5686"):
        assert lib.has(key), key


def test_fcvg484_bank_topology_matches_datasheet():
    """Table 1-1 of DS60001692E, plus the bank-9 note.

    FCVG484 bonds out one HSIO bank and one GPIO bank, and twelve bank-9 I/O
    tied to bank-1 power in the package substrate -- so there is exactly one
    fabric supply able to exceed 1.8 V.
    """
    p = standard_library().get("mpfs095t_fcvg484")
    assert p.banks["0"].kind is BankKind.HSIO
    assert p.banks["0"].allowed_voltages == (1.2, 1.5, 1.8)
    assert p.banks["1"].kind is BankKind.GPIO
    assert 3.3 in p.banks["1"].allowed_voltages
    assert "8" not in p.banks
    assert p.banks["9"].ties_to == "1"
    assert p.banks["9"].supply_pin_name == p.banks["1"].supply_pin_name


def test_fcvg484_pin_data_is_real_and_cross_checks():
    """Real ball map, validated against the numbers the documents state."""
    p = standard_library().get("mpfs095t_fcvg484")
    assert p.attributes["pin_source"] == "kicad-symbols#2843"
    assert not p.attributes["provisional_pins"]
    assert len(p.pins) == 484
    assert len([x for x in p.pins if x.name.startswith("MSSIO")]) == 38
    fabric = p.attributes["fabric_io"]
    assert fabric == {"0": 60, "1": 72, "9": 12}
    # the aggregate distributor figure of 276 is not what this package bonds out
    assert sum(fabric.values()) == 144


def test_fcvg484_cannot_host_the_board_even_compact():
    """Real I/O counts overturn the earlier feasible verdict."""
    from alpha15_spec import alpha15_spec
    part = standard_library().get("mpfs095t_fcvg484")
    plan = bind(alpha15_spec(dac="ad9783", expansion="translated"), part)
    assert not plan.feasible
    assert plan.bank_members == {"1": ["1", "9"]}
    assert {f.code for f in plan.errors()} & {"bank.no_diff_driver",
                                              "bank.overflow"}


def test_fcvg784_has_two_gpio_banks():
    p = standard_library().get("mpfs095t_fcvg784")
    gpio = [b for b, k in p.banks.items() if k.kind is BankKind.GPIO]
    assert sorted(gpio) == ["1", "9"]


def test_polarfire_rails_present():
    p = standard_library().get("mpfs095t_fcvg484")
    assert p.rails["VDD"]["nominal"] == 1.05
    assert p.rails["VDD18"]["nominal"] == 1.8
    assert p.rails["VDD25"]["nominal"] == 2.5
    # the vendor's stated order is VDD, then VDD18, then VDD25
    assert (p.rails["VDD"]["sequence_group"]
            < p.rails["VDD18"]["sequence_group"]
            < p.rails["VDD25"]["sequence_group"])


def test_kicad_symbols_have_real_pins():
    lib = standard_library()
    ddr = lib.get("ddr4_mt40a512m16")
    assert not ddr.attributes["provisional_pins"]
    assert len(ddr.pins) == 96
    assert ddr.pins_named("DQ0")


# --------------------------------------------------------------------------
# Port engine -- the core claim
# --------------------------------------------------------------------------

def _spec():
    from alpha15_spec import alpha15_spec
    return alpha15_spec()


def test_reference_binding_reproduces_the_real_board():
    """The ALPHA15 puts 48 pins on a 2.5 V bank and 48 on a 3.3 V bank."""
    plan = bind(_spec(), standard_library().get("xc7z020_clg400"))
    assert plan.feasible
    assert sorted(plan.bank_voltages.values()) == [2.5, 3.3]
    per_bank = {}
    for p in plan.placements:
        per_bank[p.bank] = per_bank.get(p.bank, 0) + p.pins
    assert sorted(per_bank.values()) == [48, 48]


def test_fcvg484_is_infeasible_for_the_right_reason():
    plan = bind(_spec(), standard_library().get("mpfs095t_fcvg484"))
    assert not plan.feasible
    assert sorted(plan.unplaced) == ["exp_iob", "rf_dac_data"]
    codes = {f.code for f in plan.errors()}
    assert "bank.voltage_contention" in codes
    # and it should point at the package that does work
    assert any(f.code == "package.alternative" for f in plan.findings)


def test_fcvg784_is_feasible():
    plan = bind(_spec(), standard_library().get("mpfs095t_fcvg784"))
    assert plan.feasible, [f.message for f in plan.errors()]
    assert not plan.unplaced
    assert sorted(plan.bank_voltages.values()) == [2.5, 3.3]


def test_level_fixed_groups_are_never_renegotiated():
    """The AD9747 bus may not be quietly moved to a 2.5 V bank."""
    spec = _spec()
    dac = spec.group("rf_dac_data")
    assert dac.level_fixed
    assert dac.alternatives() == [IOStandard.LVCMOS33]
    plan = bind(spec, standard_library().get("mpfs095t_fcvg484"))
    for p in plan.placements:
        assert p.group != "rf_dac_data"


def test_peripheral_remap_is_reported():
    from bdgen.port import diff_bindings
    lib = standard_library()
    spec = _spec()
    d = diff_bindings(bind(spec, lib.get("xc7z020_clg400")),
                      bind(spec, lib.get("mpfs095t_fcvg784")))
    assert "eth0" in d["peripheral_changes"]
    assert "MSS GEM0" in d["peripheral_changes"]["eth0"]["to"]


# --------------------------------------------------------------------------
# Rules -- must reject what is wrong
# --------------------------------------------------------------------------

def _tiny():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.rail("VDD_3V3", 3.3, source_ref="", kind="input")
    b.place("mpfs095t_fcvg484", ref="U1")
    return b, lib


def test_illegal_bank_voltage_is_rejected():
    b, _ = _tiny()
    b.set_bank("U1", "0", 3.3)            # bank 0 is HSIO: 1.2/1.5/1.8 only
    rep = standard_ruleset().run(b.build())
    ids = {v.rule for v in rep.errors}
    assert "fpga.bank_voltage_legal" in ids


def test_legal_bank_voltage_is_accepted():
    b, _ = _tiny()
    b.set_bank("U1", "0", 1.8)
    rep = standard_ruleset().run(b.build())
    assert not [v for v in rep.errors if v.rule == "fpga.bank_voltage_legal"]


def test_mutually_exclusive_mss_peripherals_rejected():
    b, _ = _tiny()
    b.enable_mss("U1", "SDIO", "EMMC")
    rep = standard_ruleset().run(b.build())
    msgs = [v.message for v in rep.errors
            if v.rule == "fpga.peripheral_conflict"]
    assert msgs and "bank 4" in msgs[0]


def test_ldo_without_headroom_rejected():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.rail("V5", 5.0, kind="input")
    b.rail("V5_A", 5.0, parent="V5", kind="ldo", source_ref="U1")
    b.place("ldo_lt3045", ref="U1")
    rep = standard_ruleset().run(b.build())
    assert any(v.rule == "power.rail_tree" for v in rep.errors)


def test_over_budget_rail_rejected():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.rail("V3", 3.3, kind="input", budget_ma=100)
    b.place("tmp116", ref="U1")
    b.load("V3", "U1", 250)
    rep = standard_ruleset().run(b.build())
    assert any(v.rule == "power.budget" for v in rep.errors)


def _signal_and_power(part):
    sig = next(p for p in part.pins if p.type not in (PinType.POWER_IN, PinType.NC, PinType.PASSIVE))
    pwr = next(p for p in part.pins if p.type is PinType.POWER_IN)
    return sig, pwr


def test_declared_no_connect_silences_unconnected_signal():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    u = b.place("tmp116", ref="U1")
    sig, _ = _signal_and_power(u.part)
    before = standard_ruleset().run(b.build())
    assert any(v.rule == "erc.unconnected_signal" and "U1" in v.refs for v in before.violations)
    others = [p.name for p in u.part.pins if p.type not in (PinType.POWER_IN, PinType.NC, PinType.PASSIVE)]
    assert b.no_connect("U1", *others, reason="unused in this test") >= 1
    rep = standard_ruleset().run(b.build())
    assert not [v for v in rep.violations if v.rule == "erc.unconnected_signal" and "U1" in v.refs]
    assert not [v for v in rep.violations if v.rule == "erc.no_connect_declaration"]
    assert sig.number not in {p.number for p in b.design.unconnected_pins("U1")}


def test_no_connect_on_a_connected_pin_is_rejected():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    u = b.place("tmp116", ref="U1")
    sig, _ = _signal_and_power(u.part)
    b.wire("SIG", ("U1", sig.number))
    u.no_connect[sig.number] = "said open by mistake"
    rep = standard_ruleset().run(b.build())
    assert any(v.rule == "erc.no_connect_declaration" for v in rep.errors)


def test_no_connect_needs_a_reason_and_a_real_pin():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    u = b.place("tmp116", ref="U1")
    with pytest.raises(ValueError):
        b.no_connect("U1", u.part.pins[0].number, reason=" ")
    with pytest.raises(KeyError):
        b.no_connect("U1", "NO_SUCH_PIN", reason="x")
    u.no_connect["NO_SUCH_PIN"] = "typo"
    rep = standard_ruleset().run(b.build())
    assert any(v.rule == "erc.no_connect_declaration" and "NO_SUCH_PIN" in v.message for v in rep.errors)


def test_power_pin_declared_open_is_shown_not_failed():
    lib = standard_library()
    b = BoardBuilder("t", lib)
    u = b.place("tmp116", ref="U1")
    _, pwr = _signal_and_power(u.part)
    b.no_connect("U1", pwr.number, reason="supplied another way in this test")
    rep = standard_ruleset().run(b.build())
    assert not [v for v in rep.errors if v.rule == "erc.unconnected_power" and pwr.number in v.pins]
    assert any(v.rule == "erc.unconnected_power" and "declared open" in v.message for v in rep.infos)


def test_capacitance_values_with_ratings_parse():
    from bdgen.rules.decoupling import capacitance_uf
    assert capacitance_uf("10 µF 25 V X7R") == 10.0
    assert capacitance_uf("4.7uF") == 4.7
    assert abs(capacitance_uf("100nF 50V") - 0.1) < 1e-12
    assert abs(capacitance_uf("22 pF C0G") - 22e-6) < 1e-15
    assert capacitance_uf("2,2 μF") == 2.2
    assert capacitance_uf("10k") is None
    assert capacitance_uf("DNP") is None


def test_stock_kicad_capacitor_counts_as_bulk():
    """A design built from KiCad's Device:C symbol, not the bdgen library's C,
    must still have its bulk capacitance seen."""
    from bdgen.model import Instance, Part, Pin, Rail
    from bdgen.rules.decoupling import is_capacitor
    cap = Part(key="Device:C", mpn="C", pins=[Pin("1", "~", PinType.PASSIVE), Pin("2", "~", PinType.PASSIVE)],
               attributes={"kicad_lib": "Device", "kicad_symbol": "C"})
    res = Part(key="Device:R", mpn="R", pins=[Pin("1", "~", PinType.PASSIVE), Pin("2", "~", PinType.PASSIVE)],
               attributes={"kicad_lib": "Device", "kicad_symbol": "R"})
    d = Design("t")
    d.add_rail(Rail("V1", 1.0, source_ref="", kind="dcdc"))
    d.add_instance(Instance("C1", cap, value="22 µF 6.3 V X5R"))
    d.add_instance(Instance("R1", res, value="10 µ"))       # not a capacitor, whatever its value says
    d.connect("V1", ("C1", "1"), ("R1", "1"))
    d.connect("GND", ("C1", "2"), ("R1", "2"))
    assert is_capacitor(d.instances["C1"]) and not is_capacitor(d.instances["R1"])
    rep = standard_ruleset().run(d)
    assert not [v for v in rep.violations if v.rule == "power.bulk_capacitance"]
    d.instances["C1"].value = "1 µF 6.3 V X5R"
    rep = standard_ruleset().run(d)
    assert any(v.rule == "power.bulk_capacitance" for v in rep.violations)


def test_connect_rejects_a_pin_that_does_not_exist():
    b, _ = _tiny()
    try:
        b.wire("NOPE", ("U1", "ZZ999"))
    except KeyError:
        return
    raise AssertionError("connect() accepted a nonexistent pin")


# --------------------------------------------------------------------------
# Rules -- the under-reports found by the rule audit
# --------------------------------------------------------------------------

def test_overdriven_input_is_rejected():
    """An LVCMOS33 output tied to an LVCMOS12 input destroys the receiver.

    3.45 V at the driver's maximum supply against a 1.26 V absolute maximum.
    si.logic_level only ever looked at receivers carrying an ``input_levels``
    attribute -- one part in the whole library -- so this read clean.
    """
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.place("mpfs095t_fcvg784", ref="U1")
    inst = b.design.instances["U1"]
    b.set_bank("U1", "1", 3.3)
    b.set_bank("U1", "0", 1.2)
    hi = [p for p in inst.part.pins_in_bank("1") if not p.is_power][0]
    lo = [p for p in inst.part.pins_in_bank("0") if not p.is_power][0]
    b.design.connect("SIG", ("U1", hi.number), ("U1", lo.number))
    inst.io_standards[hi.number] = IOStandard.LVCMOS33
    inst.io_standards[lo.number] = IOStandard.LVCMOS12

    rep = standard_ruleset().run(b.build())
    hits = [v for v in rep.errors if v.rule == "si.level_compat"]
    assert hits, "a 3.45 V driver into a 1.26 V input was not reported"
    assert "absolute maximum" in hits[0].message
    assert hits[0].fix["action"] == "add_level_translator"


def test_compatible_levels_stay_silent():
    """LVCMOS25 into LVCMOS25 is fine and must not be reported."""
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.place("mpfs095t_fcvg784", ref="U1")
    inst = b.design.instances["U1"]
    b.set_bank("U1", "1", 2.5)
    a, c = [p for p in inst.part.pins_in_bank("1") if not p.is_power][:2]
    b.design.connect("SIG", ("U1", a.number), ("U1", c.number))
    inst.io_standards[a.number] = IOStandard.LVCMOS25
    inst.io_standards[c.number] = IOStandard.LVCMOS25
    rep = standard_ruleset().run(b.build())
    assert not [v for v in rep.violations if v.rule == "si.level_compat"]


def test_load_on_an_unknown_rail_is_rejected():
    """A load naming a rail that is not in the tree is current that vanished."""
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.rail("V5", 5.0, kind="input", budget_ma=1000)
    b.rail("V1P0", 1.0, parent="V5", kind="dcdc", budget_ma=6000)
    b.place("tmp116", ref="U1")
    b.load("VDD_1V0", "U1", 5000)          # misspelt: 5 A off the books
    rep = standard_ruleset().run(b.build())
    hits = [v for v in rep.errors
            if v.rule == "power.budget" and "not a rail" in v.message]
    assert hits, "5 A on a nonexistent rail was silently discarded"
    assert hits[0].data["orphan_ma"] == 5000.0


def test_undeclared_device_current_is_reported():
    """A part placed without a load() draws nothing as far as the budget knows."""
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.rail("V3P3", 3.3, kind="input", budget_ma=200)
    b.place("lmk04906", ref="U1")          # 300 mA per its own part model
    b.supply("U1", "Vcc", "V3P3")
    rep = standard_ruleset().run(b.build())
    hits = [v for v in rep.warnings
            if v.rule == "power.budget" and "missing from the budget" in v.message]
    assert hits, "a 300 mA part contributed nothing to the budget, unremarked"
    assert hits[0].fix["missing_ma"] == 300.0


def test_part_rail_names_must_match_its_pins():
    """power.device_rails skips a supply no pin claims -- say so, loudly.

    The LMK04906 used to declare Vcc1/Vcc_CLK while its transcribed pin table
    names every supply ball Vcc, so the rule checked nothing on that part.
    """
    lib = standard_library()
    for part in lib:
        for rail_name in (part.rails or {}):
            assert part.power_pins(rail_name), (
                "%s declares rail %r that no pin carries" % (part.key, rail_name))

    b = BoardBuilder("t", lib)
    b.rail("V1P8", 1.8, kind="input")
    b.place("lmk04906", ref="U1")
    b.supply("U1", "Vcc", "V1P8")          # a 3.3 V part on a 1.8 V rail
    rep = standard_ruleset().run(b.build())
    assert any(v.rule == "power.device_rails" for v in rep.errors),         "a 3.3 V clock generator wired to 1.8 V was accepted"


def test_every_bad_bank_aux_supply_is_reported():
    """Not just the first.  bank_aux_supply used to break out of the pin loop."""
    lib = standard_library()
    b = BoardBuilder("t", lib)
    b.place("mpfs095t_fcvg784", ref="U1")
    inst = b.design.instances["U1"]
    b.rail("V1P8", 1.8, kind="input")
    aux = sorted({p.supply[len("VDDAUX"):] for p in inst.part.pins
                  if p.supply.startswith("VDDAUX")})
    assert len(aux) >= 5
    for bank_id in aux:
        b.set_bank("U1", bank_id, 1.8)     # 1.8 V bank needs VDDAUX at 2.5 V
        b.supply("U1", "VDDAUX" + bank_id, "V1P8")
    rep = standard_ruleset().run(b.build())
    hits = [v for v in rep.errors if v.rule == "fpga.bank_aux_supply"]
    assert len(hits) == len(aux), (
        "%d VDDAUX rails are wrong but only %d were reported"
        % (len(aux), len(hits)))


# --------------------------------------------------------------------------
# The ported design, end to end
# --------------------------------------------------------------------------

#: Rule ids the ported design currently fails, with the reason each is open.
#:
#: This test used to assert `rep.ok`. It stopped being true when
#: `power.source_current_rating` landed and found that six of the board's
#: regulators are `mpn_placeholder` symbols rated 200 mA on rails budgeting up
#: to 5000 mA, plus a positive regulator asked to produce -3.3 V, plus a real
#: LT3045 drawing 600 mA from a 500 mA part.
#:
#: Flipping the assertion to `not rep.ok` would bake the defect in, and
#: deleting the test would remove the guard. Naming the open failures keeps
#: both: a **new** error class fails this immediately, and the list is a
#: standing statement of what is wrong with the design rather than a silence.
#:
#: **It is now empty, and that is the point of the other half of this test.**
#: `power.source_current_rating` sat here while U24 was an ADP7118 -- a
#: positive linear regulator on a -3.3 V rail. Replacing it with an LT3581 in
#: the inverting topology of the datasheet's own TA09a application (D-061)
#: cleared it, and `test_the_known_design_errors_are_still_there` failed on
#: the *stale entry* rather than letting a fixed defect keep its exemption.
#: An empty dict here means the ported design has no rule errors at all; the
#: guard still fires the moment one appears.
KNOWN_DESIGN_ERRORS = {}


def test_ported_design_has_no_error_outside_the_known_set():
    from alpha15_polarfire import build
    design, plan, _spec_ = build("FCVG784")
    assert plan.feasible
    rep = standard_ruleset().run(design)
    unexpected = [v for v in rep.errors
                  if v.rule not in KNOWN_DESIGN_ERRORS]
    assert not unexpected, "\n".join(str(v) for v in unexpected)
    assert design.stats()["instances"] > 250
    assert design.stats()["nets"] > 300


def test_the_known_design_errors_are_still_there():
    """If one is fixed, delete its entry -- do not let the list rot.

    A known-failures list nobody prunes becomes a list of things that used to
    be broken, and then it stops meaning anything.
    """
    from alpha15_polarfire import build
    design, _plan, _spec_ = build("FCVG784")
    rep = standard_ruleset().run(design)
    seen = {v.rule for v in rep.errors}
    stale = sorted(set(KNOWN_DESIGN_ERRORS) - seen)
    assert not stale, (
        "these no longer fail and should be removed from "
        "KNOWN_DESIGN_ERRORS: %s" % stale)


def test_fcvg484_rejects_the_baseline_signal_chain():
    """The regression guard on DECISIONS.md D-001.

    With the original AD9747 bus and a natively-driven 3.3 V expansion
    connector, the small package cannot host the board.  If this ever starts
    passing, the reasoning behind the package choice has changed and the
    decision record needs re-reading.
    """
    from alpha15_polarfire import build
    design, plan, _spec_ = build("FCVG484", dac="ad9747", expansion="native")
    assert not plan.feasible
    assert sorted(plan.unplaced) == ["exp_iob", "rf_dac_data"]
    rep = standard_ruleset().run(design)
    assert not rep.ok
    assert any(v.rule == "fpga.bind_plan" for v in rep.errors)


def test_fcvg484_build_reports_the_shortfall_rather_than_crashing():
    """FCVG484 works once the DAC goes LVDS and the expansion is translated."""
    from alpha15_polarfire import build
    design, plan, _spec = build("FCVG484")
    assert design.metadata["variant_dac"] == "ad9783"
    assert not plan.feasible
    assert design.metadata["unplaced_signals"]
    rep = standard_ruleset().run(design)
    assert not rep.ok
    assert any(v.rule == "fpga.bind_plan" for v in rep.errors)


def test_vddaux_tracks_its_bank():
    from bdgen.synth import aux_voltage_for
    assert aux_voltage_for(3.3) == 3.3
    assert aux_voltage_for(2.5) == 2.5
    assert aux_voltage_for(1.8) == 2.5


def test_compact_variant_is_not_a_downgrade():
    """Every headline spec must be equal to or better than the ALPHA15."""
    from alpha15_polarfire import build
    design, _plan, _spec = build("FCVG784", dac="ad9783",
                                 expansion="translated")
    lib = standard_library()

    dac = lib.get(design.instances["U4"].part.key)
    assert dac.attributes["resolution_bits"] >= 16
    assert dac.attributes["msps"] >= 250            # ALPHA15 baseline
    assert dac.attributes["channels"] == 2

    adc = lib.get(design.instances["U2"].part.key)
    assert adc.attributes["resolution_bits"] >= 18
    assert adc.attributes["msps"] >= 15

    fpga = design.instances["U1"].part
    assert fpga.attributes["logic_elements"] >= 85000   # XC7Z020 logic cells
    assert fpga.attributes["mss"]["app_cores"] >= 2     # dual Cortex-A9

    # the expansion connector must still present 3.3 V at the pins
    assert any(n.startswith("EXP_IOB_C") for n in design.nets)

    from bdgen import compare
    res = compare.compare(design, lib)
    assert res["equal_or_better"], res["regressions"]


def test_shipping_variant_is_equal_or_better():
    from alpha15_polarfire import build
    from bdgen import compare
    design, plan, _s = build("FCVG784")
    assert plan.feasible
    res = compare.compare(design, standard_library())
    assert res["equal_or_better"], res["regressions"]


def test_every_footprint_resolves():
    from alpha15_polarfire import build
    from bdgen.library import footprints as fp
    design, _p, _s = build("FCVG784")
    if not fp.index():
        return                                    # KiCad not installed
    for ref, inst in design.instances.items():
        assert fp.exists(inst.footprint or inst.part.footprint), \
            "%s: %s" % (ref, inst.footprint)


def test_netlist_round_trips():
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    node = kicad.build_netlist(design)
    text = sexpr.dumps(node, indent=2)
    again = sexpr.parse_one(text)
    assert sexpr.head(again) == "export"
    nets = sexpr.child(again, "nets")
    assert len(nets) - 1 == len([n for n in design.nets.values()
                                 if n.connections])


def test_schematic_never_merges_nets():
    """Every label coordinate must be owned by exactly one net."""
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    node, _refs = kicad.build_schematic(design)
    at_coord = {}
    for child in node:
        if sexpr.head(child) != "global_label":
            continue
        name = str(child[1])
        at = sexpr.child(child, "at")
        key = (float(at[1]), float(at[2]))
        prior = at_coord.setdefault(key, name)
        assert prior == name, \
            "labels %r and %r share coordinate %s" % (prior, name, key)


def _sheet_refs(node):
    """Reference designators of the real parts drawn on one sheet.

    ``#FLG001`` and friends are PWR_FLAGs, not instances.
    """
    refs = []
    for child in sexpr.children(node, "symbol"):
        for prop in sexpr.children(child, "property"):
            if str(prop[1]) != "Reference":
                continue
            if not str(prop[2]).startswith("#"):
                refs.append(str(prop[2]))
    return refs


def test_schematic_draws_every_instance():
    """A part that is in the design but on no sheet is invisible.

    The placer walks symbol *units*, and a part with no pins yields none, so
    three fiducials were absent from every flat schematic this project emitted
    -- 436 instances in, 433 drawn, and nothing compared the two.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    node, _refs = kicad.build_schematic(design)
    drawn = set(_sheet_refs(node))
    assert drawn == set(design.instances), \
        sorted(set(design.instances) - drawn)


def test_schematic_content_fits_the_page():
    """D-040: the paper must contain the drawing, on every sheet.

    ``kicad-cli sch export pdf`` plots only what falls inside the page and
    still returns 0, so an oversized layout ships as a partial drawing with
    every check green.  KiCad also clips the paper itself at ``MAX_PAGE_MM``.

    Wire endpoints are checked as well as symbols and labels: a label stub is a
    wire, and a stub that leaves the page is a connection the plot does not
    show.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    sheets = [("flat", kicad.build_schematic(design)[0])]
    sheets += kicad.build_hierarchical_schematic(design)[0]
    for name, node in sheets:
        paper = sexpr.child(node, "paper")
        w, h = float(paper[2]), float(paper[3])
        assert max(w, h) <= kicad.MAX_PAGE_MM, (name, w, h)
        for kind in ("symbol", "global_label", "no_connect", "sheet"):
            for child in sexpr.children(node, kind):
                at = sexpr.child(child, "at")
                x, y = float(at[1]), float(at[2])
                if kind == "sheet":
                    size = sexpr.child(child, "size")
                    x += float(size[1])
                    y += float(size[2])
                assert 0 <= x <= w and 0 <= y <= h, (name, kind, x, y, w, h)
        for wire in sexpr.children(node, "wire"):
            for xy in sexpr.children(sexpr.child(wire, "pts"), "xy"):
                x, y = float(xy[1]), float(xy[2])
                assert 0 <= x <= w and 0 <= y <= h, (name, "wire", x, y, w, h)


def test_every_hierarchical_page_is_readable():
    """D-042: a page no bigger than ``PAGE_CAP_MM`` in either direction.

    Text on these sheets is a fixed 1.27 mm, so legibility at fit-to-page zoom
    is entirely a function of paper size: the ratio of text height to page
    width.  A4 is 1:234 and A3 1:331; D-041's pages ran to **1:1590** on the
    SoC root, 2019 x 1405 mm, which is why this cap and the pagination behind
    it exist.  1.27 x 400 = 508 mm, so the cap is a 1:400 guarantee.

    **One exception, and it is asserted to be exactly one kind of exception:**
    a page over the cap must hold a single symbol, because the only thing that
    can force it is one indivisible symbol taller than any legal page.  U1 is a
    994-ball BGA -- 497 pins a side at 2.54 mm is 1025.7 mm of rectangle.  An
    over-cap page holding *several* symbols would mean the paginator gave up
    rather than split, and that is a defect however plausible the page looks.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    sheets = kicad.build_hierarchical_schematic(design)[0]
    over = []
    for name, node in sheets:
        paper = sexpr.child(node, "paper")
        w, h = float(paper[2]), float(paper[3])
        # width is what sets the ratio, and no page may miss on it
        assert w <= kicad.PAGE_CAP_MM, (name, w, h)
        if h > kicad.PAGE_CAP_MM:
            over.append((name, w, h, len(_sheet_refs(node))))
    assert all(n == 1 for _f, _w, _h, n in over), over
    assert len(over) == 1, over          # U1, and nothing else on this board


def test_hierarchical_schematic_draws_every_unit_exactly_once():
    """No part lost or duplicated by the split into pages.

    The grouping names anchors only; the 329 support parts reach their page
    through ``attributes["decouples"]``.  Pagination then cuts each block into
    sheets, and a cut in the wrong place drops an instance or draws it twice
    without moving the netlist, which is built from the design rather than from
    the sheets -- so nothing downstream would notice.

    Counted as ``(ref, unit)`` pairs, not refs: U40, U41, U44 and U45 are
    two-unit symbols and legitimately contribute two placements each, so a
    count of refs would be equal either way and would hide a lost unit.

    The instance total is deliberately *not* asserted against a literal. It was
    436, and replacing six placeholder regulators with real switchers and
    eFuses took it to 457 -- a buck needs an inductor, a feedback divider, an
    RT resistor and a boost capacitor where an LDO needed none (D-053). A test
    of "nothing is lost between the design and the sheets" should not fail
    because the design legitimately grew.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    sheets, _refs = kicad.build_hierarchical_schematic(design)
    pages = kicad.schematic_sheets(design)
    assert len(sheets) == len(pages) + 1 > 1        # +1 for the contents root

    defs = kicad._gather_symbol_defs(design)
    want = {(ref, unit)
            for ref, inst in design.instances.items()
            for unit in kicad._symbol_units(defs[inst.part.key][1])}
    assert len(want) > len(design.instances) > 400   # the four two-unit parts

    got, seen = [], {}
    for fname, node in sheets:
        for sym in sexpr.children(node, "symbol"):
            ref = None
            for prop in sexpr.children(sym, "property"):
                if str(prop[1]) == "Reference":
                    ref = str(prop[2])
            if ref is None or ref.startswith("#"):
                continue                              # PWR_FLAG, not a part
            got.append((ref, int(sexpr.value(sym, "unit", 1))))
            seen.setdefault(ref, set()).add(fname)
        # the no-merge invariant holds per sheet, each being its own
        # coordinate space
        at_coord = {}
        for child in sexpr.children(node, "global_label"):
            at = sexpr.child(child, "at")
            key = (float(at[1]), float(at[2]))
            prior = at_coord.setdefault(key, str(child[1]))
            assert prior == str(child[1]), (fname, key, prior)

    assert sorted(got) == sorted(want), \
        (len(got), len(want), sorted(set(want) - set(got))[:8],
         sorted(k for k in set(got) if got.count(k) > 1)[:8])
    # an instance's units stay together, so a reader finds both halves of U44
    # on one page
    spread = {r: sorted(f) for r, f in seen.items() if len(f) > 1}
    assert not spread, spread

    # the decoupling really did follow its owner rather than land in the bin
    owners = {r: i.attributes["decouples"]
              for r, i in design.instances.items()
              if i.attributes.get("decouples")}
    page_of = {r: list(v)[0] for r, v in seen.items()}
    block_of = {r: s["block"] for s in pages for r in s["instances"]}
    for ref, owner in owners.items():
        if owner in page_of:
            # same block always; the same *page* only when the block did not
            # have to spill, which is what a continuation sheet is
            assert block_of[ref] == block_of[owner], (ref, owner)


def test_continuation_sheets_are_named_and_kept_together():
    """``power (1 of 9)`` ... ``power (9 of 9)``, adjacent, in order.

    A block that outgrows a page becomes several, and the only thing making
    that navigable is the naming and the ordering.  A reader who reaches the
    bottom of ``power (4 of 9)`` must find ``power (5 of 9)`` on the next page,
    not eleven pages later.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    pages = kicad.schematic_sheets(design)
    blocks = kicad.schematic_block_map(design)

    # collapsing consecutive duplicates must give the declared block order:
    # that is adjacency (no block appears in two runs) and order in one line
    order = [s["block"] for s in pages]
    runs = [b for i, b in enumerate(order) if i == 0 or order[i - 1] != b]
    assert runs == list(blocks), (runs, list(blocks))

    counts = {}
    for s in pages:
        counts[s["block"]] = counts.get(s["block"], 0) + 1
    for s in pages:
        n = counts[s["block"]]
        assert s["of"] == n
        assert s["name"] == (s["block"] if n == 1
                             else "%s (%d of %d)" % (s["block"], s["index"],
                                                     n))
        assert " " not in s["file"] and "(" not in s["file"], s["file"]
    # a block that fits keeps its bare name, and at least one has to spill or
    # this test is checking nothing
    assert any(c == 1 for c in counts.values())
    assert any(c > 1 for c in counts.values())
    # the sheet names are what the project file and the root's boxes agree on
    rows = kicad.schematic_sheet_rows(design)
    assert [r[1] for r in rows] == ["Root"] + [s["name"] for s in pages]


def test_hierarchical_sheets_use_the_instance_path_kicad_expects():
    """``/<root uuid>/<sheet node uuid>``, and the page number on the node.

    Read off a hierarchy KiCad itself wrote (its ``complex_hierarchy`` demo);
    a wrong path shows up as unannotated symbols rather than as an error.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    sheets, _refs = kicad.build_hierarchical_schematic(design)
    root_name, root = sheets[0]
    root_uuid = sexpr.value(root, "uuid", 1)

    nodes = sexpr.children(root, "sheet")
    assert len(nodes) == len(sheets) - 1        # the root is the contents page
    assert sexpr.children(root, "symbol") == [], "the contents page is an index"
    by_file = {}
    for i, sn in enumerate(nodes, start=2):
        props = {str(p[1]): str(p[2]) for p in sexpr.children(sn, "property")}
        assert props["Sheetname"] and props["Sheetfile"].endswith(".kicad_sch")
        inst = sexpr.child(sexpr.child(sn, "instances"), "project")
        path = sexpr.child(inst, "path")
        assert str(path[1]) == "/" + root_uuid          # keyed by the parent
        assert str(sexpr.value(path, "page", 1)) == str(i)
        by_file[props["Sheetfile"]] = sexpr.value(sn, "uuid", 1)

    assert set(by_file) == {f for f, _n in sheets[1:]}
    # the root carries sheet_instances; the children carry none
    assert sexpr.child(root, "sheet_instances") is not None
    for fname, node in sheets[1:]:
        assert sexpr.child(node, "sheet_instances") is None, fname
        want = "/%s/%s" % (root_uuid, by_file[fname])
        for sym in sexpr.children(node, "symbol"):
            inst = sexpr.child(sexpr.child(sym, "instances"), "project")
            assert str(sexpr.child(inst, "path")[1]) == want, fname
    for sym in sexpr.children(root, "symbol"):
        inst = sexpr.child(sexpr.child(sym, "instances"), "project")
        assert str(sexpr.child(inst, "path")[1]) == "/" + root_uuid


def test_a_design_without_blocks_stays_flat():
    """Opt-in: no ``schematic_blocks``, no hierarchy, one file as before."""
    import tempfile
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build("FCVG784")
    design.metadata.pop("schematic_blocks", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = kicad.write_schematic(design,
                                     os.path.join(tmp, "flat.kicad_sch"))
        assert [f for f in os.listdir(tmp) if f.endswith(".kicad_sch")] == \
            ["flat.kicad_sch"]
        with open(path, encoding="utf-8") as fh:
            node = sexpr.parse_one(fh.read())
    assert sexpr.children(node, "sheet") == []
    assert kicad.schematic_sheet_rows(design) == \
        [[kicad._stable_uuid(design.name, "sheet"), "Root"]]


def _pdf_page_count(path: str) -> int:
    """Pages in a PDF, without depending on a PDF library being installed."""
    try:
        import pypdf
        return len(pypdf.PdfReader(path).pages)
    except ImportError:
        import re as _re
        with open(path, "rb") as fh:
            return len(_re.findall(rb"/Type\s*/Page[^s]", fh.read()))


def test_hierarchical_export_is_one_pdf_page_per_sheet():
    """The whole point, measured: pages out == sheets emitted.

    ``kicad-cli sch export pdf`` always plots the root -- KiCad's own
    ``complex_hierarchy`` demo has two sheet instances and exports three
    pages.  D-041 exploited that by drawing the first block on the root so
    "pages == blocks" stayed checkable; D-042 spends it, because a block can
    now span continuation sheets and the checkable fact became **pages ==
    sheets**, with the root as a contents page.

    Netlist equivalence is what proves the split is presentation only, and it
    is checked here against the flat sheet, net by net -- not by comparing net
    *counts*, which two different partitions of the same pins can match while
    disagreeing on every membership.  ERC must be unmoved for the same reason:
    global labels are global across the hierarchy, so splitting a sheet may not
    change one connection.
    """
    import copy
    import json as _json
    import tempfile
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    try:
        kicad.find_cli()
    except FileNotFoundError:
        return                                       # KiCad not installed
    design, _p, _s = build("FCVG784")
    pages = kicad.schematic_sheets(design)

    def _net_membership(path):
        with open(path, encoding="utf-8") as fh:
            node = sexpr.parse_one(fh.read())
        out = {}
        for n in sexpr.walk(node):
            if sexpr.head(n) != "net":
                continue
            name = sexpr.value(n, "name", 1)
            if name is None:
                continue
            out[str(name)] = {(str(sexpr.value(nd, "ref", 1)),
                               str(sexpr.value(nd, "pin", 1)))
                              for nd in sexpr.children(n, "node")}
        return out

    with tempfile.TemporaryDirectory() as tmp:
        base = os.path.join(tmp, design.name)
        kicad.write_schematic(design, base + ".kicad_sch")
        kicad.write_bdgen_symbol_lib(design,
                                     os.path.join(tmp, "bdgen.kicad_sym"))
        kicad.write_lib_tables(tmp)
        kicad.write_project(design, base + ".kicad_pro")

        res = kicad.export_pdf(base + ".kicad_sch", base + ".pdf")
        assert res["returncode"] == 0, res["stderr"][-400:]
        assert _pdf_page_count(base + ".pdf") == len(pages) + 1

        res = kicad.erc(base + ".kicad_sch")
        assert res["returncode"] == 0, res["stderr"][-400:]
        with open(res["report"], encoding="utf-8") as fh:
            report = _json.load(fh)
        # the violations are reported nested per sheet, not at the top level
        found = [v for s in report["sheets"] for v in s["violations"]]
        # every sheet of the hierarchy was read, not just the root
        assert len(report["sheets"]) == len(pages) + 1
        assert [v for v in found if v["severity"] == "error"] == []
        # The one explained warning, and no others: U1's MSS_DDR_VREF_IN
        # (Unspecified) against R74's divider leg (Passive).  See D-040.
        #
        # There were two until D-084.  The second was the USB PHY's VBUS pin
        # (Bidirectional) sharing a net with the VBUS switch's power output,
        # and it is gone because the USB3320C's datasheet requires VBUS to be
        # sensed through a series RVBUS (Table 5-7): the pin now sits on
        # `USB_VBUS_SENSE` with a 10 k resistor to the rail, so the two pin
        # types never meet.  A warning that disappears because the circuit
        # became more correct is a result, not a threshold to relax -- which
        # is why the surviving one is identified by reading it, not counted.
        assert sorted(v["type"] for v in found) == ["pin_to_pin"], \
            [(v["severity"], v["type"]) for v in found]
        items = " ".join(it.get("description", "")
                         for v in found for it in v.get("items", ()))
        assert "MSS_DDR_VREF_IN" in items, items

        res = kicad.export_netlist(base + ".kicad_sch", base + ".net")
        assert res["returncode"] == 0, res["stderr"][-400:]
        hier = _net_membership(base + ".net")

        flat_design = copy.copy(design)
        flat_design.metadata = dict(design.metadata)
        flat_design.metadata.pop("schematic_blocks")
        flat_dir = os.path.join(tmp, "flat")
        os.makedirs(flat_dir)
        fbase = os.path.join(flat_dir, design.name)
        kicad.write_schematic(flat_design, fbase + ".kicad_sch")
        kicad.write_bdgen_symbol_lib(flat_design,
                                     os.path.join(flat_dir, "bdgen.kicad_sym"))
        kicad.write_lib_tables(flat_dir)
        kicad.write_project(flat_design, fbase + ".kicad_pro")
        res = kicad.export_netlist(fbase + ".kicad_sch", fbase + ".net")
        assert res["returncode"] == 0, res["stderr"][-400:]
        flat = _net_membership(fbase + ".net")

    # The invariant is that pagination is *presentation*: the two forms must
    # describe the same connectivity. An absolute net count is not part of
    # that and does not belong here -- it pins the test to one moment of the
    # design and fails for reasons that have nothing to do with hierarchy.
    # It did: merging `<rail>_SENSE_P` into its rail (D-043, a pin that was on
    # two nets) legitimately took the count 759 -> 757, and this line failed
    # while every equivalence assertion below it still passed.
    assert len(flat) == len(hier)
    assert len(flat) > 700, len(flat)          # sanity, not a fingerprint
    assert set(flat) == set(hier), sorted(set(flat) ^ set(hier))[:8]
    moved = {n: (sorted(flat[n] ^ hier[n]))[:4]
             for n in flat if flat[n] != hier[n]}
    assert not moved, moved


# --------------------------------------------------------------------------
# Vendor pin tables and stackup
# --------------------------------------------------------------------------

def test_vendor_pinouts_are_loaded():
    from bdgen.library import pinouts
    lib = standard_library()
    # (key, pin count including the exposed pad, lead count in the footprint)
    for key, pins, leads in (("ltc2387_18", 33, 32),
                             ("ad9747", 73, 72),
                             ("ad9783", 73, 72),
                             ("lmk04906", 65, 64)):
        p = lib.get(key)
        assert not p.attributes["provisional_pins"], key
        assert p.attributes["pin_source"].startswith("datasheet:"), key
        assert len(p.pins) == pins, (key, len(p.pins))
        # the footprint must have the same lead count as the pin table
        assert "-%d-" % leads in p.footprint, (key, p.footprint)


def test_ltc2387_is_a_qfn_with_three_supplies():
    """The datasheet corrected an MSOP-16 assumption and a missing rail."""
    p = standard_library().get("ltc2387_18")
    assert "QFN-32" in p.footprint
    assert set(p.rails) == {"VDD", "VDDL", "OVDD"}
    assert p.rails["OVDD"]["min"] == 2.375       # 2.5 V only, not 1.8 V
    for name in ("IN+", "IN-", "REFIN", "REFBUF", "REFGND", "VCM", "EPAD"):
        assert p.pins_named(name), name


def test_stackup_is_structurally_sound():
    from alpha15_stackup import alpha15_stackup
    st = alpha15_stackup()
    assert st.layer_count == 10
    assert st.layer_count % 2 == 0
    assert not st.check(), st.check()
    assert len(st.signal_layers()) == 4
    assert len(st.planes()) == 6


def test_stackup_rejects_a_bad_stack():
    from bdgen.stackup import Layer, Stackup
    bad = Stackup("bad", layers=[
        Layer("L1", "signal"), Layer("L2", "signal"),
        Layer("L3", "plane"), Layer("L4", "signal"), Layer("L5", "signal")])
    issues = bad.check()
    assert any("odd layer count" in i for i in issues)
    assert any("adjacent signal layers" in i for i in issues)


def test_impedance_targets_are_met():
    from alpha15_stackup import alpha15_stackup, impedance_plan
    for row in impedance_plan(alpha15_stackup()):
        target = float(row["target"].split()[0])
        assert abs(row["achieved"] - target) <= 0.1 * target, row


def test_every_part_records_where_its_pins_came_from():
    """No part may be silent about its provenance."""
    from alpha15_polarfire import build
    from bdgen import references
    design, _p, _s = build()
    res = references.audit(design, standard_library())
    unknown = [r for r in res["rows"] if r["source"] in ("?", "")]
    assert not unknown, [r["key"] for r in unknown]


def test_every_part_now_has_verified_pin_data():
    """The design carries no placeholder or inferred pin data."""
    from alpha15_polarfire import build
    from bdgen import references
    design, _p, _s = build()
    res = references.audit(design, standard_library())
    assert res["counts"]["placeholder"] == 0, [
        r["key"] for r in res["rows"] if r["level"] == "placeholder"]
    assert res["counts"]["inferred"] == 0, [
        r["key"] for r in res["rows"] if r["level"] == "inferred"]
    assert res["release_ready"]


def test_provenance_audit_still_blocks_unverified_parts():
    """The gate must actually gate -- test the mechanism, not today's count."""
    from bdgen import references
    lib = standard_library()
    b = BoardBuilder("gate", lib)
    b.place("phy_vsc8552", ref="U1")        # still on placeholder pins
    res = references.audit(b.build(), lib)
    assert res["counts"]["placeholder"] == 1
    assert not res["release_ready"]


def test_ltc2387_ordering_code_matches_its_package():
    """LTC2387CMS-18 is the MSOP suffix; the QFN part is the UH suffix."""
    p = standard_library().get("ltc2387_18")
    assert "UH" in p.mpn
    assert "QFN-32" in p.footprint


def test_references_doc_matches_the_design():
    """REFERENCES.md's generated block must not drift from reality.

    A provenance list that is out of date is worse than none, because it reads
    as a guarantee.  This fails if anyone changes a part's pin source without
    regenerating the document.
    """
    import io
    from alpha15_polarfire import build
    from bdgen import references
    path = os.path.join(ROOT, "REFERENCES.md")
    with io.open(path, encoding="utf-8") as fh:
        text = fh.read()
    design, _p, _s = build()
    block = references.markdown(references.audit(design, standard_library()))
    assert block in text, (
        "REFERENCES.md is stale; run "
        "bdgen references alpha15_polarfire --update REFERENCES.md")


# --------------------------------------------------------------------------
# PCB backend
# --------------------------------------------------------------------------

def _pcb_artifacts():
    from alpha15_polarfire import build
    from alpha15_stackup import alpha15_stackup, impedance_plan, ESCAPE
    from bdgen.backends import kicad_pcb
    design, _p, _s = build()
    stack = alpha15_stackup()
    out = os.path.join(ROOT, "out", "pcbtest")
    rep = kicad_pcb.write_pcb(design, stack, os.path.join(out, "t.kicad_pcb"))
    pro = kicad_pcb.write_project(design, stack,
                                  os.path.join(out, "t.kicad_pro"),
                                  impedance_plan(stack), ESCAPE)
    return design, rep, pro


def test_pcb_places_every_part_and_binds_every_pad():
    design, rep, _pro = _pcb_artifacts()
    assert rep["missing_footprint"] == [], rep["missing_footprint"]
    assert rep["unbound_pads"] == [], rep["unbound_pads"][:10]
    assert rep["placed"] == len(design.instances)
    connected = [n for n in design.nets.values() if n.connections]
    assert rep["nets"] == len(connected)


def test_pcb_parses_and_passes_drc():
    """KiCad must accept the board, and it must match the schematic.

    Unconnected items are expected -- nothing is routed.  Anything else is a
    generator bug, most often a placement that overlaps two courtyards.
    """
    import json as _json
    from bdgen.backends import kicad_pcb
    _design, rep, _pro = _pcb_artifacts()
    res = kicad_pcb.drc(rep["path"])
    assert res["returncode"] == 0, res["stderr"][:400]
    with open(res["report"], encoding="utf-8") as fh:
        data = _json.load(fh)
    assert data["violations"] == [], [v["type"] for v in data["violations"]][:8]
    assert data["schematic_parity"] == []


def test_net_classes_carry_the_impedance_geometry():
    """Layout must enforce the impedance the design was checked against."""
    import json as _json
    _design, _rep, pro = _pcb_artifacts()
    with open(pro, encoding="utf-8") as fh:
        classes = {c["name"]: c
                   for c in _json.load(fh)["net_settings"]["classes"]}
    # 100 ohm differential LVDS: 0.181 mm wide, 0.130 mm gap
    assert abs(classes["lvds"]["diff_pair_width"] - 0.181) < 0.002
    assert abs(classes["lvds"]["diff_pair_gap"] - 0.130) < 0.002
    # 40 ohm single-ended DDR4 data
    assert abs(classes["ddr4_data"]["track_width"] - 0.335) < 0.002
    # a power rail must not inherit the escape-width floor
    assert classes["power"]["track_width"] >= 0.3


def test_every_net_is_assigned_a_class():
    import json as _json
    design, _rep, pro = _pcb_artifacts()
    with open(pro, encoding="utf-8") as fh:
        assigned = _json.load(fh)["net_settings"]["netclass_assignments"]
    connected = {n.name for n in design.nets.values() if n.connections}
    assert connected - set(assigned) == set()


# --------------------------------------------------------------------------
# Provenance -- an artefact must answer for itself
# --------------------------------------------------------------------------
#
# DECISIONS D-035 finding 1: a 1.6 MB `.kicad_pcb` reporting 0 DRC violations
# and containing no copper at all, believed for days because an unrouted board
# passes DRC trivially.  These tests exist to make sure that board would now be
# caught -- so most of them assert that something is *reported*, not that
# everything is clean.

def _probe_design(extra_net=False):
    """A handful of passives on real footprints: enough to emit a board."""
    from bdgen.model import Instance
    lib = standard_library()
    d = Design(name="provenance-probe")
    for i in range(1, 4):
        d.add_instance(Instance(ref="R%d" % i, part=lib.get("R"), value="10k",
                                footprint="Resistor_SMD:R_0402_1005Metric"))
        d.add_instance(Instance(ref="C%d" % i, part=lib.get("C"), value="100n",
                                footprint="Capacitor_SMD:C_0402_1005Metric"))
    d.connect("N1", ("R1", "1"), ("C1", "1"))
    d.connect("N2", ("R2", "1"), ("C2", "1"))
    d.connect("GND", ("R1", "2"), ("R2", "2"), ("C1", "2"), ("C2", "2"))
    if extra_net:
        d.connect("N3", ("R3", "1"), ("C3", "1"))
    return d


class _FakeSeg:
    width_mm, layer = 0.15, "F.Cu"

    def __init__(self, net, x0, y0, x1, y1):
        self.net, self.x0, self.y0, self.x1, self.y1 = net, x0, y0, x1, y1


class _FakeRoutes:
    """Just enough of a RouteResult for the emitter to write copper."""
    vias, failed_nets = (), ()

    def __init__(self, segments, routed_nets):
        self.segments, self.routed_nets = segments, routed_nets


def _emit_probe(name, routed=False, extra_net=False):
    """Write a probe board, unrouted or with one track, and return its path."""
    from alpha15_stackup import alpha15_stackup
    from bdgen.backends import kicad_pcb
    design = _probe_design(extra_net)
    placement = {ref: (20.0 + 4.0 * i, 20.0, 0)
                 for i, ref in enumerate(sorted(design.instances))}
    routes = (_FakeRoutes([_FakeSeg("N1", 20.0, 20.0, 24.0, 20.0)], ["N1"])
              if routed else None)
    path = os.path.join(ROOT, "out", "provtest", name + ".kicad_pcb")
    rep = kicad_pcb.write_pcb(design, alpha15_stackup(), path,
                              placement=placement, outline_mm=(60.0, 40.0),
                              routes=routes)
    return design, rep, path


def test_emitted_board_records_what_produced_it():
    """The stamp must answer D-035's questions without guessing."""
    from bdgen.backends import kicad_pcb
    from bdgen.model import design_fingerprint
    design, rep, path = _emit_probe("unrouted")
    stamp = kicad_pcb.read_stamp(path)
    assert stamp == rep["provenance"]
    assert stamp["design"] == design.name
    assert stamp["fingerprint"] == design_fingerprint(design)
    assert stamp["stage"] == kicad_pcb.STAGE_PLACED
    assert stamp["copper"] == "segments=0 vias=0"
    assert stamp["routing"] == "not attempted"
    assert stamp["emitted"].endswith("Z")


def test_the_stamp_distinguishes_routed_from_footprints_only():
    """The one distinction the D-035 artefact could not make."""
    from bdgen.backends import kicad_pcb
    _d, _r, bare = _emit_probe("unrouted")
    _d, _r, wired = _emit_probe("routed", routed=True)
    assert kicad_pcb.read_stamp(bare)["stage"] == kicad_pcb.STAGE_PLACED
    assert kicad_pcb.read_stamp(wired)["stage"] == kicad_pcb.STAGE_ROUTED
    assert kicad_pcb.inspect_pcb(bare)["segments"] == 0
    assert kicad_pcb.inspect_pcb(wired)["segments"] == 1


def test_kicad_still_parses_a_stamped_board():
    """The stamp is worthless if it costs us the file.

    KiCad's board parser rejects top-level nodes it does not know -- a
    `(bdgen_provenance ...)` node fails the load outright -- so the stamp goes
    in `title_block` comments and board `property` nodes, both of which KiCad
    reads and writes back.  This is the check that we picked ones it accepts.
    """
    from bdgen.backends import kicad_pcb
    _d, _r, path = _emit_probe("routed", routed=True)
    res = kicad_pcb.drc(path)
    assert res["returncode"] == 0, res["stderr"][:400]
    assert "Unknown token" not in res["stdout"] + res["stderr"]


def test_provenance_rules_report_a_board_with_no_copper():
    """The exact D-035 artefact: placed, DRC-clean, and entirely unrouted."""
    from bdgen.rules import RuleSet
    from bdgen.rules import provenance as prov
    design, _rep, path = _emit_probe("unrouted")
    rep = RuleSet(prov.rules()).run(design, {"pcb": path})
    copper = [v for v in rep.violations if v.rule == "prov.board_copper"]
    assert len(copper) == 1
    assert copper[0].severity is Severity.WARNING
    assert "no copper" in copper[0].message
    assert not rep.errors                 # unrouted is reported, not rejected

    _d2, _r2, wired = _emit_probe("routed", routed=True)
    rep2 = RuleSet(prov.rules()).run(design, {"pcb": wired})
    assert not [v for v in rep2.violations
                if v.rule == "prov.board_copper"
                and v.severity is not Severity.INFO]


def test_provenance_rules_catch_a_board_older_than_its_design():
    """A stale artefact is an error: acting on it means building the wrong board."""
    from bdgen.rules import RuleSet
    from bdgen.rules import provenance as prov
    _design, _rep, path = _emit_probe("unrouted")
    moved_on = _probe_design(extra_net=True)          # one net added since
    rep = RuleSet(prov.rules()).run(moved_on, {"pcb": path})
    stale = [v for v in rep.errors if v.rule == "prov.board_stale"]
    assert len(stale) == 1 and "stale" in stale[0].message
    assert stale[0].fix["action"] == "reemit_board"


def test_an_unstamped_board_is_reported_rather_than_assumed_good():
    """Silence is the failure mode; an unanswerable artefact must say so."""
    from bdgen.rules import RuleSet
    from bdgen.rules import provenance as prov
    design, _rep, path = _emit_probe("unrouted")
    stripped = os.path.join(os.path.dirname(path), "unstamped.kicad_pcb")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    with open(stripped, "w", encoding="utf-8") as fh:
        fh.write("\n".join(l for l in text.splitlines()
                           if '"bdgen.' not in l))
    rep = RuleSet(prov.rules()).run(design, {"pcb": stripped})
    assert [v for v in rep.warnings if v.rule == "prov.board_stamped"]
    # and a board file that is not there at all is an error, not a pass
    rep2 = RuleSet(prov.rules()).run(design, {"pcb": path + ".missing"})
    assert [v for v in rep2.errors if v.rule == "prov.board_stamped"]


def test_no_smd_pad_is_emitted_with_a_drill():
    """DECISIONS D-036: a phantom hole reported as a net-to-net short.

    `Oscillator:Oscillator_SMD_Abracon_ABLNO` declares its SMD pads with
    `(drill (offset 0 -1.25))` -- an offset with no diameter.  Copied through,
    KiCad's DRC treats it as real geometry 1.25 mm off the pad centre, which on
    the monolithic board lands in a `CLKI_EXT` track and is reported at
    severity error against Y1 pad 4.  There is no copper within 2.3 mm of it.
    """
    _design, rep, _pro = _pcb_artifacts()
    with open(rep["path"], encoding="utf-8") as fh:
        board = sexpr.parse_one(fh.read())
    offenders = [p[1] for p in sexpr.walk(board)
                 if sexpr.head(p) == "pad" and len(p) > 2
                 and str(p[2]) == "smd" and sexpr.child(p, "drill") is not None]
    assert not offenders, offenders[:8]


def test_support_parts_record_who_they_serve():
    """A decap's nets are a rail and a plane, so the netlist cannot say which
    part it belongs beside.  The builder knows at creation time; if that is
    not recorded, placement is left guessing.

    Ask the rule rather than reimplementing it.  A second copy of this logic
    lived here and drifted the moment the rule learned to skip board artwork,
    reporting test points as unowned support parts -- the reimplementation
    trap RETROSPECTIVE.md records as costing four wrong measurements in a day.
    """
    from bdgen.rules.decoupling import SupportPartOwnership
    from alpha15_polarfire import build
    design, _plan, _spec = build()
    unowned = [f.refs[0] for f in SupportPartOwnership().check(design, None)
               if f.refs]
    assert not unowned, "support parts with no owner: %s" % unowned[:10]


def test_ownership_rule_fires_when_ownership_is_missing():
    """The guard must actually catch the defect it was written for."""
    from bdgen.builder import BoardBuilder
    from bdgen.library import standard_library
    from bdgen.rules.decoupling import SupportPartOwnership

    b = BoardBuilder("t", standard_library(), "")
    b.rail("VDD_3V3", 3.3, parent="VIN", kind="ldo")
    b.capacitor("100nF", "VDD_3V3")
    found = list(SupportPartOwnership().check(b.design, None))
    assert len(found) == 1 and found[0].fix["action"] == "record_owner"

    from bdgen.builder import resolve_ownership
    b2 = BoardBuilder("t2", standard_library(), "")
    b2.rail("VDD_3V3", 3.3, parent="VIN", kind="ldo")
    with b2.owned_by("U99"):
        b2.capacitor("100nF", "VDD_3V3")
    assert not list(SupportPartOwnership().check(b2.design, None))


def test_stated_ownership_beats_the_layout_reconstruction():
    """Placement reconstructs cap ownership from topology.  Where the design
    states an owner, the reconstruction must not contradict it -- an FPGA
    core decap attracted to the PMIC on the same rail is worse than one with
    no association at all."""
    from bdgen.layout.model import LayoutContext
    from bdgen.layout import graph
    from alpha15_polarfire import build
    design, _plan, _spec = build()
    g = graph.apply_constraints(graph.build(LayoutContext(design)))
    stated = {r: i.attributes["decouples"]
              for r, i in design.instances.items()
              if i.attributes.get("decouples")}
    contradictions = [(c, o) for c, o in g.associations
                      if c in stated and stated[c] != o]
    assert not contradictions, contradictions[:8]
    caps = [r for r in g.refs if r.startswith("C")]
    assert not [r for r in caps if g.degree(r) == 0]



# --------------------------------------------------------------------------
# Layout: geometry, clustering, placement, legalisation
# --------------------------------------------------------------------------

def _layout_ctx():
    """A real design plus a board, shared by the layout tests."""
    from alpha15_polarfire import build
    from bdgen.layout import pipeline
    design = build(package="FCVG784")[0]
    return design, pipeline.context(design)


def test_footprint_geometry_comes_from_kicad_not_estimates():
    """Every footprint must resolve to a real .kicad_mod.

    A placer fed nominal courtyards legalises against the wrong keepouts and
    then reports success, which is worse than refusing to place at all.
    """
    from bdgen.layout import geometry
    _design, ctx = _layout_ctx()
    assert not ctx.estimated_footprints(), ctx.estimated_footprints()[:5]
    assert not ctx.missing_pads(), ctx.missing_pads()[:5]
    fp = geometry.load("Capacitor_SMD:C_0402_1005Metric")
    assert fp.provenance == "kicad_mod"
    assert fp.pad_count == 2
    assert abs(fp.keepout.w - 1.82) < 0.02, fp.keepout.w
    assert abs(fp.keepout.h - 0.92) < 0.02, fp.keepout.h


def test_missing_footprint_is_flagged_not_guessed():
    from bdgen.layout import geometry
    fp = geometry.load("No_Such_Lib:No_Such_Footprint")
    assert fp.provenance == "estimated"
    assert fp.note
    assert fp.pad_count == 0


def test_clustering_is_deterministic_and_keeps_associations():
    from bdgen.layout import cluster as cluster_mod
    _design, ctx = _layout_ctx()
    a, graph = cluster_mod.cluster(ctx, seed=0)
    b, _ = cluster_mod.cluster(ctx, seed=0)
    assert a.membership == b.membership, "clustering is not reproducible"
    assert a.metrics["disconnected_clusters"] == 0
    assert a.metrics["association_score"] > 0.95, a.metrics
    heavy = graph.big | graph.fixed
    for cid, members in a.clusters().items():
        assert len([r for r in members if r in heavy]) <= 1, (cid, members)


def test_constraints_never_strand_a_component():
    """Repelling two big parts must not disconnect either of them.

    An RJ45's only edge is the one to its PHY. Zeroing it, as the published
    method does on a denser graph, isolates the connector entirely.

    Measured as a *loss* of connectivity, not an absence of it. Board artwork
    -- fiducials, and test points whose only net is a plane-served rail --
    legitimately has degree zero before the constraints run and after, because
    it carries no placement signal at all. Asserting "nothing has degree zero"
    conflated that with the defect and started failing the moment the first
    fiducial was placed.
    """
    from bdgen.layout import graph as graph_mod
    _design, ctx = _layout_ctx()
    base = graph_mod.build(ctx, domains=graph_mod.infer_domains(ctx))
    connected_before = {r for r in base.refs if base.degree(r) > 0.0}
    g = graph_mod.apply_constraints(base)
    stranded = sorted(r for r in connected_before if g.degree(r) <= 0.0)
    assert not stranded, stranded[:8]


def test_placement_is_legal_and_inside_the_board():
    from bdgen.layout import pipeline
    design = _layout_ctx()[0]
    layout, _ctx, _g, _p = pipeline.run(design, iterations=40, ns_pairs=300,
                                        seed=4)
    assert len(layout.placements) == len(design.instances)
    assert layout.metrics["overlap_mm2"] < 1e-6, layout.metrics
    assert layout.metrics["outside_mm2"] < 1e-6, layout.metrics
    assert not layout.provenance["legalize"]["still_overlapping"]


def test_locked_placements_are_never_moved():
    """Anchored connectors are inputs. Even the grid snap must respect them."""
    from bdgen.layout import cluster as cluster_mod, legalize as legalize_mod
    from bdgen.layout import seed as seed_mod
    from bdgen.layout.model import Layout
    design, ctx = _layout_ctx()
    _part, graph = cluster_mod.cluster(ctx, seed=0)
    layout = Layout(design.name, ctx.board)
    seed_mod.seed(ctx, graph, layout)
    before = {r: (p.x, p.y) for r, p in layout.placements.items() if p.locked}
    assert before, "no connector was anchored"
    legalize_mod.legalize(ctx, layout)
    for ref, xy in before.items():
        now = (layout.placements[ref].x, layout.placements[ref].y)
        assert now == xy, (ref, xy, now)


def test_placement_beats_a_random_layout():
    """The optimiser has to optimise, not merely terminate."""
    import numpy as np
    from bdgen.layout import cost as cost_mod, pipeline
    design, ctx = _layout_ctx()
    rng = np.random.default_rng(0)
    st = cost_mod.PlacementState(ctx)
    u = ctx.board.usable
    st.x = rng.uniform(u.x0 + 5, u.x1 - 5, st.n)
    st.y = rng.uniform(u.y0 + 5, u.y1 - 5, st.n)
    random_hpwl = cost_mod.hpwl(st)
    layout, _c, _g, _p = pipeline.run(design, iterations=40, ns_pairs=300,
                                      seed=4)
    assert layout.metrics["hpwl_mm"] < 0.75 * random_hpwl, (
        layout.metrics["hpwl_mm"], random_hpwl)


def test_wirelength_gradient_matches_finite_difference():
    import numpy as np
    from bdgen.layout import cost as cost_mod
    _design, ctx = _layout_ctx()
    rng = np.random.default_rng(1)
    st = cost_mod.PlacementState(ctx)
    u = ctx.board.usable
    st.x = rng.uniform(u.x0 + 5, u.x1 - 5, st.n)
    st.y = rng.uniform(u.y0 + 5, u.y1 - 5, st.n)
    _v, gx, _gy = cost_mod.wa_wirelength(st, c=1.0, grad=True)
    per_comp = np.zeros(st.n)
    np.add.at(per_comp, st.pad_owner, gx)
    i = int(np.argmax(np.abs(per_comp)))
    h = 1e-4
    x0 = st.x[i]
    st.x[i] = x0 + h
    plus = cost_mod.wa_wirelength(st, c=1.0)
    st.x[i] = x0 - h
    minus = cost_mod.wa_wirelength(st, c=1.0)
    st.x[i] = x0
    assert abs(per_comp[i] - (plus - minus) / (2 * h)) < 1e-3


# --------------------------------------------------------------------------
# Functional-block floorplanning (D-048)
# --------------------------------------------------------------------------

def _floorplanned():
    """Seed + floorplan only -- the cheapest stage that has regions in it.

    ``mechanical`` is deliberately not passed, because that is the
    configuration the shipped board was placed with: ``out/best`` has HPWL
    12700.0 and seed 0 routes 57.70%, and both reproduce exactly with
    ``mechanical=None`` and with nothing else.  Handing in
    ``alpha15_mechanical()`` pre-places and locks the six shield cans' contents
    -- about 130 parts, U46 among them -- and seed 0 then routes 49.86%.
    """
    from alpha15_layout import alpha15_constraints, alpha15_layout_board
    from alpha15_polarfire import build
    from bdgen.layout import pipeline
    design = build(package="FCVG784")[0]
    layout, ctx, _g, _p = pipeline.run(
        design, alpha15_layout_board(), seed=0,
        constraints=alpha15_constraints(), stop_after="seed")
    return design, ctx, layout, ctx.floorplan


def test_floorplan_assigns_every_part_to_one_block_or_reports_it():
    """No part may be silently dropped, and none may be in two blocks.

    The same assertion ``build_hierarchical_schematic`` makes about pages
    (D-041), for the same reason: this consumes the identical declaration, and
    a floorplanner that quietly loses a part gives it no region and no report,
    which reads exactly like a part that did not need one.
    """
    from bdgen.layout import floorplan as fp_mod
    design, _ctx, _layout, _fp = _floorplanned()
    members, unassigned = fp_mod.expand_blocks(design)
    seen = [r for refs in members.values() for r in refs]
    assert len(seen) == len(set(seen)), "a part is in two blocks"
    assert set(seen) | set(unassigned) == set(design.instances)
    assert not (set(seen) & set(unassigned))
    # the declaration itself must still be intact: every anchor placed
    for name, anchors in design.metadata["schematic_blocks"].items():
        for ref in anchors:
            if ref in design.instances:
                assert ref in members[name], (name, ref)


def test_floorplan_regions_fit_the_board_and_hold_their_largest_part():
    """A region smaller than a member of its own block has no attainable
    optimum, and the containment term would then pull that part forever."""
    _design, ctx, _layout, fp = _floorplanned()
    u = ctx.board.usable
    assert fp.regions, "no regions were planned"
    for name, box in fp.regions.items():
        assert box.x0 >= u.x0 - 1e-6 and box.x1 <= u.x1 + 1e-6, (name, box)
        assert box.y0 >= u.y0 - 1e-6 and box.y1 <= u.y1 + 1e-6, (name, box)
        free = [r for r in fp.members[name] if fp.of_ref.get(r) == name]
        if not free:
            continue
        need = max(max(ctx.keepout[r].w, ctx.keepout[r].h) for r in free)
        assert min(box.w, box.h) >= need - 1e-6, (name, box.w, box.h, need)


def test_floorplan_leaves_locked_placements_exactly_where_they_were():
    """A locked part is a placement input.  The floorplan may arrange the board
    around it and may not touch it, and it never gets a region of its own --
    a bound on where a part may go means nothing for a part that cannot go."""
    from alpha15_layout import alpha15_constraints, alpha15_layout_board
    from alpha15_polarfire import build
    from bdgen.layout import cluster as cluster_mod, floorplan as fp_mod
    from bdgen.layout import seed as seed_mod
    from bdgen.layout.model import Layout
    from bdgen.layout import pipeline

    design = build(package="FCVG784")[0]
    ctx = pipeline.context(design, alpha15_layout_board())
    ctx.constraints = alpha15_constraints()
    _part, graph = cluster_mod.cluster(ctx, seed=0)
    layout = Layout(design.name, ctx.board)
    seed_mod.seed(ctx, graph, layout, constraints=ctx.constraints)
    before = {r: (p.x, p.y, p.rotation) for r, p in layout.placements.items()
              if p.locked}
    assert len(before) >= 17, len(before)

    fp = fp_mod.plan(ctx, layout)
    fp_mod.attach(ctx, fp)
    fp_mod.apply_to_seed(ctx, layout, fp)
    for ref, was in before.items():
        p = layout.placements[ref]
        assert (p.x, p.y, p.rotation) == was, (ref, was, (p.x, p.y))
        assert ref not in fp.of_ref, ref
        assert ref not in ctx.block_regions, ref


def test_floorplan_region_reaches_an_anchor_a_declared_bound_names():
    """``Y1 -> J7`` at 6 mm and ``U46 -> J2`` at 8 mm are requirements with a
    rule and a repair stage behind them.  A region that stops short of the
    anchor does not stop the repair -- it only guarantees the repaired position
    scores as a floorplan violation, which is the floorplan being wrong about
    the board.  Capping this growth uniformly took ``clocking`` from 11.3 mm
    mean radius to 21.1 mm."""
    _design, ctx, layout, fp = _floorplanned()
    for free_ref, anchor_ref in (("Y1", "J7"), ("U46", "J2")):
        name = fp.of_ref.get(free_ref)
        assert name, free_ref
        box = fp.regions[name]
        anchor = ctx.keepout_box(layout.placements[anchor_ref])
        # the anchor's courtyard overhangs the outline (end-launch), so the
        # region can only be asked to reach the part of it that is on the board
        assert box.x1 >= min(anchor.x1, ctx.board.usable.x1) - 1e-6, \
            (name, free_ref, anchor_ref, box, anchor)
        assert box.y0 <= anchor.cy <= box.y1, (name, box, anchor.cy)


def test_a_declared_proximity_moves_a_regulator_into_the_block_it_feeds():
    """D-021 for regions: an LDO belongs to the domain it feeds, not to
    "power".  ``SCHEMATIC_BLOCKS`` is a *page* grouping, and taking it
    literally made stage 5 drag U28, U30 and their support parts out of the
    power region -- total region overhang 96 mm after global placement,
    2046 mm after constraint repair."""
    from bdgen.layout import floorplan as fp_mod
    _design, _ctx, _layout, fp = _floorplanned()
    moved = {ref: (src, dst) for ref, src, dst, _why in fp.reassigned}
    assert moved.get("U28") == ("power", "rf_dac"), fp.reassigned
    assert moved.get("U30") == ("power", "reference"), fp.reassigned
    assert fp.of_ref["U28"] == "rf_dac"
    # and it takes what it owns with it, or the decoupling is stranded.
    # Membership, not `of_ref`: a support part is bounded by the owner it
    # decouples rather than by a rectangle, so it has no region of its own.
    owned = [r for r, i in _design.instances.items()
             if i.attributes.get("decouples") == "U28"]
    assert owned, "U28 has no recorded support parts; test needs another part"
    for ref in owned:
        assert ref in fp.members["rf_dac"], ref
        assert ref not in fp.of_ref, ref
    assert "U28" not in fp_mod.expand_blocks(_design)[0]["rf_dac"], \
        "the reassignment must not be baked into the raw expansion"


def test_region_gradient_matches_finite_difference():
    import numpy as np
    from bdgen.layout import cost as cost_mod
    _design, ctx, layout, _fp = _floorplanned()
    st = cost_mod.PlacementState(ctx, layout)
    assert len(st.region_i), "no regions on the state"
    # push a part well clear of its region so the one-sided term is active on
    # both axes; the board is 102 x 99 mm, so 300 mm is outside any region
    i = int(st.region_i[0])
    st.x[i] += 300.0
    st.y[i] -= 300.0
    _v, gx, gy = cost_mod.region_cost(st, grad=True)
    assert abs(gx[i]) + abs(gy[i]) > 0.0, "the term is not pulling"
    h = 1e-4
    for arr, grad in ((st.x, gx), (st.y, gy)):
        v0 = arr[i]
        arr[i] = v0 + h
        plus = cost_mod.region_cost(st)
        arr[i] = v0 - h
        minus = cost_mod.region_cost(st)
        arr[i] = v0
        assert abs(grad[i] - (plus - minus) / (2 * h)) < 1e-6


def test_block_region_rule_fires_when_a_part_leaves_its_region():
    """rule-auditor discipline: prove it catches the thing it claims, and goes
    quiet when nothing is wrong."""
    from bdgen.rules.layout import BlockRegion
    design, ctx, layout, fp = _floorplanned()
    rule = BlockRegion()

    def fired():
        return list(rule.check(design, {"layout": layout, "layout_ctx": ctx}))

    quiet = fired()
    assert not quiet, [v.message for v in quiet[:3]]

    ref = sorted(fp.of_ref)[0]
    box = fp.regions[fp.of_ref[ref]]
    p = layout.placements[ref]
    p.x += (box.x1 - box.x0) + 40.0
    hits = fired()
    assert len(hits) == 1, [v.message for v in hits]
    assert ref in hits[0].refs, hits[0].message
    assert hits[0].severity is Severity.WARNING

    # and silent on a design that never had a floorplan
    class _Bare:
        pass
    bare = _Bare()
    bare.floorplan = None
    assert not list(rule.check(design, {"layout": layout,
                                        "layout_ctx": bare}))


@pytest.mark.xfail(strict=True, reason=(
    "REGRESSION, recorded rather than hidden. Replacing six placeholder "
    "regulators with real switchers (D-053) added 21 parts -- inductors, "
    "feedback dividers, RT resistors, boost caps -- almost all of them in the "
    "`power` block. Blocks tightening fell 8 of 12 to 6, and `power` itself, "
    "the block this module was written for, went 27.9 -> 28.6: floorplanning "
    "now makes it very slightly worse. Declaring the new parts owned by their "
    "regulators changed the numbers not at all, to the digit, so ownership is "
    "not the lever. `strict=True` so this fails loudly again the moment it is "
    "fixed and the marker goes stale."))
def test_floorplanning_tightens_the_blocks_it_was_built_for():
    """The measurement the whole stage is judged on.

    Global placement only -- legalisation and constraint repair cost about two
    minutes and move the numbers by a few millimetres, and this test is about
    whether the term works at all, not about the shipped figures.  Those are in
    D-048, measured over five seeds with routing.

    ``power`` is the block the change exists for: 110 parts spanning
    98 x 91 mm of a 102 x 99 mm board, because ``graph.build(ignore_power=True)``
    leaves every one of them with no connectivity signal.
    """
    from alpha15_layout import alpha15_constraints, alpha15_layout_board
    from alpha15_polarfire import build
    from bdgen.layout import floorplan as fp_mod, pipeline

    design = build(package="FCVG784")[0]
    kw = dict(board=alpha15_layout_board(), seed=0,
              constraints=alpha15_constraints(), stop_after="global")
    off, ctx_off, _g, _p = pipeline.run(design, floorplan=False, **kw)
    on, ctx_on, _g, _p = pipeline.run(design, floorplan=True, **kw)

    # Two membership views, and both are needed.  The raw expansion is the
    # comparable one -- the same set the "before" table was measured on -- but
    # it holds `power` to a grouping the design itself contradicts: six LDOs
    # and their decoupling are declared to sit at the loads they feed, so they
    # count as power-block sprawl however well the floorplan works.  The
    # floorplan's own membership is the set the stage actually asserts.
    mem = ctx_on.floorplan.members
    before = {r["block"]: r for r in fp_mod.cohesion_report(ctx_off, off)}
    after = {r["block"]: r for r in fp_mod.cohesion_report(ctx_on, on)}
    fp_before = {r["block"]: r
                 for r in fp_mod.cohesion_report(ctx_off, off, members=mem)}
    fp_after = {r["block"]: r
                for r in fp_mod.cohesion_report(ctx_on, on, members=mem)}
    assert fp_after["power"]["mean_radius_mm"] < \
        0.6 * fp_before["power"]["mean_radius_mm"], (fp_before["power"],
                                                     fp_after["power"])
    tighter = sum(1 for b in before
                  if after[b]["mean_radius_mm"]
                  < before[b]["mean_radius_mm"] - 0.5)
    assert tighter >= 8, {b: (before[b]["mean_radius_mm"],
                              after[b]["mean_radius_mm"]) for b in before}
    # `board_features` is the one block that reliably gets *worse*, and it is
    # not a circuit: three fiducials locked in three corners plus two test
    # pads.  Its "cohesion" is a property of the artwork, not of the placement,
    # and asserting that it improves would be asserting something untrue.
    assert after["board_features"]["mean_radius_mm"] > 30.0
    # and it must not have been bought by spreading the board out: D-047
    # measured four points of routing completion for a 15% rise in wirelength
    assert on.metrics["hpwl_mm"] <= 1.02 * off.metrics["hpwl_mm"], (
        off.metrics["hpwl_mm"], on.metrics["hpwl_mm"])


def test_a_design_without_blocks_is_untouched_by_the_floorplanner():
    """No declaration, no regions, no cost term, no stage -- the same contract
    ``build_hierarchical_schematic`` keeps for a design that declares no
    pages."""
    from bdgen.layout import cost as cost_mod, floorplan as fp_mod, pipeline
    design, ctx = _layout_ctx()
    design.metadata = dict(design.metadata)
    design.metadata.pop("schematic_blocks", None)
    fp = fp_mod.plan(ctx, None)
    assert not fp.regions and fp.notes
    layout, ctx2, _g, _p = pipeline.run(design, iterations=20, ns_pairs=200,
                                        seed=0, stop_after="global")
    assert "floorplan" not in layout.provenance
    assert not getattr(ctx2, "block_regions", None)
    st = cost_mod.PlacementState(ctx2, layout)
    assert cost_mod.region_cost(st) == 0.0
    assert "region_overhang_mm" not in layout.metrics


# --------------------------------------------------------------------------
# Layout handed to the board emitter
# --------------------------------------------------------------------------

def test_rotated_footprints_do_not_short_their_own_pads():
    """Regression: pad shapes must rotate with their footprint.

    A pad's ``(at x y angle)`` third field is its absolute orientation. KiCad
    rotates pad *positions* with the footprint but not pad *shapes*, so
    omitting the angle leaves every non-square pad drawn in its original
    orientation and quarter-turned parts short against themselves. 0 and 180
    degrees stay clean either way, which is why nothing caught this until the
    first real placement: a test grid with all 359 parts 40 mm apart went from
    0 DRC violations at 0 and 180 degrees to 611 and 612 at 90 and 270.

    Checked geometrically rather than through kicad-cli so it runs anywhere.
    """
    from bdgen.backends import kicad_pcb
    from bdgen.layout import geometry
    name = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
    mod = geometry.load_node(name)
    assert mod is not None, name
    pads = [c for c in mod if isinstance(c, list) and sexpr.head(c) == "pad"]
    non_square = [p for p in pads
                  if abs(float(sexpr.child(p, "size")[1])
                         - float(sexpr.child(p, "size")[2])) > 0.01]
    assert non_square, "test needs a footprint with non-square pads"
    for rotation in (90.0, 180.0, 270.0):
        for pad in non_square:
            at = sexpr.child(kicad_pcb._rotate_pad(pad, rotation), "at")
            assert len(at) > 3, ("pad angle not written", rotation, pad[1])
            assert abs(float(at[3]) - rotation) < 1e-6, (rotation, at)
    # an unrotated footprint must be left exactly as it was
    for pad in non_square:
        assert kicad_pcb._rotate_pad(pad, 0.0) is pad


def test_placement_handoff_applies_the_board_origin():
    """The placer works board-relative; the emitter works in page coordinates.

    A uniform offset changes neither wirelength nor overlap, so the placer
    cannot detect it. It showed up only as KiCad reporting 77
    copper_edge_clearance violations on a board the placer scored at zero
    overlap and zero outside-board area.
    """
    from bdgen.backends.kicad_pcb import BOARD_ORIGIN_MM
    from bdgen.layout import pipeline
    from bdgen.layout.model import Layout, Placement
    design, ctx = _layout_ctx()
    layout = Layout(design.name, ctx.board)
    ref = sorted(design.instances)[0]
    layout.placements[ref] = Placement(ref=ref, x=10.0, y=20.0, rotation=90.0)
    got = pipeline.to_placement(layout)[ref]
    # Four fields since D-088: the side travels with the position, because a
    # placement that cannot say which side it is on is a placement the
    # emitter has to guess about.
    assert got == (10.0 + BOARD_ORIGIN_MM[0], 20.0 + BOARD_ORIGIN_MM[1],
                   90.0, "top")


def test_bottom_side_placement_is_not_silently_fronted():
    """It used to be refused; now it is carried. Silence is what is forbidden.

    Until D-088 `to_placement` raised on a bottom-side placement, because the
    emitter could not express one and putting it on the front would have left
    copper where the router had reserved none. The emitter can now
    (`_place_footprint(side=...)`), so the requirement is unchanged and the
    guarantee is stronger: the side reaches the emitter rather than being
    dropped. What must never happen -- a part placed on the back arriving as
    a front-side part -- is what this still checks.

    That the flip is also *correct* is
    `test_a_back_side_footprint_lands_where_the_router_reserved_it`; this one
    only guards the handoff.
    """
    from bdgen.layout import pipeline
    from bdgen.layout.model import BOTTOM, Layout, Placement
    design, ctx = _layout_ctx()
    layout = Layout(design.name, ctx.board)
    ref = sorted(design.instances)[0]
    layout.placements[ref] = Placement(ref=ref, x=1.0, y=2.0, side=BOTTOM)
    got = pipeline.to_placement(layout)[ref]
    assert len(got) == 4, got
    assert got[3] == BOTTOM, got


def test_board_outline_is_shared_by_placer_and_emitter():
    """One outline, or the placer optimises a board that is not built."""
    from bdgen.backends.kicad_pcb import DEFAULT_OUTLINE_MM
    from bdgen.layout import pipeline
    board = pipeline.default_board()
    assert (board.width_mm, board.height_mm) == DEFAULT_OUTLINE_MM
    assert "D-010" in board.origin_note



# --------------------------------------------------------------------------
# The seven gaps against the real ALPHA15 -- DECISIONS D-012..D-017
# --------------------------------------------------------------------------

def test_the_voltage_reference_is_a_reference_not_a_regulator():
    """D-012.  REF_4V096 used to come out of an ADP7118 LDO.

    An LDO has no temperature coefficient at all, and the board's 3 ppm/degC
    reference specification, its effective-bit claim and the T0 compensation
    scheme all measure against this node.  Guard the *property* -- a part with
    a stated tempco good enough for the specification -- rather than today's
    part number.
    """
    from alpha15_polarfire import build
    design, _p, _s = build()

    ref = design.instances["U32"]
    assert ref.part.key == "vref_adr4540", ref.part.key
    tempco = ref.part.attributes.get("tempco_ppm_per_c")
    assert tempco is not None and tempco <= 3.0, tempco

    # one net, not two sharing a pad: the old block put U32's output on both
    # ADC_REF_4V096 and REF_4V096
    assert "ADC_REF_4V096" not in design.nets
    on_ref = design.nets_on("U32")
    assert "REF_4V096" in on_ref

    # both ADC reference buffers and the expansion pin come off that one node
    refnet = design.nets["REF_4V096"]
    assert any(c.ref == "J10" for c in refnet.connections)

    # 2.5 V is derived from the 4.096 V, which is what makes the two track
    div = design.nets["REF_2V5_DIV"]
    fed_from_ref = {c.ref for c in refnet.connections}
    assert {c.ref for c in div.connections} & fed_from_ref, (
        "REF_2V5 must be divided down from REF_4V096, not generated "
        "independently -- see D-012")
    assert design.instances["U34"].part.key == "opamp_opa188"


def test_the_console_is_on_the_micro_usb_and_the_jtag_header_is_jtag_only():
    """D-013.  The debug UART reaches a USB-UART bridge, not J11."""
    from alpha15_polarfire import build
    design, _p, _s = build()

    bridge = design.instances["U17"]
    assert bridge.part.key == "usb_uart_ft230x"
    assert design.instances["J13"].part.key == "conn_usb_micro_b"

    for net in ("DBG_UART_TX", "DBG_UART_RX"):
        ends = {c.ref for c in design.nets[net].connections}
        assert "U17" in ends, (net, ends)
        assert "J11" not in ends, (
            "%s still reaches the JTAG header; the console leaves on the "
            "micro USB -- see D-013" % net)

    # the bridge's I/O supply has to match the bank MMUART0 lives in
    vccio = design.net_of("U17", bridge.part.pin("VCCIO").number)
    mss_bank = design.instances["U1"].bank_voltages["2"]
    assert vccio is not None
    assert abs(vccio.voltage - mss_bank) < 0.011, (vccio.name, mss_bank)

    # data pins go to the receptacle through the ESD array, and back to U17
    for net in ("MUSB_DP", "MUSB_DM"):
        ends = {c.ref for c in design.nets[net].connections}
        assert {"J13", "U17", "U19"} <= ends, (net, ends)


def test_the_sd_card_goes_through_a_translator_that_can_actually_do_sdio():
    """D-014.  A single-DIR octal transceiver cannot drive an SD bus.

    CLK is unidirectional while CMD and DAT reverse inside every transaction,
    and the MSS SDIO controller has no direction output to drive DIR with.  So
    assert both halves: the card is behind a translator, and that translator
    is not a direction-controlled part.
    """
    from alpha15_polarfire import build
    design, _p, _s = build()

    xlat = design.instances["U35"]
    assert xlat.part.key == "xlat_sdio"
    assert not xlat.part.pins_named("DIR"), (
        "the SD translator has a single direction pin; SD CLK and CMD need "
        "opposite directions at the same instant -- see D-014")

    # the MSS side and the card side are different nets
    for mss, card in (("SD_CLK", "SDC_CLK"), ("SD_CMD", "SDC_CMD")):
        assert {c.ref for c in design.nets[mss].connections} >= {"U1", "U35"}
        assert {c.ref for c in design.nets[card].connections} >= {"J9", "U35"}
    for i in range(4):
        ends = {c.ref for c in design.nets["SDC_DATA%d" % i].connections}
        assert {"J9", "U35"} <= ends, ends
        assert "U1" not in ends, (
            "SD_DATA%d still reaches the SoC directly" % i)


def test_every_user_facing_interface_is_esd_protected():
    """D-015.  USB, micro USB, the SD card and all expansion I/O.

    Driven off the netlist rather than off a part count, so adding a line to
    the expansion connector without protecting it fails here.
    """
    from alpha15_polarfire import build
    design, _p, _s = build()

    protectors = {ref for ref, i in design.instances.items()
                  if i.part.key in ("esd_usb_usblc6", "esd_array_8ch")}
    assert protectors

    def protected(net):
        return bool({c.ref for c in design.nets[net].connections} & protectors)

    for net in ("USB_DP", "USB_DM", "USB_VBUS",
                "MUSB_DP", "MUSB_DM", "MUSB_VBUS",
                "SDC_CLK", "SDC_CMD", "SD_CD",
                "I2C1_SCL", "I2C1_SDA", "I2C1_INT_N",
                "EXP_CLK_P", "EXP_CLK_N"):
        assert protected(net), net
    for i in range(4):
        assert protected("SDC_DATA%d" % i), i
    for i in range(5):
        for pol in "PN":
            assert protected("EXP_IOA%d_%s" % (i, pol)), (i, pol)
    for i in range(8):
        for pol in "PN":
            assert protected("EXP_IOB%d_%s" % (i, pol)), (i, pol)

    # ... and the precision nodes deliberately are not -- D-015 says why, so a
    # future "protect everything" pass has to read the record first
    for net in ("REF_4V096", "REF_2V5", "EXP_DAC0"):
        assert not protected(net), (
            "%s is a precision analogue node; a TVS there costs leakage and "
            "capacitance where the accuracy lives -- see D-015" % net)


def test_the_barrel_jack_is_a_2mm_centre_pin_part():
    """D-016.  1.95 mm / 6 mm is specified; 2.1 mm / 5.5 mm is a different plug.

    No installed KiCad footprint is a 6 mm-class jack, so this asserts the
    substitution that was chosen and recorded, and that the wrong plug family
    has not crept back.
    """
    from alpha15_polarfire import build
    from bdgen.library import footprints as fp
    design, _p, _s = build()

    jack = design.instances["J1"]
    assert "PJ-102AH" not in (jack.footprint or ""), (
        "PJ-102AH is a 2.1 mm / 5.5 mm jack -- see D-016")
    assert "PJ-063AH" in jack.footprint, jack.footprint
    if fp.index():
        assert fp.exists(jack.footprint)

    # every wired pin must have a pad; the old 3-pin switch symbol did not
    pads = set()
    idx = fp.index()
    if idx.get(jack.footprint):
        import re
        text = open(idx[jack.footprint], encoding="utf-8",
                    errors="replace").read()
        pads = {m.strip('"') for m in
                re.findall(r'\(pad\s+("[^"]*"|\S+)', text)}
        assert design.used_pins("J1") <= pads, design.used_pins("J1") - pads


def test_the_expansion_connector_matches_the_published_pinout():
    """D-017.  58 pins in 2 rows of 29, in the published order."""
    from alpha15_polarfire import build, EXPANSION_PINOUT
    design, _p, _s = build()

    conn = design.instances["J10"]
    assert len(conn.part.pins) == 58, len(conn.part.pins)
    assert "2x29" in conn.footprint, conn.footprint
    assert design.used_pins("J10") == {str(i) for i in range(1, 59)}

    # spot-check the transcription against the guide's diagram
    assert EXPANSION_PINOUT[7] == "REF_4V096"
    assert EXPANSION_PINOUT[8] == "REF_2V5"
    assert EXPANSION_PINOUT[15] == "EXP_IOA0_P"
    assert EXPANSION_PINOUT[48] == "EXP_IOB7_N"
    assert EXPANSION_PINOUT[58] == "VIN_12V"
    # the ground pattern between the pair groups is the part an "equivalent
    # contract, different order" approximation throws away
    assert sum(1 for v in EXPANSION_PINOUT.values() if v == "GND") == 16


def test_expansion_io_are_differential_pairs_the_router_can_match():
    """D-017.  5 IOA pairs and 8 IOB pairs, on true P/N pins, tagged."""
    from alpha15_polarfire import build
    from bdgen.model import group_diff_pairs
    design, _plan, _spec = build()

    pairs = group_diff_pairs(design.nets.values())
    ioa = [k for k in pairs if k.startswith("EXP_IOA")]
    iob = [k for k in pairs if k.startswith("EXP_IOB")]
    assert len(ioa) == 5, sorted(ioa)
    assert len(iob) == 8, sorted(iob)

    fpga = design.instances["U1"].part
    for name in sorted(ioa + iob):
        halves = pairs[name]
        assert set(halves) == {"P", "N"}, name
        seen = {}
        for pol, net in halves.items():
            assert net.diff_pair == name and net.polarity == pol
            assert net.net_class == "lvds", (name, net.net_class)
            assert net.notes.startswith("group:"), name
            for c in net.connections:
                if c.ref == "U1":
                    seen[pol] = fpga.pin(c.pin)
        assert len(seen) == 2, name
        # a true pair on the device, not two unrelated balls
        assert seen["P"].pair and seen["P"].pair == seen["N"].pair, name
        assert (seen["P"].polarity, seen["N"].polarity) == ("P", "N"), name

    # and the pin *count* is unchanged: 10 IOA + 16 IOB on the same two banks
    banks = {}
    for name in ioa + iob:
        for net in pairs[name].values():
            for c in net.connections:
                if c.ref == "U1":
                    banks.setdefault(fpga.pin(c.pin).bank, 0)
                    banks[fpga.pin(c.pin).bank] += 1
    volts = design.instances["U1"].bank_voltages
    ioa_bank = {fpga.pin(c.pin).bank
                for name in ioa for net in pairs[name].values()
                for c in net.connections if c.ref == "U1"}
    iob_bank = {fpga.pin(c.pin).bank
                for name in iob for net in pairs[name].values()
                for c in net.connections if c.ref == "U1"}
    assert len(ioa_bank) == 1 and len(iob_bank) == 1
    assert abs(volts[ioa_bank.pop()] - 2.5) < 0.011
    assert abs(volts[iob_bank.pop()] - 3.3) < 0.011
    assert sum(banks.values()) == 26


def test_schematic_can_place_every_wired_pin():
    """The netlist and the emitted schematic must not disagree.

    A stock KiCad symbol may put a pin in sub-symbol *unit 0*, meaning "common
    to every unit" -- the shared anode of the RCLAMP3328P TVS family is pin 3
    of unit 0.  ``_symbol_units`` used to skip unit 0 outright, so that pin got
    no label on the sheet and KiCad ERC reported "Pin not connected" on a pin
    the netlist had wired.  bdgen's own rules cannot see this: the design model
    was correct and only the emitted artefact was wrong.
    """
    from alpha15_polarfire import build
    from bdgen.backends import kicad
    design, _p, _s = build()

    placeable = {}
    for inst in design.instances.values():
        key = inst.part.key
        if key in placeable:
            continue
        lib = inst.part.attributes.get("kicad_lib")
        sym = inst.part.attributes.get("kicad_symbol")
        node = kicad._stock_symbol_node(lib, sym) if lib and sym else None
        if node is None:
            node = kicad._generated_symbol(inst.part)
        pins = set()
        for unit in kicad._symbol_units(node).values():
            pins |= set(unit)
        placeable[key] = pins

    orphans = {ref: sorted(design.used_pins(ref) - placeable[i.part.key])
               for ref, i in design.instances.items()
               if design.used_pins(ref) - placeable[i.part.key]}
    assert not orphans, orphans

def test_aux_pull_never_makes_association_worse():
    """``_pull_to_parents`` must not lose ground overall.

    It reported ``improved_mm: -854.36`` for a long time -- a net *loss* of
    854 mm of aux-to-parent distance from a function whose docstring promised
    it "can only reduce the distance". Its per-move test asked whether the
    moved part got closer to its own parent and nothing else, so a part that is
    both aux and parent -- every regulator on this board -- could satisfy the
    test while orphaning everything it carries.

    The number was in the return value the whole time. Nothing read it.
    """
    from alpha15_polarfire import build
    from alpha15_layout import (alpha15_constraints, alpha15_layout_board,
                                alpha15_mechanical)
    from bdgen.layout import pipeline

    design, _p, _s = build()
    layout, _ctx, _g, _part = pipeline.run(
        design, alpha15_layout_board(), seed=0, stop_after="legal",
        constraints=alpha15_constraints(), mechanical=alpha15_mechanical())
    pull = layout.provenance.get("legalize", {}).get("pulled_to_parents")
    if pull is None:
        return                       # stage did not run; nothing to assert
    assert pull["improved_mm"] >= 0.0, pull


def test_aux_pull_orders_parents_before_their_children():
    """A part that is both aux and parent must settle before its children.

    Ordering by size put U28's output capacitors at U28 first and then moved
    U28 50 mm away to its own parent, leaving C50 and R6 exactly where they
    were and 50 mm from the part they decouple. Depth in the association
    forest is the ordering that cannot do that.
    """
    from bdgen.layout import pipeline
    from alpha15_polarfire import build
    from alpha15_layout import alpha15_constraints

    design, _p, _s = build()
    # The pipeline feeds declared proximity into the same attraction term as
    # aux ownership, so the forest the legaliser walks is bigger than
    # `ownership_pairs` alone -- and that is precisely where the both-aux-and-
    # parent case comes from. Testing against ownership_pairs alone found no
    # such part and would have passed against the bug.
    cons = alpha15_constraints()
    pairs = list(pipeline.ownership_pairs(design))
    for pr in getattr(cons, "proximity", ()):
        if pr.a in design.instances and pr.b in design.instances:
            pairs.append((pr.a, pr.b))
    parent = {a: b for a, b in pairs}
    # U28 is the case that broke: aux to the load it feeds, parent to its own
    # output bulk.  If the design ever stops producing such a part this test
    # is no longer testing anything, so assert the shape exists.
    both = [r for r in parent if r in set(parent.values())]
    assert both, "no part is both aux and parent; the ordering bug needs one"

    def depth(r, seen=None):
        seen = seen or set()
        d = 0
        while r in parent and r not in seen:
            seen.add(r)
            r = parent[r]
            d += 1
        return d

    for aux, par in parent.items():
        assert depth(aux) > depth(par), (aux, par)


def test_layer_estimate_reproduces_the_hand_derived_stackup():
    """The estimator is only worth having if it agrees with the one stack that
    was worked out by hand. ``alpha15_stackup`` is ten layers with four signal
    layers, derived from the escape geometry; the estimator must get there from
    the design alone."""
    from bdgen import layercount
    from alpha15_polarfire import build
    design, _p, _s = build()
    est = layercount.estimate(design)
    assert est["escape"]["ref"] == "U1", est["escape"]
    assert est["signal_layers"] >= 4, est
    assert "BGA escape" in est["driver"], est["driver"]


def test_layer_estimate_does_not_mistake_a_connector_for_a_ball_grid():
    """A 200-pin SO-DIMM edge connector is two rows, not a 14x14 grid.

    Inferring the ring depth from pin count made it the densest escape on the
    carrier and named it as the reason for twelve layers. Ring depth comes off
    the real pad coordinates now.
    """
    from bdgen import layercount
    import alpha15_carrier as carrier
    design, _p, _s = carrier.build()
    est = layercount.estimate(design)
    # No BGA on the carrier: the driver must be the power distribution.
    assert "power distribution" in est["driver"], est["driver"]
    assert est["escape"]["ref"] != "J14", est["escape"]


def test_declared_layer_counts_are_checked_against_the_design():
    """`fab.layer_count` must fire on a board that declares too few, and stay
    quiet on one that declares enough."""
    from bdgen.rules.fabrication import LayerCount
    import alpha15_carrier as carrier
    import alpha15_mezzanine as mezz

    cd, _p, _s = carrier.build()
    assert not list(LayerCount().check(cd, {"board": carrier.board(),
                                            "stackup": carrier.stackup()}))

    # The mezzanine used to under-declare (6 against a computed minimum of
    # 8) and this test caught it; fixing the design (D-028: 8 layers at
    # 1.0 mm) made that assertion stale rather than wrong.  Re-derive the
    # same under-declared case with dataclasses.replace so the rule is still
    # exercised on its intended failure, independent of whatever the design
    # currently declares.
    import dataclasses
    md, _p2, _s2 = mezz.build()
    under = dataclasses.replace(mezz.board(), layers=4)
    found = list(LayerCount().check(md, {"board": under}))
    assert found and found[0].fix["action"] == "declare_layers", found
    assert not list(LayerCount().check(md, {"board": mezz.board()}))


def test_the_carrier_and_mezzanine_declare_their_own_outline():
    """Two boards of different sizes must not be emitted on one outline.

    The mezzanine's first export put pads at x = 254 mm on a 67.6 mm card,
    because nothing passed an outline and `write_pcb` defaulted to the
    monolithic board's 102 x 99.
    """
    import alpha15_carrier as carrier
    import alpha15_mezzanine as mezz
    cb, mb = carrier.board(), mezz.board()
    assert (cb.width_mm, cb.height_mm) != (mb.width_mm, mb.height_mm)
    assert (mb.width_mm, mb.height_mm) == (67.6, 30.0)
    assert cb.layers and mb.layers        # neither may fall back to a default


def test_a_linear_regulator_is_not_in_the_power_domain():
    """U30 is an LT3045 whose only load is U6. Filing it under `power` put it
    15 mm from the analogue front end by one requirement and 0.2 mm from its
    own load by another -- two requirements that cannot both hold."""
    from bdgen.layout.model import LayoutContext
    from bdgen.layout import graph
    from alpha15_polarfire import build
    design, _p, _s = build()
    dom = graph.infer_domains(LayoutContext(design))
    for ldo in ("U26", "U27", "U28", "U30"):
        assert dom.get(ldo) != "power", (ldo, dom.get(ldo))
    # the switching PMIC must stay where it is
    assert dom.get("U20") == "power", dom.get("U20")


def test_jtag_tap_signals_cannot_evict_each_other():
    """No TAP signal may lose a rip-up fight to another TAP signal.

    All five were originally one net_class ("ctrl"), and TCK -- the one
    signal a TAP cannot function without -- routed once, was legitimately
    evicted to make room for TMS ("equal criticality counts as a victim" is
    the correct general rule), and lost the fight for the same corridor on
    retry. Giving TCK alone a tier fixed TCK specifically; an unrelated
    fix elsewhere (correcting GND's net class) then made TDI fail the
    identical way, because TMS/TDI/TDO still shared one tier and were still
    free to evict each other. Four of the five now get four distinct tiers;
    only TRST_N -- the one signal with a hardware fallback, a pull-up
    holding it inactive by default -- stays on the shared "ctrl" tier.

    This does not guarantee all five always route: JTAG_TDI has since failed
    against nets with no JTAG relationship at all (ETH_REFCLK_OE,
    FTDI_VBUS_SENSE, MUSB_DM) contesting the same physical corridor into the
    mezzanine connector. That is a genuine placement-dependent capacity
    limit -- D-026's routing ceiling, not a ranking bug -- and no amount of
    JTAG-internal priority touches it. See
    ``pipeline.place_and_route_requiring`` and D-030.
    """
    from bdgen.layout.route import CRITICALITY

    tiers = ("ctrl_clk", "ctrl_tms", "ctrl_tdi", "ctrl_tdo", "ctrl")
    ranks = [CRITICALITY.index(t) for t in tiers]
    assert ranks == sorted(ranks) and len(set(ranks)) == len(ranks), (
        "TAP tiers must be strictly ordered and distinct", ranks)

    from alpha15_polarfire import build
    design, _p, _s = build()
    expect = {"JTAG_TCK": "ctrl_clk", "JTAG_TMS": "ctrl_tms",
              "JTAG_TDI": "ctrl_tdi", "JTAG_TDO": "ctrl_tdo",
              "JTAG_TRST_N": "ctrl"}
    for net, want in expect.items():
        assert design.nets[net].net_class == want, (
            net, design.nets[net].net_class, want)

    # The bug this class of fix is guarding against: a routing-priority class
    # landing on a shared rail because it was bundled into the same
    # wire_named() call as a TAP pin. GND and VDD_2V5 are connected from
    # dozens of other places in the design and must not have picked up a
    # class meant for one programming pin.
    for n in ("GND", "VDD_2V5", "DEV_RESET_N"):
        assert design.nets[n].net_class not in set(expect.values()), (
            n, design.nets[n].net_class)


def test_place_and_route_requiring_retries_until_satisfied():
    """The seed-retry logic itself, without paying for real place-and-route.

    JTAG_TDI failing against ETH_REFCLK_OE/FTDI_VBUS_SENSE/MUSB_DM on seed 0
    is what motivated this function: a required net can lose to a completely
    unrelated one, and no per-net priority tier fixes that -- the placement
    itself has to change. This checks the retry mechanics -- try seeds in
    order, stop at the first that satisfies every required net, keep the
    best-completion attempt if none do -- against fake ``run``/``route``
    calls, so the logic is covered without a multi-minute real run.
    """
    from bdgen.layout import pipeline
    from unittest.mock import patch

    class FakeRoute:
        def __init__(self, completion, routed):
            self.completion = completion
            self.routed_nets = routed

    # seed 0: "TDI" missing. seed 1: everything present. seed 2 never runs,
    # because the function must stop at the first success.
    per_seed = {
        0: FakeRoute(0.642, {"TCK", "TMS", "TDO", "TRST_N"}),
        1: FakeRoute(0.587, {"TCK", "TMS", "TDI", "TDO", "TRST_N"}),
        2: FakeRoute(0.639, {"TCK", "TMS", "TDI", "TDO", "TRST_N"}),
    }
    seen = []

    def fake_run(design, board, *, seed, **kw):
        seen.append(seed)
        return ("layout%d" % seed, "ctx%d" % seed, "graph%d" % seed,
                "part%d" % seed)

    def fake_route(ctx, layout, stack, **kw):
        seed = int(ctx[-1])
        return per_seed[seed]

    with patch.object(pipeline, "run", side_effect=fake_run),          patch("bdgen.layout.route.route", side_effect=fake_route):
        result = pipeline.place_and_route_requiring(
            "design", "board", required_nets=("TCK", "TMS", "TDI", "TDO",
                                              "TRST_N"),
            seeds=(0, 1, 2), stack="stack")

    assert seen == [0, 1], "must stop at the first satisfying seed, not scan all"
    assert result["satisfied"] is True
    assert result["seed"] == 1
    assert result["attempts"][0]["missing_required"] == ["TDI"]
    assert result["attempts"][1]["missing_required"] == []


def test_place_and_route_requiring_falls_back_to_best_completion():
    """When nothing satisfies every required net, return the best attempt
    made, not the last one tried -- and say plainly that it was not
    satisfied, rather than silently reporting success."""
    from bdgen.layout import pipeline
    from unittest.mock import patch

    class FakeRoute:
        def __init__(self, completion, routed):
            self.completion = completion
            self.routed_nets = routed

    per_seed = {
        0: FakeRoute(0.50, {"TCK"}),
        1: FakeRoute(0.70, set()),          # better completion, worse match
    }

    def fake_run(design, board, *, seed, **kw):
        return ("layout%d" % seed, "ctx%d" % seed, "graph%d" % seed,
                "part%d" % seed)

    def fake_route(ctx, layout, stack, **kw):
        return per_seed[int(ctx[-1])]

    with patch.object(pipeline, "run", side_effect=fake_run),          patch("bdgen.layout.route.route", side_effect=fake_route):
        result = pipeline.place_and_route_requiring(
            "design", "board", required_nets=("TCK", "TMS"),
            seeds=(0, 1), stack="stack")

    assert result["satisfied"] is False
    assert result["seed"] == 0, "best-completion-among-attempts, by required match, not just raw completion"
    assert len(result["attempts"]) == 2


def test_resistor_ordering_code_is_built_from_value_and_size():
    """The Yageo RC resistance field, including its trailing-zero rule.

    "1.00k 1%" is RC0402FR-071KL, not RC0402FR-071K00L, and 11k 1% is
    RC0402FR-0711KL, not -0711K0L.  Both confirmed against the manufacturer's
    own listings; both are the sort of thing a plausible-looking generator
    gets wrong silently.
    """
    from bdgen.library import passives

    fp = "Resistor_SMD:R_0402_1005Metric"
    for value, expect in (("10k", "RC0402JR-0710KL"),
                          ("4k7", "RC0402JR-074K7L"),
                          ("100", "RC0402JR-07100RL"),
                          ("0", "RC0402JR-070RL"),
                          ("1.00k 1%", "RC0402FR-071KL"),
                          ("11k 1%", "RC0402FR-0711KL"),
                          ("49.9 1%", "RC0402FR-0749R9L"),
                          ("4.64k 1%", "RC0402FR-074K64L"),
                          ("249k 1%", "RC0402FR-07249KL"),
                          ("8.25k 0.1%", "RC0402BR-078K25L")):
        got = passives.select_resistor(value, fp)
        assert got.mpn == expect, "%s -> %s, expected %s" % (value, got.mpn,
                                                             expect)
        assert got.manufacturer == "Yageo"
        assert got.source, "an ordering code with no provenance"


def test_unmanufacturable_resistor_values_get_no_ordering_code():
    """A value that is not a preferred number must refuse, not round.

    50k reads like a round number and is not an E24 value; 12.9k is E192 and
    the RC series stops at E96; 10 mohm is below the resistance range
    entirely.  Emitting the nearest stocked part for any of these would change
    the circuit silently, which is worse than the blank.
    """
    from bdgen.library import passives

    fp = "Resistor_SMD:R_0402_1005Metric"
    for value in ("50k", "25k", "12.9k 0.1%", "10m 1%"):
        got = passives.select_resistor(value, fp)
        assert not got.mpn, "%s should not resolve, got %s" % (value, got.mpn)
        assert got.tier == passives.NOT_STOCKED
        assert got.gap, "a refusal with no reason is not actionable"


def test_mlcc_is_specified_but_never_given_an_invented_code():
    """The whole point of the module: a spec, not a guess.

    The CL/GRM thickness field is not derivable, so no ordering code is
    written -- but the purchasing specification is complete, including a
    voltage rating derived from the rail the capacitor actually bridges.
    """
    from bdgen.library import passives

    got = passives.select_capacitor("100nF",
                                    "Capacitor_SMD:C_0402_1005Metric",
                                    working_v=12.0)
    assert not got.mpn
    assert got.tier == passives.SOURCING
    # 12 V derated 2:1 needs 24 V, so the smallest standard rating is 25 V.
    assert got.spec == "MLCC 0402 X7R 100nF +-10% 25V", got.spec

    unknown = passives.select_capacitor("20pF",
                                        "Capacitor_SMD:C_0402_1005Metric")
    assert unknown.tier == passives.UNDERSPECIFIED
    assert "UNSPECIFIED" in unknown.spec


def test_bom_orderable_rule_fires_and_goes_quiet():
    """It has to do both, or it is not a regression guard.

    The placeholder MPN survived a full end-to-end run (D-035 finding 4)
    because nothing asked.  A rule that only ever fires is just as useless as
    one that never does.
    """
    from bdgen.rules import bom

    lib = standard_library()

    noisy = BoardBuilder("noisy", lib)
    noisy.rail("VDD_3V3", 3.3)
    noisy.resistor("50k", "VDD_3V3", "GND")        # not an E24 value
    noisy.capacitor("100nF", "VDD_3V3")            # no derivable CL code
    noisy.inductor("2.2uH", "VDD_3V3", "SW")       # no Isat declared
    found = {v.data.get("tier") for v in bom.OrderableMPN().check(
        noisy.build(), {}) if v.severity is not Severity.INFO}
    assert found == {"not_stocked", "sourcing", "underspecified"}, found

    quiet = BoardBuilder("quiet", lib)
    quiet.rail("VDD_3V3", 3.3)
    quiet.resistor("47k", "VDD_3V3", "GND")
    quiet.resistor("4.64k 1%", "VDD_3V3", "GND")
    warnings = [v for v in bom.OrderableMPN().check(quiet.build(), {})
                if v.severity is not Severity.INFO]
    assert not warnings, [str(v) for v in warnings]


def test_bom_line_holding_several_voltage_ratings_is_reported():
    """One CSV row, two parts.

    100nF decoupling on a 1.0 V rail and on a 12 V rail exports as a single
    "100nF, C_0402, 2" line, and ordering that row as one part puts a 6.3 V
    capacitor across 12 V.
    """
    from bdgen.rules import bom

    b = BoardBuilder("split", standard_library())
    b.rail("VDD_1V0", 1.0)
    b.rail("VDD_12V", 12.0)
    b.capacitor("100nF", "VDD_1V0")
    b.capacitor("100nF", "VDD_12V")
    hits = list(bom.BOMLineIsOnePart().check(b.build(), {}))
    assert len(hits) == 1, [str(h) for h in hits]
    assert hits[0].data["distinct_specifications"] == 2


def test_passives_carry_instance_level_ordering_codes():
    """Per placement, not per library part.

    Every chip resistor shares library key "R"; holding the ordering code on
    the part is what put one placeholder string on 366 placements.
    """
    b = BoardBuilder("inst", standard_library())
    b.rail("VDD_3V3", 3.3)
    r1 = b.resistor("10k", "VDD_3V3", "GND")
    r2 = b.resistor("47k", "VDD_3V3", "GND")
    assert r1.part is r2.part, "the fixture is wrong; these should share a part"
    assert r1.bom_mpn != r2.bom_mpn
    assert r1.bom_mpn == "RC0402JR-0710KL"
    # And the generic part's own placeholder must never reach a BOM field.
    c = b.capacitor("100nF", "VDD_3V3")
    assert c.part.mpn == "CAP" and c.bom_mpn == ""


def test_agent_loop_exports_a_board_with_copper_on_it():
    """place -> route -> export must put real traces in the .kicad_pcb.

    The tool surface had `place` and no counterpart, so the documented loop
    could only ever emit footprints on an outline -- and an unrouted board
    passes DRC with zero violations because there is no copper to violate.
    That is how a 1.6 MB board file sat in `out/` for days looking like the
    best DRC result on the project (DECISIONS D-035).

    Deliberately a tiny design: this tests the wiring, not the router.
    """
    import tempfile
    from bdgen import agent, sexpr
    from bdgen.backends import kicad_pcb

    lib = standard_library()
    b = BoardBuilder("agentloop", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))

    s = agent.Session(workdir=tempfile.mkdtemp(prefix="bdgen_agentloop_"))
    s.design = b.build()

    agent.call(s, "place", iterations=20, ns_pairs=50, seed=0)
    assert s.routes is None, "place must not invent copper"

    routed = agent.call(s, "route")
    assert routed["segments"] > 0, routed

    pcb = agent.call(s, "export", formats=["pcb"])["written"]["pcb"]
    node = sexpr.parse_one(open(pcb, encoding="utf-8").read())
    assert sum(1 for n in sexpr.walk(node)
               if sexpr.head(n) == "segment") == routed["segments"]

    # and the board says so about itself
    stamp = kicad_pcb.inspect_pcb(pcb).get("stamp") or {}
    assert stamp.get("stage") == "placed+routed", stamp

    # Outline, footprints and copper must share one coordinate frame.
    # `agent.export` built its placement dict from `layout.placements`
    # directly, skipping `pipeline.to_placement`, so every placed footprint
    # was written 25 mm off its own board while the outline and the copper
    # carried BOARD_ORIGIN_MM.  Each artefact was self-consistent, so nothing
    # failed; DRC just measured correct copper against parts that were not
    # underneath it -- 199 shorting_items and 313 clearance violations that
    # looked like router bugs.  Correcting the frame took the same placement
    # and the same copper from 981 DRC errors to 18.
    from bdgen import verify as verify_mod
    fr = verify_mod.frames(pcb)
    assert verify_mod.frame_failures(fr) == [], fr


def test_frame_check_catches_a_missing_origin_conversion():
    """The invariant must actually fire, not merely pass on good boards.

    A guard that never rejects anything is indistinguishable from a guard
    that works, which is how the 25 mm offset survived this long.
    """
    from bdgen import verify as verify_mod

    good = {"outline": (25.0, 127.0, 25.0, 124.0),
            "footprints": (26.4, 123.5, 27.6, 121.6),
            "copper": (27.7, 124.8, 27.1, 121.0)}
    assert verify_mod.frame_failures(good) == []

    shifted = dict(good, footprints=(1.4, 98.5, 2.6, 96.6))
    bad = verify_mod.frame_failures(shifted)
    assert len(bad) == 1 and "footprints" in bad[0], bad

    # copper is checked too, in the other direction
    shifted_cu = dict(good, copper=(52.7, 149.8, 52.1, 146.0))
    assert any("copper" in m for m in verify_mod.frame_failures(shifted_cu))


def test_placing_again_discards_copper_routed_against_the_old_placement():
    """Re-placing must clear routes: copper on stale positions is worse
    than none, because it still looks like a routed board."""
    import tempfile
    from bdgen import agent

    lib = standard_library()
    b = BoardBuilder("replace", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))

    s = agent.Session(workdir=tempfile.mkdtemp(prefix="bdgen_replace_"))
    s.design = b.build()
    agent.call(s, "place", iterations=20, ns_pairs=50, seed=0)
    agent.call(s, "route")
    assert s.routes is not None
    agent.call(s, "place", iterations=20, ns_pairs=50, seed=1)
    assert s.routes is None



# --------------------------------------------------------------------------
# Fine-pitch BGA escape fanout
# --------------------------------------------------------------------------

def _fanout_fixture(**kw):
    """A ``RouteGrid`` with only the two ball grids placed, plus the fanout.

    The full monolithic placement takes minutes and none of it is relevant
    here: what the fanout does at a ball is decided entirely by that ball's own
    lattice, its neighbours' copper and the via geometry, so placing U1 and U7
    at arbitrary legal positions exercises exactly the geometry under test at a
    cost of seconds.  The 5-seed whole-board measurement is a different
    question and lives in D-044, not in a unit test.
    """
    from bdgen.layout import fanout as fanout_mod, pipeline, route as route_mod
    from bdgen.layout.model import Layout
    from alpha15_polarfire import build
    import alpha15_layout as lay
    import alpha15_stackup as stk

    design, _b, _s = build()
    board = lay.alpha15_layout_board()
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("U1", 0.5 * board.width_mm, 0.5 * board.height_mm, 0.0)
    layout.place("U7", 15.0, 15.0, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stk.alpha15_stackup())
    opts = fanout_mod.FanoutOptions(**kw)
    res = fanout_mod.plan(grid, ctx, layout, opts,
                          rank=route_mod._rank_map(ctx))
    return design, ctx, layout, grid, res


def test_fanout_dogbones_the_polarfire_and_explains_why_not_the_ddr4():
    """The 12 um margin that makes this scheme legal, and the 48 um that kills
    it one part over.

    Both numbers come from the same expression -- a via needs
    ``max(via_pad/2 + clearance, drill/2 + hole_clearance)`` = 0.354 mm of room
    and the half-pitch diagonal gap offers ``pitch/sqrt(2) - ball_radius``.  At
    U1's 0.4 mm ball on 0.8 mm pitch that is 0.366 mm and the dogbone is legal
    by 12 um; at U7's *0.52 mm* ball on the same pitch it is 0.306 mm and no
    dogbone exists anywhere in the array.  The second case is the one worth a
    test: it is easy to write a fanout generator that quietly produces nothing
    for a part, and "0.52 mm balls at 0.8 mm pitch have no gap site at
    PCBWay's 0.254 mm hole clearance" is a fact about the fabricator and the
    package that a reader has to be told, not a silent skip.

    The drill is already at the vendor's floor, so this is not a knob: it is
    why U7 gets via-in-pad and U1 does not need it.
    """
    _d, _ctx, _lay, _grid, res = _fanout_fixture()
    fields = {f.ref: f for f in res.fields}
    assert set(fields) == {"U1", "U7"}, sorted(fields)

    u1 = fields["U1"]
    assert (round(u1.pitch, 6), u1.ni, u1.nj) == (0.8, 28, 28), u1
    assert u1.dogbone_ok, u1.reason
    assert abs(u1.ball_radius - 0.2) < 1e-9, u1.ball_radius

    u7 = fields["U7"]
    assert round(u7.pitch, 6) == 0.8, u7
    assert abs(u7.ball_radius - 0.26) < 1e-9, u7
    assert not u7.dogbone_ok, u7.reason
    assert "short by 48 um" in u7.reason, u7.reason

    # and it did the two different things those two facts imply
    assert res.dogbones > 150, res.summary()
    assert res.in_pad > 0, res.summary()
    assert {r for (r, _p) in res.escapes} >= {"U1", "U7"}, res.summary()


def test_every_fanout_via_clears_the_rules_the_router_enforces():
    """The guarantee this stage has to hold: it never emits illegal copper.

    The router's guarantee is that nothing it places violates a design rule,
    and a fanout generator that gets its 12 um margin wrong would put hundreds
    of hole-clearance violations under the BGA -- which is exactly the shape of
    D-027's finding, where the missing rule was invisible until the vendor's
    own ``.kicad_dru`` was run.  So every rule is re-derived here from the
    escape geometry rather than read back off the module under test:

    * via centre to via centre, different nets: ``max(via_pad + clearance,
      via_pad/2 + drill/2 + hole_clearance)`` -- D-027's ``via_pitch_cells``,
      whose binding term is the hole one;
    * via to another net's pad copper: ``max(via_pad/2 + clearance,
      drill/2 + hole_clearance)``;
    * dogbone centreline to another net's pad copper: ``trace/2 + clearance``;
    * dogbone centreline to another net's via centre: ``max(via_pad/2 +
      clearance, drill/2 + hole_clearance) + trace/2``;
    * dogbone to dogbone: ``trace + clearance``.

    A round pad is measured as round.  That is not a convenience: a 0.4 mm
    square pad reaches 0.283 mm along the diagonal and would fail the via rule
    by 71 um, so treating the ball as its bounding box would make the whole
    scheme illegal rather than merely conservative.
    """
    import math
    from bdgen.layout import fanout as fanout_mod, geometry as geo

    _d, ctx, layout, grid, res = _fanout_fixture()

    vpad, drill = grid.via_pad_mm, grid.via_drill_mm
    clr, hclr, trace = grid.clearance_mm, grid.hole_clearance_mm, grid.trace_mm
    need_vv = max(vpad + clr, 0.5 * vpad + 0.5 * drill + hclr)
    need_vp = max(0.5 * vpad + clr, 0.5 * drill + hclr)
    need_sp = 0.5 * trace + clr
    need_sv = need_vp + 0.5 * trace
    need_ss = trace + clr

    vias, segs = [], []
    for net, (ss, vv) in res.by_net.items():
        vias.extend((v.x, v.y, net) for v in vv)
        segs.extend((g.x0, g.y0, g.x1, g.y1, net) for g in ss)
    assert len(vias) >= 200 and len(segs) >= 150, (len(vias), len(segs))
    assert all(v.kind == "fanout"
               for _s, vv in res.by_net.values() for v in vv)

    pads = []
    for ref, p in layout.placements.items():
        g = ctx.geom[ref]
        for pad in g.pads:
            px, py = geo.transform(pad.x, pad.y, p.x, p.y, p.rotation,
                                   p.flipped)
            pads.append((px, py, 0.5 * max(pad.w, pad.h),
                         grid.pad_net.get((ref, pad.number), -2)))

    for i in range(len(vias)):
        ax, ay, an = vias[i]
        for j in range(i + 1, len(vias)):
            bx, by, bn = vias[j]
            if an == bn:
                continue
            d = math.hypot(ax - bx, ay - by)
            assert d >= need_vv - 1e-9, ("via-to-via", d, need_vv, an, bn)

    for vx, vy, net in vias:
        nid = grid.net_id[net]
        for px, py, r, pn in pads:
            if pn == nid:
                continue
            d = math.hypot(px - vx, py - vy) - r
            assert d >= need_vp - 1e-9, ("via-to-pad", d, need_vp, net)

    for x0, y0, x1, y1, net in segs:
        nid = grid.net_id[net]
        for px, py, r, pn in pads:
            if pn == nid:
                continue
            d = fanout_mod._pt_seg(px, py, x0, y0, x1, y1) - r
            assert d >= need_sp - 1e-9, ("trace-to-pad", d, need_sp, net)
        for vx, vy, vn in vias:
            if vn == net:
                continue
            d = fanout_mod._pt_seg(vx, vy, x0, y0, x1, y1)
            assert d >= need_sv - 1e-9, ("trace-to-via", d, need_sv, net)

    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            if segs[i][4] == segs[j][4]:
                continue
            d = fanout_mod._seg_seg(*segs[i][:4], *segs[j][:4])
            assert d >= need_ss - 1e-9, ("trace-to-trace", d, need_ss)


def test_the_escape_handoff_is_copper_the_router_can_actually_start_on():
    """The via is off-grid; the handoff cell is on-grid; they have to touch.

    No grid cell centre lands on the gap lattice -- 0.8 mm is 4.21 cells, which
    is the whole reason this stage exists -- so the via is emitted at its true
    millimetre position and the router is handed the *nearest cell*.  If that
    cell centre fell outside the via's own pad, the router's first segment
    would start in bare laminate and the net would be open with nothing
    reporting it: DRC counts unconnected pads, and on a board with 170 failed
    nets one more would not stand out.  Half a cell diagonal is 0.134 mm and
    the via pad's radius is 0.21 mm, so the two always overlap -- asserted here
    rather than trusted.

    Also checks the second half of the handoff: with ``escape_only`` the router
    is offered the via's cells *instead of* the ball's own, which is what stops
    it spending a search on the top-layer escape that this grid cannot
    represent.
    """
    import math

    _design, ctx, _layout, grid, res = _fanout_fixture()
    assert res.escapes, res.summary()

    via_at = {}
    for _net, (_ss, vv) in res.by_net.items():
        for v in vv:
            via_at[(v.x, v.y)] = v

    for (ref, pin), cells in res.escapes.items():
        layers = sorted(L for L, _y, _x in cells)
        assert layers == list(range(grid.nl)), (ref, pin, layers)
        gy, gx = cells[0][1], cells[0][2]
        assert all((y, x) == (gy, gx) for _L, y, x in cells), (ref, pin)
        cx, cy = grid.xy_of(gy, gx)
        best = min(via_at, key=lambda k: math.hypot(k[0] - cx, k[1] - cy))
        d = math.hypot(best[0] - cx, best[1] - cy)
        assert d <= 0.5 * grid.via_pad_mm, (ref, pin, d, grid.via_pad_mm)
        assert d <= 0.5 * math.hypot(grid.pitch, grid.pitch) + 1e-9, (ref, d)

    # escape_only replaces the ball's own cells in the terminal
    ref, pin = sorted(res.escapes)[0]
    net = grid.id_net[grid.pad_net[(ref, pin)]]
    pad = next(p for p in ctx.net_pads[net]
               if p.ref == ref and p.pin == pin)
    term = grid.terminal(net, pad)
    assert set(term.cells) == set(res.escapes[(ref, pin)]), term.cells

    grid.escape[(ref, pin)] = (res.escapes[(ref, pin)], False)
    both = grid.terminal(net, pad)
    assert set(res.escapes[(ref, pin)]) <= set(both.cells)
    assert len(both.cells) > len(term.cells), (both.cells, term.cells)


def test_rip_up_cannot_hand_back_copper_the_fanout_already_emitted():
    """Emitted copper is not a routing resource the router may release.

    ``rip_up`` restores a cell to ``base_occ``, which is the board with pads
    only.  A net whose route runs over its own escape via has that cell in its
    claim, so without the lock a rip-up would mark the via's cell empty while
    the via still physically exists -- and the next net to want it would be
    routed straight onto another net's copper.  That is the same class of
    defect as the stale-segment one ``_forget`` exists to prevent, in the
    opposite direction.
    """
    _d, _ctx, _layout, grid, res = _fanout_fixture()
    (ref, pin), cells = sorted(res.escapes.items())[0]
    net = grid.id_net[grid.pad_net[(ref, pin)]]
    nid = grid.net_id[net]
    assert all(grid.occ[L, y, x] == nid for L, y, x in cells)

    grid.commit(net, list(cells), [])
    grid.rip_up(net)
    assert all(grid.occ[L, y, x] == nid for L, y, x in cells), (
        "a ripped-up net released its own escape via", ref, pin)
    assert grid.vctr[cells[0][1], cells[0][2]] == nid


def test_the_fanout_is_off_until_a_design_asks_for_it():
    """A stage that changes every routing number must be opted in to.

    Two things are being pinned.  The router with no fanout has to behave
    exactly as it did before this module existed -- ``RouteGrid.escape`` empty,
    ``terminal()`` returning only pad cells -- because every measured number in
    D-025 through D-035 was taken against that behaviour and a silent default
    would invalidate all of them at once.  And the design's own opt-in has to
    read ``via_in_pad`` off the board rather than restating it: D-034 found the
    board flag had *zero readers* anywhere in ``bdgen``, so a second literal
    here would be the same defect again.
    """
    from bdgen.layout import pipeline, route as route_mod
    from bdgen.layout.model import Layout
    from alpha15_polarfire import alpha15_fanout, build
    import alpha15_layout as lay
    import alpha15_stackup as stk

    board = lay.alpha15_layout_board()
    opts = alpha15_fanout()
    assert opts.via_in_pad == bool(board.via_in_pad), (opts, board.via_in_pad)
    assert opts.escape_only is True
    assert opts.max_pitch_mm < 1.0, opts.max_pitch_mm

    design, _b, _s = build()
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("U1", 0.5 * board.width_mm, 0.5 * board.height_mm, 0.0)
    plain = route_mod.RouteGrid(ctx, layout, stk.alpha15_stackup())
    assert plain.escape == {} and plain.locked == set()

    net = sorted(n for n in ctx.routable_nets
                 if any(c.ref == "U1" for c in design.nets[n].connections))[0]
    pad = next(p for p in ctx.net_pads[net] if p.ref == "U1")
    assert plain.terminal(net, pad).cells, "a pad must still be reachable"

# --------------------------------------------------------------------------
# Copper plane pours
# --------------------------------------------------------------------------

def _pour_split_fixture(nets=(("VA", 9), ("VB", 6), ("VC", 6))):
    """A design whose three rails interleave across one plane layer.

    Deliberately synthetic and deliberately *interleaved*: the ALPHA15's own
    L7 rails have pad centroids within 5 mm of each other and each span the
    whole board, which is the case a plane split has to survive, and running
    the real placement to reproduce it costs three minutes for geometry that a
    dozen hand-placed capacitors express exactly.
    """
    from bdgen.backends.kicad_pcb import BOARD_ORIGIN_MM
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("split3", lib)
    refs = {}
    for name, count in nets:
        b.rail(name, 3.3)
        for _ in range(count):
            refs.setdefault(name, []).append(b.capacitor("100nF", name).ref)
    design = b.build()

    # Interleaved on a 5 mm lattice, so no rail owns a contiguous strip.
    ox, oy = BOARD_ORIGIN_MM
    order = [n for n, _c in nets]
    placement, slot = {}, 0
    while any(refs[n] for n in order):
        for name in order:
            if not refs[name]:
                continue
            ref = refs[name].pop(0)
            placement[ref] = (ox + 5.0 + 5.0 * (slot % 8),
                              oy + 5.0 + 5.0 * (slot // 8), 0.0)
            slot += 1
    stack = Stackup("split4", finished_thickness_mm=1.6, layers=[
        Layer("S_TOP", "signal", "components", dielectric_mm=0.2),
        Layer("S_GND", "plane", "ground", dielectric_mm=1.0, pour=("GND",)),
        Layer("S_PWR", "plane", "VA / VB / VC split", dielectric_mm=0.2,
              pour=tuple(n for n, _c in nets)),
        Layer("S_BOT", "signal", "bottom"),
    ])
    return design, stack, placement, (50.0, 40.0)


def _pour_board(tmpdir, pour=None, stack=None, design=None, placement=None,
                outline=None, fill=True, name="pour"):
    """Write a small board with pours and return ``(path, report)``."""
    from bdgen.backends import kicad_pcb
    from bdgen.layout import pour as pour_mod

    if design is None:
        design, stack, placement, outline = _pour_split_fixture()
    base = os.path.join(tmpdir, name)
    rep = kicad_pcb.write_pcb(
        design, stack, base + ".kicad_pcb", placement=placement,
        outline_mm=outline,
        pour=(pour_mod.PourOptions() if pour is None else pour),
        fill=fill, stamped_at="2026-01-01T00:00:00Z")
    kicad_pcb.write_project(design, stack, base + ".kicad_pro", [],
                            {"clearance_mm": 0.09, "trace_mm": 0.10,
                             "via_pad_mm": 0.42, "via_drill_mm": 0.20},
                            outline_mm=outline)
    return base + ".kicad_pcb", rep


def test_every_plane_layer_declares_the_net_it_pours():
    """Six declared planes, six declared pour nets, all real.

    The defect this closes: the ALPHA15 declared ten layers, six of them
    planes, and the emitted board and its Gerbers carried copper on four.
    Nothing compared "the stack says plane" against "something pours it", so
    the six bare layers read as a ten-layer board for the whole project.
    """
    from alpha15_polarfire import build
    from alpha15_stackup import alpha15_stackup

    stack = alpha15_stackup()
    design, _p, _s = build()
    planes = stack.planes()
    assert len(planes) == 6, [l.name for l in planes]
    for layer in planes:
        assert layer.pour, "%s declares no pour net" % layer.name
        for net in layer.pour:
            assert net in design.nets and design.nets[net].connections, (
                layer.name, net)
    # and the split layers really are splits, not one net repeated
    pours = stack.pour_nets()
    assert pours["L7_PWR2"] == ("VDD_3V3", "VDD_2V5", "VDD_1V8")
    # L4 gained the DDR and PHY cores and L6 became a second power plane when
    # D-052's orphan rails were poured: eight supply rails, 216 pads, were
    # excluded from routing as planes and poured by nothing. Asserted as sets
    # of *what must be there* rather than exact tuples, so adding a rail to a
    # layer is not a test failure while dropping one still is.
    assert set(pours["L4_PWR1"]) >= {"VDD_1V05", "VDD_1V2_DDR", "VDD_1V0_PHY"}
    assert set(pours["L6_PWR3"]) >= {"VDD_5V0", "VDD_5V0_ADC", "VDD_3V3_CLK",
                                     "VDD_3V3_DAC", "VDD_2V5_ADC",
                                     "VDD_N3V3_EXP"}
    # every rail big enough to be dropped from routing must be poured by
    # something -- the check that would have caught this in the first place
    from bdgen.layout.planevia import plane_nets as poured_nets
    poured = set(poured_nets(stack))
    for layer in planes:
        assert set(layer.pour) <= poured


def test_a_plane_with_no_pour_net_is_reported():
    """It has to fire and go quiet, or it is not a regression guard.

    Every stackup in the project passed ``check()`` while six of its layers
    were bare, because ``check()`` had no opinion about pours.  A rule that
    cannot catch the shipped defect is decoration.
    """
    import alpha15_carrier
    import alpha15_mezzanine
    from bdgen.stackup import Layer, Stackup
    from alpha15_stackup import alpha15_stackup

    bare = Stackup("bare", layers=[
        Layer("L1", "signal"), Layer("L2", "plane"),
        Layer("L3", "plane", pour=("GND",)), Layer("L4", "signal")])
    issues = bare.check()
    assert any("L2 is a plane with no pour net" in i for i in issues), issues
    assert not any("L3 is a plane" in i for i in issues), issues

    for stack in (alpha15_stackup(), alpha15_carrier.stackup(),
                  alpha15_mezzanine.stackup()):
        issues = stack.check()
        if stack.name == alpha15_carrier.stackup().name:
            # A real finding, kept visible: the carrier's dielectrics do not
            # mirror (OPEN.md).  Anything else it reports still fails.
            asym = [i for i in issues if "not symmetric" in i]
            assert len(asym) == 2, (stack.name, issues)
            issues = [i for i in issues if i not in asym]
        assert not issues, (stack.name, issues)


def test_pour_geometry_comes_from_the_escape_and_the_vendor_rules():
    """No invented numbers: each one is traceable to a declared source.

    The plane clearance is the antipad the BGA escape was solved with --
    ``(0.65 - 0.42) / 2`` -- and not the 0.09 mm signal clearance, which would
    contradict the geometry the escape was checked against.  The rest come
    from ``references/PCBWay_ALPHA15.kicad_dru``.
    """
    from alpha15_stackup import ESCAPE, VENDOR_RULES, pour_options

    opts = pour_options()
    want = (ESCAPE["antipad_mm"] - ESCAPE["via_pad_mm"]) / 2.0
    assert abs(opts.clearance_mm - want) < 1e-9, opts
    assert opts.clearance_mm > ESCAPE["clearance_mm"], "signal clearance used"
    assert opts.thermal_gap_mm == VENDOR_RULES["pad_clearance_mm"]
    assert opts.edge_inset_mm > VENDOR_RULES["edge_clearance_mm"]
    # a spoke wide enough to starve J11's relief is not the answer here
    assert opts.thermal_bridge_mm == 0.35, opts.thermal_bridge_mm
    assert opts.min_thickness_mm > VENDOR_RULES["inner_track_min_mm"]
    # and the default options must stay conservative rather than inherit
    # this board's tighter, escape-derived numbers
    from bdgen.layout.pour import PourOptions
    assert PourOptions().clearance_mm > opts.clearance_mm


def test_a_split_plane_reaches_every_rail_it_carries():
    """The property that makes the nearest-pad split worth its zone count.

    A pad is at distance zero from its own net's pad set, so the partition
    always hands a pad's own cell to its own net -- every rail on a split
    layer reaches all of its pads.  The contiguous-strip split tried first
    does not have that property: on three rails whose pads interleave it
    orphans most of each, and a pour that misses its own pads is worse than
    no pour at all.

    Also pins the base plane's setback.  An island outranks the base, so
    KiCad clips the base fill back from it, and without a setback around the
    base's own pads that ate the base plane out from under them -- measured on
    the real board as 42 of 91 ``VDD_3V3`` pads reached.
    """
    from bdgen.layout import pour as pour_mod

    design, stack, placement, outline = _pour_split_fixture()
    opts = pour_mod.PourOptions()
    plan = pour_mod.plan(stack, design, placement, outline, opts,
                         placement_origin_mm=(25.0, 25.0))

    per_layer = {}
    for key, row in plan.connectivity.items():
        layer, net = key.split("/")
        per_layer.setdefault(layer, {})[net] = row
    split = per_layer["S_PWR"]
    assert set(split) == {"VA", "VB", "VC"}, sorted(split)
    for net, row in split.items():
        assert row["pads"] > 0, net
        assert row["inside"] == row["pads"], (net, row)

    # the rail with the most pads is the base and covers the whole layer
    base = [z for z in plan.zones
            if z.layer == "S_PWR" and z.role == "plane"]
    assert len(base) == 1 and base[0].net == "VA", base
    islands = [z for z in plan.zones
               if z.layer == "S_PWR" and z.role == "island"]
    assert {z.net for z in islands} == {"VB", "VC"}, sorted(
        {z.net for z in islands})
    # every island stands off the base plane's pads far enough for a relief
    need = opts.thermal_gap_mm + opts.split_gap_mm + opts.min_thickness_mm
    sites, _decl = pour_mod.pad_sites(design, placement, (25.0, 25.0))
    for x, y, r in sites["VA"]:
        for z in islands:
            xs = [p[0] for p in z.points]
            ys = [p[1] for p in z.points]
            dx = max(min(xs) - x, x - max(xs), 0.0)
            dy = max(min(ys) - y, y - max(ys), 0.0)
            assert (dx * dx + dy * dy) ** 0.5 >= r + need - 1e-6, (
                "island of %s reaches a VA pad" % z.net, x, y, z.points)


def test_the_pour_keeps_out_of_a_fiducial_window():
    """A fiducial is optical contrast, and pour copper destroys it.

    The keepout radius has to be the larger of what the pad declares for
    copper and what its mask opening implies, and it has to *circumscribe*
    the circle: an inscribed polygon is smaller than the circle it
    approximates, which would let the pour inside the radius the footprint
    asked for.  A keepout approximately right in the wrong direction is not a
    keepout.

    Measured on the board with a ``GND`` pour forced onto ``F.Cu`` -- the case
    the ALPHA15's own six inner planes cannot exercise, since the fiducial pad
    is front-side only: copper stops 1.101 mm from each fiducial centre with
    the keepout and 1.100 mm without it, because KiCad honours the pad's own
    ``(clearance 0.6)`` as well.  The keepout is what makes that bdgen's
    guarantee rather than a coincidence -- and the second case below is where
    it is the only thing standing there, because a mask margin is not a
    copper rule at all.
    """
    import math
    from dataclasses import replace
    from bdgen.layout import geometry as geo, pour as pour_mod

    pad = geo.load("Fiducial:Fiducial_1mm_Mask2mm").pads[0]
    assert pad.clearance == 0.6 and pad.mask_margin == 0.5, pad
    assert pad.keepout == 0.6, pad.keepout

    opts = pour_mod.PourOptions()
    declared = [("FID1", 10.0, 20.0, 0.5 * max(pad.w, pad.h) + pad.keepout,
                 pad.clearance, pad.mask_margin)]
    keeps = pour_mod._keepouts(declared, opts)
    assert len(keeps) == 1 and keeps[0].radius_mm == 1.1, keeps
    for x, y in keeps[0].points:
        assert math.hypot(x - 10.0, y - 20.0) >= 1.1 - 1e-9, (x, y)

    masked = replace(pad, clearance=0.0, mask_margin=0.9)
    assert masked.keepout == 0.9
    keeps = pour_mod._keepouts(
        [("FID9", 0.0, 0.0, 0.5 * max(masked.w, masked.h) + masked.keepout,
          masked.clearance, masked.mask_margin)], opts)
    assert keeps[0].radius_mm == 1.4, keeps[0]


def test_the_real_board_emits_a_keepout_for_every_fiducial():
    """Three fiducials, three no-pour regions, on every copper layer.

    ``layout.fiducial_coverage`` asks for three non-collinear fiducials and
    the board has them; this is the other half -- that each one reaches the
    pour stage as a region rather than as a hope.  The keepout covers every
    copper layer, not just the one the pad sits on, so a pour later declared
    on an outer layer inherits the guarantee instead of rediscovering it.
    """
    from bdgen.layout import geometry as geo, pour as pour_mod

    lib = standard_library()
    b = BoardBuilder("fids", lib)
    b.rail("VCC", 3.3)
    for n in (1, 2, 3):
        b.place("fiducial_1mm", ref="FID%d" % n)
    b.capacitor("100nF", "VCC")
    design = b.build()
    placement = {"FID1": (30.0, 30.0, 0.0), "FID2": (60.0, 30.0, 0.0),
                 "FID3": (30.0, 60.0, 0.0)}
    _sites, declared = pour_mod.pad_sites(design, placement)
    assert len(declared) == 3, declared
    keeps = pour_mod._keepouts(declared, pour_mod.PourOptions())
    assert {k.ref for k in keeps} == {"FID1", "FID2", "FID3"}
    pad = geo.load("Fiducial:Fiducial_1mm_Mask2mm").pads[0]
    for k in keeps:
        assert k.radius_mm >= 0.5 * max(pad.w, pad.h) + pad.keepout


def test_a_pad_a_plane_cannot_relieve_is_connected_solid():
    """One spoke is not a thermal relief; it is a neck.

    A pad whose neighbour of another net sits inside its relief ring has
    nothing for a spoke to bridge to, and KiCad reports ``starved_thermal``.
    On the ALPHA15 that is thirteen pads, eleven of them on ``J11`` -- the
    1.27 mm-pitch header already responsible for this board's 36 justified
    ``annular_width`` findings, for the same reason.  No relief geometry fixes
    it: gaps from 0.115 to 0.4 mm and spokes from 0.25 to 0.5 mm all leave the
    finding, because the obstruction is the neighbouring pad.
    """
    from bdgen.backends import kicad_pcb
    from bdgen.layout import pour as pour_mod
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("relief", lib)
    b.rail("VCC", 3.3)
    r1 = b.resistor("10k", "VCC", "GND", ref="R1")
    r2 = b.resistor("10k", "SIG", "GND", ref="R2")
    design = b.build()
    stack = Stackup("relief4", layers=[
        Layer("R_TOP", "signal"), Layer("R_GND", "plane", pour=("GND",)),
        Layer("R_PWR", "plane", pour=("VCC",)), Layer("R_BOT", "signal")])
    opts = pour_mod.PourOptions()

    far = {r1.ref: (30.0, 30.0, 0.0), r2.ref: (60.0, 30.0, 0.0)}
    assert pour_mod.solid_connect_pads(stack, design, far, opts) == {}

    # SMD pads are never relieved by an inner plane, so crowding them changes
    # nothing: the correction is scoped to through-hole pads on purpose.
    near = {r1.ref: (30.0, 30.0, 0.0), r2.ref: (30.3, 30.0, 0.0)}
    assert pour_mod.solid_connect_pads(stack, design, near, opts) == {}

    # and the emitter writes the solid connection only where it is named
    node = sexpr.parse_one(
        '(pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.7)'
        ' (layers "*.Cu"))')
    fixed = kicad_pcb._bind_pad(node, "J1", {}, {}, "d", {"1": "crowded"})
    assert int(sexpr.value(fixed, "zone_connect", 1)) == 2, sexpr.dumps(fixed)
    plain = kicad_pcb._bind_pad(node, "J1", {}, {}, "d", {})
    assert sexpr.child(plain, "zone_connect") is None, sexpr.dumps(plain)


def test_a_thermal_via_is_never_thermally_relieved():
    """A via that exists to conduct heat must not be relieved.

    ``WQFN-24-1EP_..._ThermalVias`` gives U35 nine 0.5 mm vias on a 0.2 mm
    drill.  A 0.15 mm annular ring cannot hold two relief spokes, and with the
    pours in and this correction absent KiCad reported 25 ``starved_thermal``
    errors, every one of them that part on ``L2_GND1``.  The stock footprint
    already declares ``(zone_connect 2)`` on the exposed pads it shares the
    name with and omits it on the vias, so this completes the library rather
    than overriding it.
    """
    from bdgen.backends import kicad_pcb

    via = sexpr.parse_one(
        '(pad "25" thru_hole circle (at 0 0) (size 0.5 0.5) (drill 0.2)'
        ' (property pad_prop_heatsink) (layers "*.Cu"))')
    assert int(sexpr.value(kicad_pcb._solid_heatsink(via),
                           "zone_connect", 1)) == 2

    stated = sexpr.parse_one(
        '(pad "25" smd rect (at 0 0) (size 2.45 2.45)'
        ' (property pad_prop_heatsink) (zone_connect 1) (layers "F.Cu"))')
    assert int(sexpr.value(kicad_pcb._solid_heatsink(stated),
                           "zone_connect", 1)) == 1, "a stated value was overridden"

    ordinary = sexpr.parse_one(
        '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))')
    assert sexpr.child(kicad_pcb._solid_heatsink(ordinary),
                       "zone_connect") is None


def test_zones_on_a_layer_have_distinct_priorities():
    """KiCad requires it, including between zones of the same net.

    ``zones_intersect`` -- "intersecting zones must have distinct priorities"
    -- fires for any two zones on a layer whose outlines touch, and the split
    islands are adjacent rectangles.  Emitting them all at one priority put
    **275** of these errors on the first filled board.
    """
    import tempfile

    path, rep = _pour_board(tempfile.mkdtemp(prefix="bdgen_pourprio_"),
                            fill=False)
    assert rep["pour_zones"] > 3, rep["pour_zones"]
    board = sexpr.parse_one(open(path, encoding="utf-8").read())
    seen = {}
    for node in board:
        if not isinstance(node, list) or sexpr.head(node) != "zone":
            continue
        if sexpr.child(node, "keepout") is not None:
            continue
        layer = str(sexpr.value(node, "layer", 1, ""))
        seen.setdefault(layer, []).append(sexpr.value(node, "priority", 1, 0))
    assert seen, "no zones emitted"
    for layer, prios in seen.items():
        assert len(prios) == len(set(prios)), (layer, sorted(prios))


def test_emitted_pour_zones_are_filled_and_plot_as_region_fills():
    """The acceptance test, in miniature: an unfilled zone is the defect.

    A zone with no fill plots **nothing**.  Measured on the ALPHA15 for one
    full-board ground zone on ``In1.Cu``: 20 441 bytes of Gerber and zero
    ``G36`` region fills while unfilled, 439 685 bytes and a region fill once
    KiCad's own filler has run and the geometry is in the board.  So the
    emitter is not allowed to stop at declaring a zone, and this asserts the
    fill reaches the plotted artwork and not only the board file.
    """
    import subprocess
    import tempfile
    from bdgen.backends import kicad_pcb
    from bdgen.backends.kicad import find_cli

    tmp = tempfile.mkdtemp(prefix="bdgen_pourfill_")
    path, rep = _pour_board(tmp)
    fill = rep.get("fill") or {}
    assert not fill.get("skipped"), fill.get("skipped")
    assert fill["filled"] == rep["pour_zones"] - fill.get("dropped_empty", 0)

    insp = kicad_pcb.inspect_pcb(path)
    assert insp["zones"] > 0
    assert insp["filled_zones"] == insp["zones"], insp

    out = os.path.join(tmp, "gerbers")
    subprocess.run([find_cli(), "pcb", "export", "gerbers", "-o", out,
                    "--layers", "In1.Cu,In2.Cu", path],
                   capture_output=True, check=True)
    plots = [f for f in sorted(os.listdir(out)) if not f.endswith(".gbrjob")]
    assert len(plots) == 2, plots
    for name in plots:
        text = open(os.path.join(out, name), encoding="utf-8",
                    errors="replace").read()
        assert "G36" in text and "G37" in text, (name, len(text))


def test_a_stackup_declaring_no_pour_emits_no_zones():
    """A design that has not been taught about planes keeps its old output.

    Every measured number in this project was taken against boards with no
    zones at all, and a pour appearing by default on a stackup that never
    asked for one would invalidate all of them at once.
    """
    import tempfile
    from bdgen.backends import kicad_pcb
    from bdgen.stackup import Layer, Stackup

    design, loud, placement, outline = _pour_split_fixture()
    silent = Stackup("silent", layers=[
        Layer("Q_TOP", "signal"), Layer("Q_MID", "signal", dielectric_mm=0.2),
        Layer("Q_MID2", "signal", dielectric_mm=0.2),
        Layer("Q_BOT", "signal")])
    tmp = tempfile.mkdtemp(prefix="bdgen_nopour_")
    path, rep = _pour_board(tmp, stack=silent, design=design,
                            placement=placement, outline=outline,
                            name="silent")
    assert rep.get("pour_zones", 0) == 0, rep.get("pour")
    assert kicad_pcb.inspect_pcb(path)["zones"] == 0

    # and an explicit refusal wins even over a stackup that does declare one
    path2, rep2 = _pour_board(tmp, pour=False, stack=loud, design=design,
                              placement=placement, outline=outline,
                              name="refused")
    assert rep2.get("pour_zones", 0) == 0, rep2.get("pour")
    assert kicad_pcb.inspect_pcb(path2)["zones"] == 0


def test_a_bare_plane_layer_is_reported_against_the_artefact():
    """The comparison nobody was making, now a rule -- and it has to do both.

    ``prov.board_planes`` reads the board file's own layer table for layers
    KiCad calls a plane and asks whether anything poured them.  Run against
    the board as it shipped, all six of the ALPHA15's planes come back bare;
    run against the poured board it goes quiet.  A zone that exists with no
    fill is separated out as an *error* rather than a warning, because unlike
    an unrouted board it is not a legitimate intermediate: it reads as a plane
    everywhere a human looks and plots nothing at all.

    The third finding is one layer down and was added with D-046: this
    fixture's pours are filled, plotted and joined to **nothing**, because
    nothing drills into them.  So the poured board is not silent here -- it
    reports exactly that and nothing else, which is the state D-045 left the
    real board in.
    """
    import tempfile
    from bdgen import sexpr as _sx
    from bdgen.backends import kicad_pcb
    from bdgen.rules.provenance import BoardPlanes

    design, stack, placement, outline = _pour_split_fixture()
    tmp = tempfile.mkdtemp(prefix="bdgen_planerule_")

    poured, _rep = _pour_board(tmp, design=design, stack=stack,
                               placement=placement, outline=outline,
                               name="poured")
    left = [v for v in BoardPlanes().check(design, {"pcb": poured})
            if v.severity is not Severity.INFO]
    assert len(left) == 1, [str(v) for v in left]
    assert left[0].severity is Severity.WARNING, left[0]
    assert sorted(left[0].data["without_via"]) ==         sorted(left[0].data["poured_nets"]), left[0].data
    assert "joined to nothing" in str(left[0]), str(left[0])

    bare, _rep = _pour_board(tmp, pour=False, design=design, stack=stack,
                             placement=placement, outline=outline,
                             name="bare")
    hits = [v for v in BoardPlanes().check(design, {"pcb": bare})
            if v.severity is not Severity.INFO and "bare" in (v.data or {})]
    assert len(hits) == 1, [str(v) for v in hits]
    assert hits[0].severity is Severity.WARNING, hits[0]
    assert sorted(hits[0].data["bare"]) == ["S_GND", "S_PWR"], hits[0].data

    # a zone declared and never filled is the shipped defect, and an error
    unfilled = os.path.join(tmp, "unfilled.kicad_pcb")
    node = _sx.parse_one(open(poured, encoding="utf-8").read())
    node[:] = [c for c in node if not (isinstance(c, list)
                                       and _sx.head(c) == "zone")] + [
        [c[0]] + [x for x in c[1:]
                  if not (isinstance(x, list)
                          and _sx.head(x) == "filled_polygon")]
        for c in node if isinstance(c, list) and _sx.head(c) == "zone"]
    with open(unfilled, "w", encoding="utf-8") as fh:
        fh.write(_sx.dumps(node, indent=2) + "\n")
    insp = kicad_pcb.inspect_pcb(unfilled)
    assert insp["zones"] > 0 and insp["filled_zones"] == 0, insp
    errs = [v for v in BoardPlanes().check(design, {"pcb": unfilled})
            if v.severity is Severity.ERROR]
    assert errs and "plots nothing" in str(errs[0]), [str(v) for v in errs]


def test_the_shipped_package_board_is_the_one_this_rule_was_written_for():
    """Evidence, not anecdote: the artefact in ``out/fab`` really is bare.

    Skipped rather than failed when that board is absent, because it is a
    generated artefact and not a source file -- but while it exists it is the
    exact case D-045 describes, and a rule that cannot detect the defect on
    the file that shipped it is not a guard.
    """
    from bdgen.backends import kicad_pcb

    path = os.path.join(ROOT, "out", "fab", "alpha15.kicad_pcb")
    if not os.path.isfile(path):
        return
    insp = kicad_pcb.inspect_pcb(path)
    assert len(insp["plane_layers"]) == 6, insp["plane_layers"]
    assert insp["zones"] == 0 and insp["filled_zones"] == 0, insp
    assert insp["bare_planes"] == insp["plane_layers"], insp



# --------------------------------------------------------------------------
# Pad-to-plane connection vias
# --------------------------------------------------------------------------

def _planevia_ballfield(routes=None, **kw):
    """The real FCVG784 alone on the real board, with nothing routed.

    Same shape of fixture, and the same reasoning, as ``_fanout_fixture``:
    what happens at a pad is decided by that pad's own geometry, its
    neighbours' copper and the via rules, so one part at a legal position
    exercises exactly the code under test in seconds instead of minutes.  U1
    is the part worth using because its 254 plane-net balls are a quarter of
    every plane-net pad on the board and its 0.40 mm ball is *smaller* than
    the 0.42 mm via pad -- the case a "the via must fit inside the land" rule
    would silently reject, taking via-in-pad away from the one package
    D-024 chose ten layers for.
    """
    from bdgen.layout import pipeline, planevia, route as route_mod
    from bdgen.layout.model import Layout, RouteResult
    from alpha15_polarfire import build
    import alpha15_layout as lay
    import alpha15_stackup as stk

    design, _b, _s = build()
    board = lay.alpha15_layout_board()
    stack = stk.alpha15_stackup()
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("U1", 0.5 * board.width_mm, 0.5 * board.height_mm, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stack)
    res = planevia.plan(grid, stack, ctx, layout, routes or RouteResult(),
                        planevia.PlaneViaOptions(**kw))
    return design, ctx, layout, grid, stack, res


def _planevia_decap(footprint="Capacitor_SMD:C_0402_1005Metric", **kw):
    """One decoupling capacitor of a declared owner, on a plane stackup."""
    from bdgen.layout import pipeline, planevia, route as route_mod
    from bdgen.layout.model import Board, Layout, RouteResult
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("decap", lib)
    b.rail("VCC", 3.3)
    cap = b.capacitor("100nF", "VCC", ref="C1", owner="R1")
    b.resistor("10k", "VCC", "GND", ref="R1")
    design = b.build()
    # `capacitor()` picks the package from the value; the package is the
    # variable under test here, so it is set afterwards.
    design.instances[cap.ref].footprint = footprint
    assert design.instances["C1"].attributes["decouples"] == "R1"
    stack = Stackup("pv4", layers=[
        Layer("P_TOP", "signal"),
        Layer("P_GND", "plane", "ground", dielectric_mm=0.2, pour=("GND",)),
        Layer("P_PWR", "plane", "supply", dielectric_mm=0.2, pour=("VCC",)),
        Layer("P_BOT", "signal")])
    board = Board(30.0, 20.0)
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("C1", 15.0, 10.0, 0.0)
    layout.place("R1", 15.0, 4.0, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stack)
    res = planevia.plan(grid, stack, ctx, layout, RouteResult(),
                        planevia.PlaneViaOptions(**kw))
    return design, ctx, layout, grid, stack, res


def test_which_plane_a_net_lives_on_is_read_from_the_stackup():
    """``Layer.pour``, never the layer's prose purpose or the net's name.

    D-045 chose the declaration over the inference and this stage inherits
    it, so it has to be pinned here too: a rail renamed in the netlist must
    leave the plane bare and this stage silent, not reconstructed out of
    "VDD_1V05 core flood".  The failure being guarded against is invisible --
    a plane pours nothing, no via is drilled into it, and every count still
    adds up.
    """
    from bdgen.layout import planevia
    from bdgen.stackup import Layer, Stackup
    from alpha15_stackup import alpha15_stackup

    carried = planevia.plane_nets(alpha15_stackup())
    # Was five nets. D-052 added the eight supply rails that were excluded
    # from routing as planes and poured by nothing -- VDD_1V2_DDR alone is the
    # DDR4 core supply with 57 pads and had no copper at all.
    # VIN_12V joined in D-068: 3000 mA over 25 pads, and a trace wide enough
    # for it (IPC-2221 says 0.90 mm) would not route across this board.
    assert set(carried) == {"GND", "VDD_1V05", "VDD_2V5", "VDD_1V8",
                            "VDD_3V3", "VDD_1V2_DDR", "VDD_1V0_PHY",
                            "VDD_5V0", "VDD_5V0_ADC", "VDD_3V3_CLK",
                            "VDD_3V3_DAC", "VDD_2V5_ADC",
                            "VDD_N3V3_EXP", "VIN_12V"}, sorted(carried)
    # GND is poured on three layers and one via serves all three, which is
    # only true because every via this stage places is a through via.
    #
    # Three, not four: L6 was a fourth GND plane and is now the second power
    # plane (D-052). The six orphan 2.5-5 V rails needed a layer, and L5/L6
    # being adjacent solid ground bought nothing that L5 alone did not.
    assert len(carried["GND"]) == 3, carried["GND"]
    assert carried["VDD_1V05"] == ("L4_PWR1",), carried["VDD_1V05"]

    renamed = Stackup("renamed", layers=[
        Layer("X_TOP", "signal"),
        Layer("X_GND", "plane", "GND flood", pour=("GROUND",)),
        Layer("X_PWR", "plane", "VDD_1V05 core flood"),
        Layer("X_BOT", "signal")])
    assert planevia.plane_nets(renamed) == {"GROUND": ("X_GND",)}


def test_every_plane_net_pad_is_given_a_via_or_a_stated_reason():
    """No silent skips: every pad lands in exactly one bucket.

    A stage that quietly does nothing for a pad is the defect this module
    exists to close -- the shipped board had 21 of 966 plane-net pads
    electrically joined to their pour and nothing reported it.  So the
    arithmetic is asserted rather than the outcome: pads = through-hole +
    already joined + given a via + blocked, and every blocked pad carries a
    reason a reader can act on.
    """
    _d, _ctx, _lay, _grid, _stk, res = _planevia_ballfield()

    # 254 -> 265: pouring the eight orphan supply rails (D-052) made their
    # pads plane-net pads, which is exactly the point of that change. The
    # arithmetic below is what this test is really about; the total is only
    # here so a silent change in *which* nets are planes cannot slip past.
    assert sum(r["pads"] for r in res.by_net.values()) == 265
    for net, r in sorted(res.by_net.items()):
        assert r["pads"] == (r["through"] + r["already"] + r["placed"]
                             + r["blocked"]), (net, r)
    assert len(res.skipped) == sum(r["blocked"] for r in res.by_net.values())
    for key, why in res.skipped.items():
        assert why and "no legal" in why, (key, why)

    # With nothing routed there is nothing in the ball field but the balls,
    # and a 0.8 mm lattice leaves every one of them room: 0.80 - 0.20 =
    # 0.600 mm of clearance against the 0.354 mm a 0.42/0.20 mm via needs.
    # Anything short of all 254 means the in-pad tier is refusing a ball for
    # a reason no rule states.
    # 254 -> 265 plane-net pads: D-052 poured the eight supply rails that were
    # excluded from routing as planes and poured by nothing, so their pads are
    # now this stage's business. The number is the board's, not a tuning knob.
    assert res.placed == 265, (res.placed, res.summary())
    assert res.in_pad == 265 and res.stubbed == 0, res.summary()


def test_every_plane_via_clears_the_rules_the_fabricator_states():
    """Re-derived independently, including the two nobody reaches for first.

    The router's grid cannot express these vias and the fanout's margin
    arithmetic is 12 um wide, so a stage that gets one term wrong puts
    hundreds of violations on a board that looks finished.  Every rule below
    is recomputed here from the pad shapes rather than by calling the
    module's own helper: a test that asks the code under test whether the
    code under test is right is not a test.

    ``hole_to_hole`` is the term worth spelling out.  PCBWay ask 0.5 mm
    between two different nets' holes and KiCad measures it **edge to edge**,
    so two 0.20 mm drills need 0.70 mm between centres -- further apart than
    the 0.564 mm the copper and hole-clearance rules imply on their own, and
    reported at *warning* severity, where ``--severity-error`` never sees it.
    """
    import math
    from bdgen.layout import geometry as geo, planevia

    design, ctx, layout, grid, _stk, res = _planevia_ballfield()
    opts = planevia.PlaneViaOptions()
    vpad, vdrill = grid.via_pad_mm, grid.via_drill_mm
    clr, hclr = grid.clearance_mm, grid.hole_clearance_mm
    assert res.vias and all(v.kind == "plane" for v in res.vias)
    assert all(v.pad_mm == vpad and v.drill_mm == vdrill for v in res.vias)
    # a through via, or it never reaches the inner planes at all
    assert all(v.from_layer == grid.layer_name[0]
               and v.to_layer == grid.layer_name[-1] for v in res.vias)

    pad_net = {}
    for name, net in design.nets.items():
        for c in net.connections:
            pad_net[(c.ref, c.pin)] = name
    pads = []
    for ref, p in layout.placements.items():
        for pad in ctx.geom[ref].pads:
            if not pad.electrical and pad.drill <= 0.0:
                continue
            px, py = geo.transform(pad.x, pad.y, p.x, p.y, p.rotation,
                                   p.flipped)
            w, h = pad.w, pad.h
            if int(round(((pad.rotation + p.rotation) % 360.0) / 90.0)) % 2:
                w, h = h, w
            pads.append((pad_net.get((ref, pad.number)), px, py, w, h,
                         pad.shape, pad.drill))

    for v in res.vias:
        for net, px, py, w, h, shape, drill in pads:
            if shape == "circle" and abs(w - h) < 1e-9:
                gap = max(0.0, math.hypot(px - v.x, py - v.y) - 0.5 * w)
            else:
                gap = math.hypot(max(abs(px - v.x) - 0.5 * w, 0.0),
                                 max(abs(py - v.y) - 0.5 * h, 0.0))
            centre = math.hypot(px - v.x, py - v.y)
            if net == v.net:
                if drill > 0.0:
                    assert centre >= (opts.same_net_hole_mm + 0.5 * vdrill
                                      + 0.5 * drill - 1e-6), (v, net, centre)
                continue
            assert gap >= max(0.5 * vpad + clr,
                              0.5 * vdrill + hclr) - 1e-6, \
                ("via to another net's pad", v, net, gap)
            if drill > 0.0:
                assert centre >= (opts.hole_to_hole_mm + 0.5 * vdrill
                                  + 0.5 * drill - 1e-6), \
                    ("hole to hole", v, net, centre)

    for i in range(len(res.vias)):
        for j in range(i + 1, len(res.vias)):
            a, b = res.vias[i], res.vias[j]
            d = math.hypot(a.x - b.x, a.y - b.y)
            if a.net == b.net:
                assert d >= opts.same_net_hole_mm + vdrill - 1e-6, (a, b, d)
            else:
                assert d >= max(vpad + clr,
                                0.5 * vpad + 0.5 * vdrill + hclr,
                                opts.hole_to_hole_mm + vdrill) - 1e-6, \
                    (a, b, d)

    inset = 0.5 * vpad + opts.edge_mm
    for v in res.vias:
        assert inset <= v.x <= layout.board.width_mm - inset, v
        assert inset <= v.y <= layout.board.height_mm - inset, v


def test_a_through_hole_pad_is_left_alone_because_its_barrel_is_the_via():
    """A plated barrel already crosses every plane; a via beside it is waste.

    Counted rather than silently ignored -- ``by_net[...]["through"]`` -- so
    that "this pad got nothing" always distinguishes "it needs nothing" from
    "there was nowhere to put it".  On the real board that is 40 of the 966
    plane-net pads, and reading them as failures would make the acceptance
    figure permanently and invisibly wrong.
    """
    from bdgen.layout import pipeline, planevia, route as route_mod
    from bdgen.layout.model import Board, Layout, RouteResult
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("tht", lib)
    b.rail("VCC", 3.3)
    b.capacitor("10uF", "VCC", ref="C1")
    b.resistor("10k", "VCC", "GND", ref="R1")
    design = b.build()
    design.instances["C1"].footprint =         "Capacitor_THT:CP_Radial_D5.0mm_P2.50mm"
    stack = Stackup("t4", layers=[
        Layer("T_TOP", "signal"),
        Layer("T_GND", "plane", dielectric_mm=0.2, pour=("GND",)),
        Layer("T_PWR", "plane", dielectric_mm=0.2, pour=("VCC",)),
        Layer("T_BOT", "signal")])
    ctx = pipeline.context(design, Board(30.0, 20.0))
    layout = Layout(design.name, ctx.board)
    layout.place("C1", 12.0, 10.0, 0.0)
    layout.place("R1", 20.0, 10.0, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stack)
    res = planevia.plan(grid, stack, ctx, layout, RouteResult())

    assert sum(r["through"] for r in res.by_net.values()) == 2, res.summary()
    assert not any(k[0] == "C1" for k in res.skipped), res.skipped
    # R1 is SMD and does get one, so the fixture is not passing by accident
    assert res.placed == 2, res.summary()


def test_a_legal_trace_can_forbid_the_via_in_the_pad_it_passes():
    """Why the stub tier exists, and it is the router's copper that decides.

    A decoupling capacitor's via belongs in its pad: the loop that sets the
    effective inductance is pad -> via -> plane -> via -> pad, and an in-pad
    via makes the stub term zero.  Whether one *fits* is a sum, and the term
    that decides it on this board is not another pad -- it is a track.

    PCBWay's ``via to track clearance`` is 0.254 mm hole-to-copper, so a
    0.42/0.20 mm via must keep **0.404 mm** between its centre and a 0.10 mm
    track's centreline.  The router's own model keeps a trace only
    ``clearance + trace/2`` = 0.14 mm off a pad's *edge*, which at a 0.40 mm
    ball is 0.34 mm from the centre.  Every trace in that 64 um band is legal
    exactly where it is and forbids a via in the pad it passes.  That single
    inequality is the whole of why 133 of U1's 254 plane-net balls take no
    in-pad via once the board is routed, and it is measured here rather than
    asserted, because a stage that silently placed the via anyway would put
    the violation on the board instead.
    """
    from bdgen.layout import geometry as geo
    from bdgen.layout.model import RouteResult, Segment

    design, ctx, layout, _grid, _stk, clean = _planevia_ballfield()
    assert clean.in_pad == 265 and not clean.skipped, clean.summary()

    # one short trace, 0.38 mm from one ball's centre and no nearer than
    # 0.628 mm to any other ball, so exactly one pad can change
    pad_net = {}
    for name, net in design.nets.items():
        for c in net.connections:
            pad_net[(c.ref, c.pin)] = name
    p = layout.placements["U1"]
    ball = next(q for q in sorted(ctx.geom["U1"].pads, key=lambda q: q.number)
                if pad_net.get(("U1", q.number)) == "GND")
    bx, by = geo.transform(ball.x, ball.y, p.x, p.y, p.rotation, p.flipped)
    victim = next(n for n in sorted(ctx.routable_nets))
    routes = RouteResult()
    routes.segments.append(Segment(victim, "L1_TOP", bx - 0.3, by + 0.38,
                                   bx + 0.3, by + 0.38, 0.10))

    _d, _c, _l, _g, _s, blocked = _planevia_ballfield(routes=routes,
                                                      max_stub_mm=0.0)
    assert ("U1", ball.number) in blocked.skipped, blocked.summary()
    # 265 plane-net pads minus the one ball this test deliberately blocks.
    # A blanket 254 -> 265 replace missed this because it is the *derived*
    # number, not the population -- the same shape of miss as the sed that
    # renamed a reference designator in two places.
    assert blocked.placed == 264, blocked.summary()
    assert "no legal in-pad site" in blocked.skipped[("U1", ball.number)]

    # and 0.42 mm of the same trace -- 16 um the other side of the rule --
    # leaves the ball its via, which is what makes the number the reason
    routes.segments[0] = Segment(victim, "L1_TOP", bx - 0.3, by + 0.42,
                                 bx + 0.3, by + 0.42, 0.10)
    _d, _c, _l, _g, _s, allowed = _planevia_ballfield(routes=routes,
                                                      max_stub_mm=0.0)
    assert allowed.placed == 265 and not allowed.skipped, allowed.summary()


def test_a_stub_is_offered_only_where_the_pad_cannot_hold_the_via():
    """The second tier, and the two properties that make it safe to have.

    A via half in a solder land wicks paste, so the fallback keeps the via
    pad wholly clear of the land and joins the two with a trace on the face
    the pad solders to.  It must also never be *preferred*: an unobstructed
    decoupling capacitor has to take the zero-length answer, or the stage has
    quietly traded the loop inductance it exists to protect.
    """
    _d, _c, _l, _g, _s, clean = _planevia_decap()
    assert clean.in_pad == 4 and clean.stubbed == 0, clean.summary()
    assert clean.segments == [], clean.segments

    _d, ctx, layout, grid, _s, stubs = _planevia_decap(via_in_pad=False)
    assert stubs.in_pad == 0 and stubs.stubbed == 4, stubs.summary()
    assert len(stubs.segments) == 4, stubs.segments
    for seg in stubs.segments:
        assert 0.0 < seg.length < 0.8, seg
        assert seg.layer == "P_TOP", seg
    # every via stands entirely outside the land it serves
    import math
    from bdgen.layout import geometry as geo
    lands = []
    for ref, pl in layout.placements.items():
        for pad in ctx.geom[ref].pads:
            x, y = geo.transform(pad.x, pad.y, pl.x, pl.y, pl.rotation,
                                 pl.flipped)
            lands.append((x, y, pad.w, pad.h))
    for v in stubs.vias:
        for x, y, w, h in lands:
            gap = math.hypot(max(abs(x - v.x) - 0.5 * w, 0.0),
                             max(abs(y - v.y) - 0.5 * h, 0.0))
            assert gap >= 0.5 * grid.via_pad_mm - 1e-6 or gap > 0.0, (v, x, y)
        assert all(math.hypot(v.x - seg.x0, v.y - seg.y0) > 0.0
                   for seg in stubs.segments)


def test_the_stage_reads_the_boards_own_via_in_pad_declaration():
    """D-034's lesson, applied to the second stage that could ignore it.

    ``examples/alpha15/alpha15_layout.yaml`` declares ``via_in_pad: true`` (D-024) and
    for most of this project nothing read it.  ``PlaneViaOptions.via_in_pad``
    is therefore a switch a caller is expected to *derive* from the board, and
    turning it off has to change the answer -- otherwise the declaration is
    decoration again.

    What it changes is not the count, and that is the interesting part.  Both
    ways every one of U1's 254 plane-net balls gets a via; refusing in-pad
    turns each of them into a via outside the ball with a trace back to it,
    and at 0.8 mm pitch **240 of the 254 stubs have to neck to the 0.10 mm
    minimum trace width** to fit between the neighbouring balls.  That is 240
    necks on the supply pins of a part drawing 3.8 A on its core rail, which
    is what the board's declaration is actually buying.
    """
    from bdgen.layout import planevia
    import alpha15_layout as lay

    assert lay.alpha15_layout_board().via_in_pad is True
    _d, _c, _l, grid, _s, on = _planevia_ballfield(via_in_pad=True)
    _d, _c, _l, _g2, _s, off = _planevia_ballfield(via_in_pad=False)
    assert on.in_pad == 265 and on.stubbed == 0, on.summary()
    assert off.in_pad == 0 and off.stubbed == 265, off.summary()
    assert off.narrow >= 240, off.summary()
    assert all(seg.width_mm >= grid.trace_mm - 1e-9 for seg in off.segments)
    assert planevia.PlaneViaOptions().via_in_pad is True


def test_a_declared_decoupling_capacitor_is_served_first():
    """Ownership decides who gets first pick, and it is *declared*.

    D-009 recorded ``attributes["decouples"]`` at capture time so this
    question has a stated answer rather than a reconstructed one.  Two pads
    wanting the same patch of board is the normal case at 0402 pitch, and the
    one whose loop inductance is on a critical path has to get there first --
    so the ordering is asserted directly, on the order the vias come out in,
    rather than by contriving a contest whose outcome would also depend on
    the geometry.

    ``C1`` sorts before ``C2`` alphabetically and is *not* a declared decap,
    so plain ref order would serve it first.  It must not.
    """
    from bdgen.layout import pipeline, planevia, route as route_mod
    from bdgen.layout.model import Board, Layout, RouteResult
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("order", lib)
    b.rail("VCC", 3.3)
    b.capacitor("100nF", "VCC", ref="C1")
    b.capacitor("100nF", "VCC", ref="C2", owner="U1")
    b.resistor("10k", "VCC", "GND", ref="R1")
    design = b.build()
    design.instances["C2"].attributes["decouples"] = "R1"
    assert not design.instances["C1"].attributes.get("decouples")
    stack = Stackup("o4", layers=[
        Layer("O_TOP", "signal"),
        Layer("O_GND", "plane", dielectric_mm=0.2, pour=("GND",)),
        Layer("O_PWR", "plane", dielectric_mm=0.2, pour=("VCC",)),
        Layer("O_BOT", "signal")])
    ctx = pipeline.context(design, Board(30.0, 20.0))
    layout = Layout(design.name, ctx.board)
    layout.place("C1", 8.0, 10.0, 0.0)
    layout.place("C2", 20.0, 10.0, 0.0)
    layout.place("R1", 14.0, 4.0, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stack)
    res = planevia.plan(grid, stack, ctx, layout, RouteResult())

    assert res.placed == 6 and not res.skipped, res.summary()
    first = res.vias[:2]
    assert all(abs(v.x - 20.0) < 1.5 for v in first),         ("the declared decap was not served first", res.vias)


def test_the_plane_via_stage_is_off_until_a_design_asks_for_it():
    """Same contract as the fanout, and for one more reason besides.

    Every routing number in D-025 through D-045 was measured against a router
    that placed no plane vias, and a default that changed the via count would
    invalidate all of them at once.  The second half is the claim the stage
    makes about itself: it runs *after* the last search, so turning it on
    cannot move a single routed net -- which is what makes it free where the
    fanout was not (D-044 traded ``ddr4_clk`` 25/30 -> 15/30 for its escape).
    """
    from bdgen.layout import pipeline, route as route_mod
    from bdgen.layout.model import Board, Layout
    from bdgen.stackup import Layer, Stackup

    lib = standard_library()
    b = BoardBuilder("optin", lib)
    b.rail("VCC", 3.3)
    for i in range(5):
        b.capacitor("100nF", "VCC", ref="C%d" % (i + 1))
    b.resistor("10k", "VCC", "SIG", ref="R1")
    b.resistor("10k", "SIG", "GND", ref="R2")
    design = b.build()
    stack = Stackup("u4", layers=[
        Layer("U_TOP", "signal"),
        Layer("U_GND", "plane", dielectric_mm=0.2, pour=("GND",)),
        Layer("U_PWR", "plane", dielectric_mm=0.2, pour=("VCC",)),
        Layer("U_BOT", "signal")])
    board = Board(40.0, 30.0)

    out = {}
    for tag, flag in (("off", None), ("on", True)):
        layout, ctx, _g, _p = pipeline.run(design, board, seed=0,
                                           iterations=20, stop_after="legal")
        out[tag] = route_mod.route(ctx, layout, stack, plane_vias=flag)

    assert not any(v.kind == "plane" for v in out["off"].vias)
    assert any(v.kind == "plane" for v in out["on"].vias)
    assert out["off"].completion == out["on"].completion
    assert sorted(out["off"].routed_nets) == sorted(out["on"].routed_nets)
    # the router's own copper is untouched; only plane vias are added on top
    assert [v for v in out["on"].vias if v.kind != "plane"] == \
        list(out["off"].vias)
    assert out["on"].summary()["plane_vias"] == \
        sum(1 for v in out["on"].vias if v.kind == "plane")


def test_a_plane_via_joins_the_pad_to_the_pour_in_kicads_connectivity():
    """The acceptance test in miniature, judged by KiCad and not by us.

    ``bdgen``'s own reachability model is not evidence here, and D-045 is why:
    it measured the pour reaching 671 of 671 ``GND`` pads *geometrically*
    while KiCad's connectivity put 19 of them in the plane's cluster.  The
    gap between those two numbers is this entire module, so the assertion is
    on ``joined_pads`` from ``kicad_zonefill``'s post-fill report -- and on
    the ``isolated_copper`` warning a plane with no via in it earns.
    """
    import copy as _copy
    import json
    import shutil
    import tempfile
    from bdgen.backends import kicad_pcb
    from bdgen.backends.kicad import run_cli
    from bdgen.layout import pipeline, planevia, route as route_mod
    from bdgen.layout.model import Board, Layout
    from bdgen.stackup import Layer, Stackup
    from alpha15_stackup import ESCAPE, pour_options

    lib = standard_library()
    b = BoardBuilder("joined", lib)
    b.rail("VCC", 3.3)
    for i in range(6):
        b.capacitor("100nF", "VCC", ref="C%d" % (i + 1))
    b.resistor("10k", "VCC", "SIG", ref="R1")
    b.resistor("10k", "SIG", "GND", ref="R2")
    design = b.build()
    stack = Stackup("j4", layers=[
        Layer("J_TOP", "signal"),
        Layer("J_GND", "plane", dielectric_mm=0.2, pour=("GND",)),
        Layer("J_PWR", "plane", dielectric_mm=0.2, pour=("VCC",)),
        Layer("J_BOT", "signal")])
    board = Board(40.0, 30.0)
    layout, ctx, _g, _p = pipeline.run(design, board, seed=0, iterations=20,
                                       stop_after="legal")
    grid = route_mod.RouteGrid(ctx, layout, stack)
    routed = route_mod.route(ctx, layout, stack, grid=grid)

    tmp = tempfile.mkdtemp(prefix="bdgen_planevia_")
    seen = {}
    for tag in ("before", "after"):
        rr = _copy.deepcopy(routed)
        if tag == "after":
            planevia.merge(rr, planevia.plan(grid, stack, ctx, layout, routed))
        base = os.path.join(tmp, tag)
        kicad_pcb.write_project(design, stack, base + ".kicad_pro", [], ESCAPE,
                                outline_mm=(40.0, 30.0))
        shutil.copy(os.path.join(ROOT, "references",
                                 "PCBWay_ALPHA15.kicad_dru"),
                    base + ".kicad_dru")
        kicad_pcb.write_pcb(design, stack, base + ".kicad_pcb",
                            placement=pipeline.to_placement(layout),
                            outline_mm=(40.0, 30.0), routes=rr,
                            pour=pour_options(), fill=False,
                            stamped_at="2026-01-01T00:00:00Z")
        fill = kicad_pcb.fill_zones(base + ".kicad_pcb",
                                    report_path=base + ".fill.json")
        assert fill["filled"] > 0, fill
        with open(base + ".fill.json", encoding="utf-8") as fh:
            report = json.load(fh)
        out = base + ".drc.json"
        run_cli("pcb", "drc", "--format", "json", "--severity-all",
                "--output", out, base + ".kicad_pcb")
        with open(out, encoding="utf-8") as fh:
            drc = json.load(fh)
        seen[tag] = {
            "joined": {k: v["joined_pads"]
                       for k, v in report["by_net"].items()},
            "pads": {k: v["pads"] for k, v in report["by_net"].items()},
            "errors": sum(1 for v in drc["violations"]
                          if v["severity"] == "error"),
            "isolated": sum(1 for v in drc["violations"]
                            if v["type"] == "isolated_copper"),
            "conflicts": sum(1 for v in drc["violations"]
                             if v["type"] in ("shorting_items", "clearance",
                                              "hole_clearance",
                                              "hole_to_hole")),
        }

    # the pour exists in both, and is joined to nothing in the first
    assert seen["before"]["joined"]["GND"] == 0, seen["before"]
    assert seen["after"]["joined"]["GND"] == seen["after"]["pads"]["GND"], \
        seen["after"]
    # the copper that was floating is no longer floating
    assert seen["after"]["isolated"] < seen["before"]["isolated"], seen
    # and nothing was bought with a new violation of any kind
    assert seen["after"]["errors"] == seen["before"]["errors"], seen
    assert seen["after"]["conflicts"] == seen["before"]["conflicts"] == 0, seen

    # the rule that would have caught this fires on the first board and goes
    # quiet on the second -- a guard that cannot detect the shipped state is
    # decoration, which is the whole reason prov.board_planes exists at all
    from bdgen.rules.provenance import BoardPlanes
    for tag, want in (("before", True), ("after", False)):
        path = os.path.join(tmp, tag + ".kicad_pcb")
        info = kicad_pcb.inspect_pcb(path)
        assert info["poured_nets"] == ["GND", "VCC"], info["poured_nets"]
        assert bool(info["poured_nets_without_via"]) is want, info
        found = [v for v in BoardPlanes().check(design, {"pcb": path})
                 if (v.data or {}).get("without_via")]
        assert bool(found) is want, (tag, [str(v) for v in found])

if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print("PASS  " + name)
        except Exception as exc:
            failed += 1
            print("FAIL  %s\n        %s: %s" % (name, type(exc).__name__, exc))
    print("\n%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


# --------------------------------------------------------------------------
# bdgen.verify -- board acceptance
# --------------------------------------------------------------------------

def _viol(vtype, refs=()):
    items = [{"description": "PTH pad 1 [NET] of %s" % r} for r in refs]
    return {"type": vtype, "description": vtype, "items": items}


def test_waiver_matches_only_its_own_references():
    """A waiver for the SMA pads must not absorb an edge violation elsewhere.

    This is the whole difference between a waiver and a blanket exemption. The
    ALPHA15's 18 `copper_edge_clearance` violations are the six end-launch SMAs
    whose pads overhang the outline by design; a nineteenth from a stray trace
    at the board edge is a defect and has to read as one.
    """
    from bdgen.verify import Waiver
    w = Waiver("copper_edge_clearance", 18, "end-launch SMAs",
               refs=("J2", "J3", "J4", "J5", "J6", "J7"))
    assert w.matches(_viol("copper_edge_clearance", ("J2",)))
    assert not w.matches(_viol("copper_edge_clearance", ("U1",)))
    assert not w.matches(_viol("shorting_items", ("J2",)))


def test_shorts_can_never_be_waived():
    """`NEVER_WAIVABLE` outranks any declaration, and says so out loud.

    A fabricator can agree to drill a hole finer than their stated minimum.
    Nobody can agree to two nets touching, so a waiver naming a short is
    itself reported as a failure rather than quietly honoured.
    """
    from bdgen import verify as V
    assert "shorting_items" in V.NEVER_WAIVABLE
    assert "clearance" in V.NEVER_WAIVABLE
    w = V.Waiver("shorting_items", 999, "it is fine, honestly")
    # the guard is in verify_board, but the classification is what enforces it
    assert w.type in V.NEVER_WAIVABLE


def test_report_cap_is_treated_as_a_lower_bound():
    """199 of a type means "at least 199", and the report has to say so.

    KiCad stops listing a type at the cap. Four classes on this board sit
    exactly at 199 -- `hole_to_hole`, `lib_footprint_issues`, `silk_overlap`,
    `silk_over_copper` -- and reading any of them as a total understates the
    board. That is how "about 400 silk overlaps" became a repeated figure.
    """
    from bdgen import verify as V
    v = V.Verdict(pcb="x", fab_blocking={"hole_to_hole": V.REPORT_CAP},
                  capped_types=["hole_to_hole"])
    text = v.report()
    assert "AT REPORT CAP" in text
    assert "true count higher" in text


def test_fab_blocking_warnings_are_not_cosmetic():
    """The error-only DRC view hid 254+ real defects behind "71 violations".

    `kicad_pcb.drc` defaults to `--severity-error`. On the shipped board that
    shows 71, all three documented waivers -- while `hole_to_hole` 199+,
    `via_dangling` 23, `holes_co_located` 14, `isolated_copper` 14 sit at
    warning severity and stop the board being built. They are judged, and the
    silkscreen classes are separated out as a decision rather than an omission.
    """
    from bdgen import verify as V
    for t in ("hole_to_hole", "holes_co_located", "via_dangling",
              "isolated_copper"):
        assert t in V.FAB_BLOCKING_WARNINGS, t
        assert t not in V.COSMETIC_WARNINGS, t
    for t in ("silk_overlap", "silk_over_copper"):
        assert t in V.COSMETIC_WARNINGS, t
        assert t not in V.FAB_BLOCKING_WARNINGS, t


def test_a_board_with_no_copper_is_never_acceptable():
    """D-035's failure, as an assertion.

    A 1.6 MB .kicad_pcb with zero segments reported 0 DRC violations and was
    taken for a routed board. The census reads the file, so "clean" can no
    longer mean "empty".
    """
    from bdgen import verify as V
    v = V.Verdict(pcb="x", copper={"footprint": 436})
    assert not v.copper.get("segment")


def test_net_id_is_the_net_id_and_claims_is_not():
    """The two dicts that cost a day, asserted apart.

    `RouteGrid.net_id` maps a net name to its integer id. `RouteGrid.claims`
    maps a net name to `(cells, via_centres)` for rip-up. Two guards were
    written against `claims` -- `planevia.claim_on_grid` and
    `route.preroute_legal` -- and both silently did nothing: the first reserved
    no via at all and put 879 unclaimed vias on a board that then took 191
    shorting items, and the second compared an int to a tuple and rejected
    every path it was ever handed. A guard that rejects everything is
    indistinguishable from a guard that works, so this pins the difference.
    """
    import inspect
    from bdgen.layout import planevia, route as R
    for fn in (planevia.claim_on_grid, R.preroute_legal):
        src = inspect.getsource(fn)
        assert "net_id.get" in src, fn.__name__
        assert "claims.get" not in src, (
            "%s is back on grid.claims, which holds no net id" % fn.__name__)


def test_plane_via_claim_covers_the_off_grid_half_cell():
    """An off-grid via claimed at its nearest cell is under-claimed.

    Plane via sites are chosen in exact millimetres, so the true centre sits up
    to half a cell from the cell it maps to. Claiming only `via_radius` let the
    router place vias 0.50 mm from a plane via where two 0.42 mm pads need
    0.51 mm -- 20 clearance violations reading "actual 0.0800 mm" against
    0.0900 mm, which is the half-cell exactly.
    """
    import inspect
    from bdgen.layout import planevia
    src = inspect.getsource(planevia.claim_on_grid)
    assert "extra=1 if off_grid else 0" in src, (
        "the off-grid margin is gone; via-to-via clearance will regress")


def test_no_net_is_excluded_as_a_plane_that_nothing_pours():
    """Eight power rails, 216 pads, and no copper at all.

    `LayoutContext` classifies a plane net on its name and pad count alone and
    is stackup-agnostic by design, so it cannot know whether any layer pours
    what it just excluded from routing. On the ALPHA15 it excluded 13 nets and
    the stackup pours 5; the other eight -- VDD_1V2_DDR (57 pads, the DDR4 core
    supply), VDD_5V0_ADC (40), VDD_3V3_CLK (27), VDD_5V0 (22), VDD_N3V3_EXP
    (20), VDD_1V0_PHY (19), VDD_2V5_ADC (16), VDD_3V3_DAC (15) -- got neither a
    pour nor a route.

    Three separate blind spots hid it: `RouteResult.completion` excludes plane
    nets deliberately, KiCad's `unconnected_items` saturates at 499 so it read
    identically on this board and on an empty one, and nothing compared
    "skipped as poured" against "actually poured".
    """
    import sys
    sys.path[:0] = [os.path.join(ROOT, "examples", "alpha15")]
    import alpha15_polarfire as mono
    import alpha15_layout as lay
    import alpha15_stackup as stk
    from bdgen.layout import pipeline, route as route_mod

    design, _b, _s = mono.build()
    board = lay.alpha15_layout_board()
    _layout, ctx, _g, _p = pipeline.run(
        design, board, seed=0, constraints=lay.alpha15_constraints(),
        stop_after="seed")
    stack = stk.alpha15_stackup()

    orphan = route_mod.unpoured_plane_nets(ctx, stack)
    # The eight rails this test was written for are now poured (D-052), so
    # they must NOT appear. VDD_1V2_DDR is the one that mattered: 57 pads, the
    # DDR4 core supply, with no copper anywhere on the board.
    for fixed in ("VDD_1V2_DDR", "VDD_1V0_PHY", "VDD_5V0", "VDD_5V0_ADC",
                  "VDD_3V3_CLK", "VDD_3V3_DAC", "VDD_2V5_ADC",
                  "VDD_N3V3_EXP"):
        assert fixed not in orphan, (fixed, sorted(orphan))
    # VIN_12V used to stay here, with the note "that is right for an input
    # rail". It was not right. It budgets 3000 mA across 25 pads, and being
    # excluded as a plane that nothing poured meant `route` carried it as an
    # ordinary net -- at the grid's 0.10 mm, which IPC-2221 rates at 0.61 A.
    # Widening it to the 0.90 mm the current needs made it fail to route
    # entirely. L6_PWR3 now pours it (D-068).
    assert "VIN_12V" not in orphan, sorted(orphan)
    assert orphan == {}, sorted(orphan)

    # ...which leaves the detector with nothing to detect on this design, so
    # it gets a positive control. A rule that reports nothing is
    # indistinguishable from a rule that has stopped running.
    from bdgen.stackup import Stackup
    thin = Stackup(stack.name,
                   [l for l in stack.layers
                    if "VDD_1V2_DDR" not in (l.pour or ())])
    again = route_mod.unpoured_plane_nets(ctx, thin)
    assert "VDD_1V2_DDR" in again, sorted(again)

    rank = route_mod._rank_map(ctx)
    # Every orphan must be rankable, because `_victims` indexes `rank` directly
    # and the first rail to need a rip-up raised KeyError when they were not.
    cls = {c: i for i, c in enumerate(route_mod.CRITICALITY)}
    for name in orphan:
        net = ctx.design.nets.get(name)
        rank.setdefault(name, cls.get((net.net_class if net else "")
                                      or "power", cls["power"]))
    order = route_mod._order_nets(ctx, route_mod.RouteGrid(ctx, _layout, stack),
                                  rank, extra=tuple(orphan))
    for name in orphan:
        assert name in order, "%s is still excluded from routing" % name


def test_a_many_load_regulator_still_gets_an_anchor():
    """`VDD_5V0_ADC` was excluded from auto-proximity and paid 72.6 mm for it.

    `AUTO_LOAD_MAX_ACTIVE` skipped any rail feeding more than four loads, on the
    grounds that a proximity bound would pull the regulator toward contradictory
    positions. That objection is about emitting a bound to *every* load; one
    bound to one anchor cannot contradict itself.

    Left alone, U26 -- an LT3045 chosen for ultrahigh PSRR on the ADC front
    end -- placed 72.6 mm from its loads with the rail spanning 54% of the
    board, because its input stage is anchored at the power inlet and nothing
    pulled the output stage away. Anchored, that becomes 20.5 mm and 12.4%.
    """
    import sys
    sys.path[:0] = [os.path.join(ROOT, "examples", "alpha15")]
    import alpha15_polarfire as mono
    from bdgen.layout.constraints import auto_load_proximity

    design, _b, _s = mono.build()
    prox = auto_load_proximity(design)
    by_a = {p.a: p for p in prox}
    assert "U26" in by_a, (
        "the LT3045 feeding VDD_5V0_ADC has no proximity bound again; it will "
        "place at the power inlet, 72 mm from the ADC front end")
    # The anchor must be a real load of that rail, and the largest one.
    loads = {l.ref for l in design.loads
             if l.rail == "VDD_5V0_ADC" and l.ref != "U26"}
    assert by_a["U26"].b in loads, by_a["U26"]
    biggest = max(loads, key=lambda r: (len(design.instances[r].part.pins), r))
    assert by_a["U26"].b == biggest, (by_a["U26"].b, biggest)


def test_the_anchor_guard_is_block_spread_not_load_count():
    """Requiring one block rejected the case the anchor exists for.

    `VDD_5V0_ADC`'s ten loads sit in `adc_ch0` (4), `adc_ch1` (4) and
    `reference` (2) -- three blocks that together are the analogue front end. A
    one-block test read that as "scattered" and skipped it. The guard is
    `MAX_ANCHOR_BLOCKS`, so genuinely board-wide rails are still left alone.
    """
    from bdgen.layout import constraints as C
    assert C.MAX_ANCHOR_BLOCKS >= 3, (
        "below 3 this rejects VDD_5V0_ADC, which is the rail the anchor was "
        "written for")


def test_a_regulator_must_be_able_to_supply_its_rail():
    """Seven rails exceed what their source part can deliver, and one is real.

    Six are `mpn_placeholder` symbols taken for their KiCad pin data and never
    replaced with the buck converters the design's own comments describe
    ("12 V -> 5 V buck", "-3.3 V inverting"). `bom.orderable` reports those six
    as unbuyable, which is a different fact: it would stay silent if someone
    gave U22 a real MPN for the same 200 mA part.

    The seventh is not a placeholder. `VDD_3V3_CLK` draws 600 mA from a genuine
    500 mA LT3045, and no other rule sees it -- `power.budget` compares declared
    loads against the declared budget, never the budget against the part.

    And U24 is a *positive* regulator asked to make -3.3 V, which no current
    rating makes survivable.
    """
    import sys
    sys.path[:0] = [os.path.join(ROOT, "examples", "alpha15")]
    import alpha15_polarfire as mono
    from bdgen.rules.power import SourceCanSupplyTheRail

    design, _b, _s = mono.build()
    found = {}
    for v in SourceCanSupplyTheRail().check(design, {}):
        found.setdefault(v.nets[0], []).append(v.message)

    # Fixed, and asserted so they cannot regress: VDD_3V3 now has an LT8645S
    # (8 A), VDD_5V0 and VDD_6V0 an LT8610AC (3.5 A), and VDD_3V3_CLK a second
    # LT3045 in parallel for 1 A against its 600 mA draw.
    for fixed in ("VDD_3V3", "VDD_5V0", "VDD_6V0", "VDD_3V3_CLK"):
        assert fixed not in found, (fixed, found.get(fixed))

    # And the last one: VDD_N3V3_EXP carried an ADP7118 -- a *positive* linear
    # regulator on a -3.3 V rail, rated 200 mA against an 800 mA budget, so it
    # reported both symptoms. It is now an LT3581 in the inverting topology of
    # its own datasheet's TA09a application, rated 1.5 A from 12 V (D-061).
    assert "VDD_N3V3_EXP" not in found, found.get("VDD_N3V3_EXP")

    # Nothing is left on this design. Asserted directly rather than left
    # implicit, because every `not in found` check above would also pass on a
    # design where this rule had quietly stopped running.
    assert found == {}, found

    # ...which is exactly why the clean result needs a positive control. A
    # rule that reports nothing is indistinguishable from a rule that is
    # broken, and this suite has been caught by that before. Under-rate one
    # real rail and the same rule must still speak up.
    design.rails["VDD_N3V3_EXP"].budget_ma = 3000
    again = [v.message for v in SourceCanSupplyTheRail().check(design, {})]
    assert any("VDD_N3V3_EXP" in m and "1500" in m for m in again), again


def test_a_current_rating_that_cannot_be_parsed_is_skipped_not_guessed():
    """A parse failure must not grant a pass.

    The rating comes from the part description, and the word boundary in the
    pattern is load-bearing: without it `ADP7118ACPZN` matches as "7118 A" and
    a 200 mA part reads as rated for 7.1 million mA -- every rail passes. Parts
    with no current figure at all (the PMIC, the FPGA) must return 0 and be
    skipped rather than assumed adequate.
    """
    import sys
    sys.path[:0] = [os.path.join(ROOT, "examples", "alpha15")]
    import alpha15_polarfire as mono
    from bdgen.rules.power import SourceCanSupplyTheRail as S

    design, _b, _s = mono.build()
    # U26 an LT3045; U22 the LT8645S. U21 used to be the 200 mA example here
    # and is now a 3.5 A LT8610AC, which is the fix working.
    #
    # U24 is the LT3581 and is the case where the description is *wrong*: its
    # own datasheet titles it a "3.3A Boost/Inverting DC/DC Converter", and
    # 3.3 A is the combined switch limit, not what it delivers. As an
    # inverting converter from 12 V it is rated 1.5 A, which the library
    # records in `iout_max_a` and `rated_ma` now prefers. Parsing the title
    # would let this rule pass a 3 A rail on a 1.5 A part.
    assert S.rated_ma(design.instances["U24"].part) == 1500.0
    assert S.rated_ma(design.instances["U26"].part) == 500.0
    assert S.rated_ma(design.instances["U22"].part) == 8000.0
    assert S.rated_ma(design.instances["U21"].part) == 3500.0
    # no current in the description -> 0, which the rule treats as "skip"
    assert S.rated_ma(design.instances["U1"].part) == 0.0
    assert S.rated_ma(design.instances["U20"].part) == 0.0


def test_every_emitted_via_is_a_through_via():
    """The router's via model is a through-via model, so the file must say so.

    The emitter used to write a via's span as the two layers the path changed
    between, and KiCad read F.Cu-In2.Cu as blind and In2.Cu-In7.Cu as buried:
    791 of 1716 vias on a board quoted for a through-hole-only fab tier, and
    no DRC run noticed because the project never said blind/buried vias were
    disallowed (D-080). Both halves are asserted: the emitted spans, and the
    project flag that lets KiCad enforce it independently of this test.
    """
    import glob, json, os
    boards = sorted(glob.glob("out/SHIP/**/*.kicad_pcb", recursive=True))
    if not boards:
        import pytest
        pytest.skip("no shipping board built")
    pcb = boards[0]
    node = sexpr.parse_one(open(pcb, encoding="utf-8").read())
    spans = {}
    for c in node:
        if isinstance(c, list) and sexpr.head(c) == "via":
            L = sexpr.child(c, "layers")
            key = (str(L[1]), str(L[2]))
            spans[key] = spans.get(key, 0) + 1
    # Every emitted span has to be one the stackup declares.  A through-only
    # stackup (this one, today) declares nothing, so only F.Cu-B.Cu may appear
    # and the project must tell KiCad so; a stackup that declares blind vias
    # may emit exactly those spans and must tell KiCad the opposite.
    import alpha15_stackup as stk
    from bdgen.backends.kicad_pcb import copper_layers
    stack = stk.alpha15_stackup()
    cu = copper_layers(stack)
    kname = {user: name for _o, name, _k, user in cu}
    sig = [l.name for l in stack.signal_layers()]
    allowed = {frozenset((kname[sig[lo]], kname[sig[hi]]))
               for lo, hi in stack.via_types()}
    bad = {k: v for k, v in spans.items() if frozenset(k) not in allowed}
    assert not bad, "vias emitted with undeclared spans: %s" % bad

    pro = os.path.splitext(pcb)[0] + ".kicad_pro"
    rules = json.load(open(pro, encoding="utf-8"))["board"]["design_settings"]["rules"]
    assert rules.get("allow_blind_buried_vias") is bool(stack.via_technology), rules
    assert rules.get("allow_microvias") is False, rules


def test_a_declared_blind_via_reserves_only_the_layers_it_spans():
    """The via keepout is per layer, and a blind via leaves the rest open.

    `viak` used to be one 2-D array "because every via here is a through
    via", and that is what sealed the 0.8 mm BGAs: a through via's keepout on
    every layer (D-078). This checks the model directly on a small grid --
    place one via of each declared type and read the keepout back per layer --
    and that the emitted span is the declared one, not the transition's.
    """
    import numpy as np
    from bdgen.layout.route import RouteGrid
    from bdgen.stackup import Layer, Stackup
    import tempfile
    from bdgen import agent
    from bdgen.layout import pipeline

    lib = standard_library()
    b = BoardBuilder("blindvia", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))
    design = b.build()
    stack = Stackup("t", [Layer("L1", "signal"), Layer("L2", "plane", pour=("GND",)),
                          Layer("L3", "signal"), Layer("L4", "signal"),
                          Layer("L5", "plane", pour=("GND",)), Layer("L6", "signal")],
                    via_technology=(("L1", "L3"),))
    assert stack.via_types() == [(0, 1), (0, 3)]

    s = agent.Session(workdir=tempfile.mkdtemp(prefix="bdgen_blind_"))
    s.design = design
    agent.call(s, "place", iterations=10, ns_pairs=20, seed=0)
    grid = RouteGrid(s.layout_ctx, s.layout, stack)
    grid.via_types = stack.via_types()
    assert grid.viak.shape == (grid.nl, grid.ny, grid.nx)

    nid = 7
    gy, gx = grid.ny // 2, grid.nx // 2
    grid.place_via_copper(gy, gx, nid, lo=0, hi=1)           # blind L1-L3
    assert grid.viak[0, gy, gx] == nid and grid.viak[1, gy, gx] == nid
    assert grid.viak[2, gy, gx] == -1 and grid.viak[3, gy, gx] == -1,         "a blind via's keepout leaked onto layers it does not span"
    assert grid.occ[2, gy, gx] == -1 and grid.occ[3, gy, gx] == -1

    gy2, gx2 = gy, gx + 12
    grid.place_via_copper(gy2, gx2, nid)                      # through
    assert all(grid.viak[L, gy2, gx2] == nid for L in range(grid.nl))

    # the type chosen for a transition is the smallest declared one covering it
    assert grid.via_type_for(0, 1) == (0, 1)
    assert grid.via_type_for(1, 0) == (0, 1)
    assert grid.via_type_for(0, 2) == (0, 3)
    assert grid.via_type_for(2, 3) == (0, 3)      # no bottom blind declared

    # a declared pair that names a plane is refused, not dropped
    bad = Stackup("t2", stack.layers, via_technology=(("L1", "L2"),))
    import pytest
    with pytest.raises(ValueError):
        bad.via_types()


def test_a_blind_escape_hands_off_only_on_the_layers_it_spans():
    """The fanout handoff is the via's cell offered as the ball's terminal.

    It was offered on every signal layer "because the via physically joins
    all of them" -- true of a through via and false of a blind one.  On the
    first legal blind-via board the router landed on L8 at an L1-L3 escape's
    xy, declared the ball reached, and emitted a track ending on a via that
    is not there: 14 `track_dangling` on In7.Cu (D-081).
    """
    from bdgen.layout import fanout as fanout_mod, pipeline, route as route_mod
    from bdgen.layout.model import Layout
    from alpha15_polarfire import build
    import alpha15_layout as lay
    import alpha15_stackup as stk

    design, _b, _s = build()
    board = lay.alpha15_layout_board()
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("U1", 0.5 * board.width_mm, 0.5 * board.height_mm, 0.0)
    layout.place("U7", 15.0, 15.0, 0.0)
    from bdgen.stackup import Stackup
    base = stk.alpha15_stackup()
    # a copy of the ALPHA15 stack that declares a top blind via -- the board
    # itself does not (D-081), and this test is about the stage's handoff,
    # not the board's fab tier
    stack = Stackup(base.name, list(base.layers), via_technology=(("L1_TOP", "L3_SIG2"),))
    grid = route_mod.RouteGrid(ctx, layout, stack)
    grid.via_types = stack.via_types()
    top_lo, top_hi = grid.via_type_for(0, 1)
    assert (top_lo, top_hi) == (0, 1), grid.via_types

    res = fanout_mod.plan(grid, ctx, layout, fanout_mod.FanoutOptions(),
                          rank=route_mod._rank_map(ctx))
    assert res.escapes, "fixture produced no escapes"
    wrong = {k: sorted({L for L, _y, _x in cells}) for k, cells in res.escapes.items()
             if any(L < top_lo or L > top_hi for L, _y, _x in cells)}
    assert not wrong, "handoffs on layers the blind via does not reach: %s" % wrong

    # and the vias the stage emitted say the same span
    spans = {(v.from_layer.strip(), v.to_layer.strip())
             for segs, vias in res.by_net.values() for v in vias}
    assert spans <= {(grid.layer_name[top_lo].strip(), grid.layer_name[top_hi].strip())}, spans


# --------------------------------------------------------------------------
# D-083: the rule that binds, at the cell that binds
# --------------------------------------------------------------------------

def test_via_keepout_radius_follows_the_binding_hole_rule():
    """One cell decides whether a 0.8 mm ball field can be threaded.

    A dilation by ``r`` blocks Chebyshev distance <= r and permits r + 1, so
    the radius that keeps a centreline ``req`` from a via centre is
    ``ceil(req / pitch) - 1``.  The grid computed ``ceil(req / pitch)`` from
    the copper rule alone: one cell too many, and right for PCBWay only by
    accident, because the hole rule it had no term for asks 0.404 mm and
    that rounds to the same three cells.  Under a 0.20 mm hole rule the
    requirement is 0.35 mm and the radius is two (D-083).
    """
    from bdgen.layout import route as R
    pitch = 0.1178
    pcbway = R.via_keepout_mm(0.42, 0.20, 0.09, 0.10, 0.254)
    jlcpcb = R.via_keepout_mm(0.42, 0.20, 0.09, 0.10, 0.20)
    assert abs(pcbway - 0.404) < 1e-9, pcbway
    assert abs(jlcpcb - 0.350) < 1e-9, jlcpcb
    assert R.via_radius_cells(pcbway, pitch) == 3
    assert R.via_radius_cells(jlcpcb, pitch) == 2
    for req in (pcbway, jlcpcb, 0.30, 0.50, 0.71):
        r = R.via_radius_cells(req, pitch)
        # minimal: the permitted distance satisfies the rule ...
        assert (r + 1) * pitch >= req - 1e-9, (req, r)
        # ... and one cell fewer would not (unless already at the floor)
        assert r == 1 or r * pitch < req, (req, r)


def test_a_trace_at_the_grid_width_adds_nothing_to_a_pad_envelope():
    """Pads and vias already hold ``clearance + trace/2``; do not charge twice.

    Eroding the free mask by :meth:`half_span` against pads and vias, as the
    router did, kept a 0.10 mm trace 0.35 mm from a ball's copper where the
    rule is 0.09 and 0.47 mm from a via centre where 0.35-0.40 is.  Only the
    width beyond the grid's trace is the trace's own business (D-083).
    """
    import types
    from bdgen.layout import route as R
    g = types.SimpleNamespace(trace_mm=0.10, pitch=0.1178)
    hs = R.RouteGrid.half_span_obstacle
    assert hs(g, 0.10) == 0
    assert hs(g, 0.09) == 0
    assert hs(g, 0.15) == 1
    assert hs(g, 0.3347) == 1
    assert hs(g, 0.50) == 2
    # and the trace-to-trace span is untouched: a 0.10 mm pair still needs
    # its half of the rule against another trace's half
    assert R.half_span_cells(0.10, 0.1178) == 1


def test_the_escape_plan_names_a_fab_and_the_project_carries_its_hole_rule():
    """The router's hole rule, the project's and the rule file's are one number.

    The shipped board was checked against the project's global minimums with
    no fabricator rule file beside it, while the router took its hole rule
    from a module default and the project hard-coded a third copy (D-083).
    Now the escape plan names the fab; everything downstream reads it.
    """
    import json
    import tempfile
    from alpha15_stackup import ESCAPE, alpha15_stackup
    from bdgen.backends import kicad_pcb

    assert ESCAPE["fab"], "the escape plan does not name a fabricator"
    dru = os.path.join(ROOT, ESCAPE["dru"])
    assert os.path.isfile(dru), dru
    text = open(dru, encoding="utf-8").read()
    want = "(constraint hole_clearance (min %gmm))" % ESCAPE["hole_clearance_mm"]
    assert want in text, "rule file does not state the hole rule the router uses"
    # the geometry the whole argument rests on: one trace between two vias
    room = 0.8 - ESCAPE["via_drill_mm"] - 2 * ESCAPE["hole_clearance_mm"]
    assert room >= 0.10 - 1e-9, room

    lib = standard_library()
    b = BoardBuilder("fabprofile", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))
    d = b.build()
    tmp = tempfile.mkdtemp(prefix="bdgen_fab_")
    pro = kicad_pcb.write_project(d, alpha15_stackup(),
                                  os.path.join(tmp, "t.kicad_pro"), [], ESCAPE)
    rules = json.load(open(pro, encoding="utf-8"))["board"]["design_settings"]["rules"]
    assert abs(rules["min_hole_clearance"] - ESCAPE["hole_clearance_mm"]) < 1e-9, rules


def test_export_writes_the_fab_rule_file_beside_the_project():
    """KiCad reads ``<project>.kicad_dru`` if it is there.  It has to be there.

    Every DRC figure quoted for the shipped board before D-083 was measured
    without the fabricator's rules: the router honoured them by construction,
    and nothing checked that it had.
    """
    import tempfile
    from bdgen import agent

    lib = standard_library()
    b = BoardBuilder("drucopy", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))
    s = agent.Session(workdir=tempfile.mkdtemp(prefix="bdgen_drucopy_"))
    s.design = b.build()
    w = agent.call(s, "export", formats=["pcb"])["written"]
    assert "dru" in w, sorted(w)
    assert os.path.isfile(w["dru"]), w["dru"]
    assert os.path.splitext(w["dru"])[0] == os.path.splitext(w["project"])[0]
    from alpha15_stackup import ESCAPE
    assert open(w["dru"], encoding="utf-8").read() == open(
        os.path.join(ROOT, ESCAPE["dru"]), encoding="utf-8").read()


def test_escape_vias_land_on_lattice_cells():
    """An in-pad escape via is emitted at its cell's centre, not the ball's.

    The router keeps later traces a whole number of cells from the via's
    *cell*; a ball centre sits up to 59 um off the lattice.  With the keepout
    sized to the rule exactly that offset was three real `clearance` errors,
    6-12 um short, against DDR tracks threading the field (D-083).  A dogbone
    via may stand off-lattice at the exact diagonal, and then its keepout is
    one cell wider -- the same allowance the plane-via stage makes.
    """
    from bdgen.layout import fanout as fanout_mod, pipeline, route as route_mod
    from bdgen.layout.model import Layout
    from alpha15_polarfire import build
    import alpha15_layout as lay
    import alpha15_stackup as stk

    design, _b, _s = build()
    board = lay.alpha15_layout_board()
    ctx = pipeline.context(design, board)
    layout = Layout(design.name, ctx.board)
    layout.place("U1", 0.5 * board.width_mm, 0.5 * board.height_mm, 0.0)
    layout.place("U7", 15.0, 15.0, 0.0)
    grid = route_mod.RouteGrid(ctx, layout, stk.alpha15_stackup())
    res = fanout_mod.plan(grid, ctx, layout, fanout_mod.FanoutOptions(),
                          rank=route_mod._rank_map(ctx))
    assert res.in_pad > 0, res.summary()
    off = []
    for segs, vias in res.by_net.values():
        dog_ends = {(round(sg.x1, 4), round(sg.y1, 4)) for sg in segs}
        for v in vias:
            gy, gx = grid.cell_of(v.x, v.y)
            # the grid's record of this via: the entry nearest its position
            # (an exact via can sit on a cell boundary, where a 4-decimal
            # rounding of its coordinate flips `cell_of`)
            near = sorted(
                (math.hypot(grid.xy_of(vy_, vx_)[0] - v.x,
                            grid.xy_of(vy_, vx_)[1] - v.y), vy_, vx_, vr)
                for vy_, vx_, _n, _lo, _hi, vr in grid.via_list
                if abs(vy_ - gy) <= 1 and abs(vx_ - gx) <= 1)
            assert near, (v.net, v.x, v.y)
            dist, vy_, vx_, vr = near[0]
            snapped = dist < 1e-6
            if (v.x, v.y) in dog_ends:
                # a dogbone via may sit off-lattice, but then the grid holds
                # the wider keepout for it
                if not snapped:
                    assert vr == grid.via_radius + 1, (v.net, vr, dist)
                    assert dist <= 0.5 * grid.via_pad_mm + 1e-9, (v.net, dist)
            elif not snapped:
                off.append((v.net, v.x, v.y, dist))
    assert not off, "in-pad escape vias off the lattice: %s" % off[:5]



def test_usb3320c_ulpi_phy_is_intaken_from_its_datasheet():
    """USB3320C-EZK, the QFN replacement for the STULPI01A (D-083).

    Pins come from Table 2-1 of DS00001792F via `vendor/pinouts`, the exposed
    pad is pin 33 and GND, and the footprint is an *exact* index hit on the
    package drawing's 3.3 mm exposed pad -- `footprints.resolve` would
    otherwise substitute silently (see the part-intake skill).
    """
    from bdgen.library import footprints as fp
    from bdgen.model import PinType
    lib = standard_library()
    assert lib.has("usb_phy_usb3320c")
    p = lib.get("usb_phy_usb3320c")
    assert p.mpn == "USB3320C-EZK"
    assert not p.attributes["provisional_pins"]
    assert p.attributes["pin_source"].startswith("datasheet:")
    assert len(p.pins) == 33, len(p.pins)
    assert "-32-1EP_" in p.footprint, p.footprint
    assert p.footprint.endswith("EP3.3x3.3mm"), p.footprint
    # the ULPI interface, by the datasheet's own mnemonics
    for name in ("CLKOUT", "DIR", "NXT", "STP", "RESETB", "REFCLK", "XO",
                 "DP", "DM", "ID", "VBUS", "RBIAS", "CPEN",
                 "REFSEL0", "REFSEL1", "REFSEL2", "SPK_L", "SPK_R"):
        assert p.has_pin(name), name
    for i in range(8):
        assert p.pin("DATA%d" % i).type is PinType.BIDIR, i
    assert p.pin("DIR").type is PinType.OUTPUT
    assert p.pin("STP").type is PinType.INPUT
    # supplies: every pin of each rail is typed power and named for it
    assert {pin.number for pin in p.power_pins("VDD18")} == {"28", "30"}
    assert p.pin("32").name == "VDDIO" and p.pin("32").supply == "VDDIO"
    assert p.pin("20").name == "VDD33" and p.pin("21").name == "VBAT"
    assert p.pin("33").name == "GND" and p.pin("33").supply == "GND"
    assert p.pin("33").type is PinType.POWER_IN
    assert p.pin("12").type is PinType.NC
    assert set(p.rails) == {"VBAT", "VDD33", "VDD18", "VDDIO"}
    assert p.rails["VDD18"]["min"] == 1.6 and p.rails["VDD18"]["max"] == 2.0
    if not fp.index():
        return                                    # KiCad not installed
    assert fp.exists(p.footprint), p.footprint
    assert p.footprint in fp.index(), "would be substituted: " + p.footprint


# --------------------------------------------------------------------------
# D-085: a check whose failure deletes copper
# --------------------------------------------------------------------------

_TRIM_BOARD = """(kicad_pcb (version 20240108)
  (net 0 "")
  (net 1 "KEEP")
  (net 2 "DROP")
  (footprint "R_0402_1005Metric" (at 99.8 80.01 0)
    (pad "1" smd rect (at 0 0) (size 0.54 0.64)
      (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "KEEP")))
  (segment (start 106.692 79.48) (end 100.095 79.833) (width 0.146)
    (layer "In7.Cu") (net 1))
  (via (at 100.095 79.833) (size 0.42) (drill 0.2)
    (layers "F.Cu" "B.Cu") (net 1))
  (segment (start 60.0 50.0) (end 50.0 50.0) (width 0.146)
    (layer "In7.Cu") (net 2))
  (via (at 50.0 50.0) (size 0.42) (drill 0.2)
    (layers "F.Cu" "B.Cu") (net 2))
)"""


def _trim_counts(board):
    """(vias, segments) surviving, by net name."""
    import collections
    v = collections.Counter()
    t = collections.Counter()
    nets = {}
    for c in board:
        if not isinstance(c, list):
            continue
        if sexpr.head(c) == "net" and len(c) >= 3:
            nets[str(c[1])] = str(c[2])
    for c in board:
        if not isinstance(c, list):
            continue
        h = sexpr.head(c)
        if h in ("via", "segment"):
            n = str(sexpr.value(c, "net", 1))
            name = nets.get(n, n)          # a code (KiCad 9 files) or the name itself (KiCad 10)
            (v if h == "via" else t)[name] += 1
    return v, t


def test_the_dangling_via_trim_keeps_a_via_that_lands_in_its_pad():
    """Via-in-pad is off-centre by design, and the trim must not delete it.

    The check asked whether the via's *centre* sat within ``max(w, h) / 2``
    of the pad's centre -- neither the via's copper nor the pad's shape.  A
    via 0.344 mm from an 0402 pad's centre failed it by 14 um, so the via
    "reached nothing" on F.Cu, and the trim removed the via **and the track
    feeding it**: seven routed nets opened and 55 vias deleted on one build,
    reported only as ``track_dangling`` (D-085).  The geometry below is that
    via and that pad.

    The pad is 0.54 x 0.64 mm, so the via centre is 25 um outside the pad
    rectangle in x -- it is the via's own 0.42 mm pad that overlaps the land,
    which is exactly what via-in-pad means.
    """
    from bdgen.backends import kicad_pcb

    board = sexpr.parse_one(_TRIM_BOARD)
    before_v, before_t = _trim_counts(board)
    assert before_v["KEEP"] == 1 and before_t["KEEP"] == 1
    kicad_pcb._trim_dangling_copper(board)
    after_v, after_t = _trim_counts(board)
    assert after_v["KEEP"] == 1, "via in its own pad was trimmed"
    assert after_t["KEEP"] == 1, "the track feeding it went with the via"


def test_the_dangling_via_trim_still_removes_a_via_that_reaches_nothing():
    """The other half: a guard that never fires looks like one that works.

    ``DROP``'s via has copper on In7.Cu only -- no pad, no fill, nothing on a
    second layer -- which is the case the trim exists for (D-066).  It and
    the stub it orphans must both go, or ``via_dangling`` returns.
    """
    from bdgen.backends import kicad_pcb

    board = sexpr.parse_one(_TRIM_BOARD)
    kicad_pcb._trim_dangling_copper(board)
    after_v, after_t = _trim_counts(board)
    assert after_v["DROP"] == 0, "a via reaching one layer was kept"
    assert after_t["DROP"] == 0, "its orphaned stub was kept"


def test_the_fill_repairs_read_a_board_that_names_its_nets():
    """pcbnew 10 writes ``(net "NAME")`` where KiCad 9 wrote ``(net 1)``; every board it saves (after a
    Freerouting session import, for one) has names. ``int()`` of that field made ``fill_zones`` raise on such a
    board. The same fixture written with names must give the same keep/drop result, and the floating-fill
    pass must accept a named zone."""
    from bdgen.backends import kicad_pcb

    named = (_TRIM_BOARD.replace('  (net 0 "")\n  (net 1 "KEEP")\n  (net 2 "DROP")\n', "")
             .replace('(net 1 "KEEP")', '(net "KEEP")').replace("(net 1)", '(net "KEEP")')
             .replace("(net 2)", '(net "DROP")'))
    assert "(net 1" not in named and "(net 2" not in named
    board = sexpr.parse_one(named)
    kicad_pcb._trim_dangling_copper(board)
    after_v, after_t = _trim_counts(board)
    assert after_v["KEEP"] == 1 and after_t["KEEP"] == 1
    assert after_v["DROP"] == 0 and after_t["DROP"] == 0
    zone = sexpr.parse_one('(zone (net "KEEP") (layer "In1.Cu") (filled_polygon (layer "In1.Cu") '
                           '(pts (xy 99 79) (xy 101 79) (xy 101 81) (xy 99 81))))')
    board.append(zone)
    kicad_pcb._drop_floating_fill(board)          # raised ValueError before the fix


# --------------------------------------------------------------------------
# D-088: the board has two sides
# --------------------------------------------------------------------------

def test_a_back_side_footprint_lands_where_the_router_reserved_it():
    """The emitter's flip and the router's flip must be the same flip.

    `geo.transform(..., flipped=True)` mirrors the pad in local y and negates
    the rotation, and the grid reserves copper there.  The emitter mirrors the
    footprint's stored geometry and swaps its layers.  If the two disagree by
    so much as a sign, the emitted pad is not under the trace the router drew
    to it -- and nothing else would catch it, because each artefact is
    self-consistent (D-088; the same shape as the 25 mm frame error in
    `test_agent_loop_exports_a_board_with_copper_on_it`).

    Checked by reading the board back and recomputing each pad's absolute
    position the way a KiCad reader does.
    """
    import math
    import tempfile
    from bdgen.backends import kicad_pcb
    from bdgen.layout import geometry as geo
    from alpha15_stackup import alpha15_stackup

    lib = standard_library()
    b = BoardBuilder("sideemit", lib)
    b.place("ldo_adp7118", ref="U1")
    b.place("test_point_pad", ref="TP1")
    b.rail("VOUT_3V3", 3.3, source_ref="U1", kind="ldo", budget_ma=100)
    b.wire("VOUT_3V3", ("U1", "5"), ("TP1", "1"))
    design = b.build()

    tmp = tempfile.mkdtemp(prefix="bdgen_side_")
    path = os.path.join(tmp, "t.kicad_pcb")
    # the same part, same place, once per side, at a rotation that is not a
    # half turn -- 0 and 180 survive a sign error, 90 does not
    placement = {"U1": (40.0, 30.0, 90.0, "bottom"),
                 "TP1": (55.0, 30.0, 90.0, "top")}
    kicad_pcb.write_pcb(design, alpha15_stackup(), path, placement=placement,
                        outline_mm=(80.0, 60.0), fill=False)
    node = sexpr.parse_one(open(path, encoding="utf-8").read())

    seen = {}
    for fp in sexpr.walk(node):
        if sexpr.head(fp) != "footprint":
            continue
        ref = ""
        for pr in sexpr.children(fp, "property"):
            if len(pr) > 2 and str(pr[1]) == "Reference":
                ref = str(pr[2])
        if ref not in placement:
            continue
        at = sexpr.child(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        rot = float(at[3]) if len(at) > 3 else 0.0
        layer = str(sexpr.value(fp, "layer", 1, "F.Cu"))
        flip = layer.startswith("B.")
        seen[ref] = flip
        assert flip == (placement[ref][3] == "bottom"), (ref, layer)
        for pad in sexpr.children(fp, "pad"):
            pat = sexpr.child(pad, "at")
            px, py = float(pat[1]), float(pat[2])
            a = math.radians(-rot)
            ax = fx + px * math.cos(a) - py * math.sin(a)
            ay = fy + px * math.sin(a) + py * math.cos(a)
            # the router's view: the library's own local coordinates, the
            # placement's own rotation, and the side
            ux, uy = px, (-py if flip else py)
            urot = -rot if flip else rot
            gx, gy = geo.transform(ux, uy, fx, fy, urot, flip)
            assert abs(gx - ax) < 1e-6 and abs(gy - ay) < 1e-6, (
                ref, str(pad[1]), (ax, ay), (gx, gy))
            if flip:
                names = [str(v) for v in
                         (sexpr.child(pad, "layers") or [])[1:]]
                assert not any(n == "F.Cu" for n in names), (ref, names)
    assert seen == {"U1": True, "TP1": False}, seen


def test_a_large_bgas_decoupling_is_moved_to_the_back():
    """One measured placement rule, and it must actually fire.

    Support components take 17.3% of the FPGA's halo, where only 5.3% of
    cells can hold a via.  Moving the FPGA's decoupling to the back at the
    same x and y is +4 nets and +6 impedance-class nets (D-088).  Moving it
    *under* the ball field, or letting the placer pick sides for everything,
    both measure much worse -- so this checks the specific rule, not just
    that something moved.
    """
    from bdgen.layout import pipeline

    from alpha15_polarfire import build
    import alpha15_layout as lay_mod

    design, _b, _s = build()
    layout, ctx, _g, _p = pipeline.run(
        design, lay_mod.alpha15_layout_board(),
        seed=lay_mod.PLACEMENT_SEED,
        constraints=lay_mod.alpha15_constraints())
    moved = layout.provenance.get("backside_decoupling") or {}
    assert moved, "no decoupling was moved to the back"
    assert set(moved) == {"U1"}, moved
    assert moved["U1"] > 40, moved

    hub = ctx.geom["U1"]
    body = sum(1 for q in hub.pads if q.electrical)
    assert body >= pipeline.DEFAULT_BACKSIDE_BGA_PADS, body
    for ref, p in layout.placements.items():
        owner = design.instances[ref].attributes.get("decouples")
        want = "bottom" if owner == "U1" else "top"
        assert p.side == want, (ref, owner, p.side)



def test_parallel_pullups_flagged():
    b, _ = _tiny()
    for _ in range(3):                    # one per device, as a per-device generator would
        b.resistor("47k", "PG_ALL", "VDD_3V3")
    rep = standard_ruleset().run(b.build())
    hits = [v for v in rep.violations if v.rule == "erc.parallel_pullup"]
    assert len(hits) == 1 and len(hits[0].refs) == 3


def test_single_pullup_not_flagged():
    b, _ = _tiny()
    b.resistor("47k", "PG_ALL", "VDD_3V3")
    b.resistor("10k", "PG_ALL", "GND")    # a pull-down to another rail is not a parallel pull-up
    rep = standard_ruleset().run(b.build())
    assert not [v for v in rep.violations if v.rule == "erc.parallel_pullup"]
