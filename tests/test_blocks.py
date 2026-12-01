"""Block-first placement (bdgen.layout.blocks): the default flow must place every part inside its declared
block when there is room, next to the pin it serves, report a block that is too small instead of hiding
it, send small support parts to a support block on the other side, and refuse a plan that is wrong."""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bdgen.builder import BoardBuilder                       # noqa: E402
from bdgen.layout.blocks import Block, BlockPlan, Keepout, place_blocks, plan_from_dict  # noqa: E402
from bdgen.layout.geometry import Box                         # noqa: E402
from bdgen.layout.model import BOTTOM, TOP, Board            # noqa: E402
from bdgen.library import standard_library                   # noqa: E402


def _sensors(n=2):
    """n temperature sensors on one I2C bus, each with its decoupling, pull-ups shared."""
    b = BoardBuilder("t", standard_library())
    b.rail("V3", 3.3, kind="input")
    for i in range(1, n + 1):
        u = "U%d" % i
        b.place("tmp116", ref=u)
        b.wire("V3", (u, "5"))
        b.wire("GND", (u, "2"))
        b.wire("SCL", (u, "1"))
        b.wire("SDA", (u, "6"))
        b.wire("ALERT%d" % i, (u, "3"))
        b.wire("GND", (u, "4"))
        b.capacitor("100nF", "V3", "GND")
        b.capacitor("1uF", "V3", "GND")
        b.resistor("10k", "ALERT%d" % i, "V3")
    b.resistor("2.2k", "SCL", "V3")
    b.resistor("2.2k", "SDA", "V3")
    return b.build()


def _overlaps(layout, ctx_keepout):
    boxes = []
    for p in layout.placements.values():
        from bdgen.layout import geometry as geo
        boxes.append((p.side, geo.rotated_box(ctx_keepout[p.ref], p.x, p.y, p.rotation, p.flipped)))
    n = 0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if boxes[i][0] == boxes[j][0] and boxes[i][1].overlap(boxes[j][1]) > 1e-6:
                n += 1
    return n


def test_everything_inside_its_block_and_near_its_pin():
    d = _sensors(2)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1"),
                      "s2": Block("s2", Box(25, 5, 35, 15), main="U2")})
    layout, rep = place_blocks(d, plan, Board(40, 20))
    assert set(layout.placements) == set(d.instances)
    assert not rep.overflow and not rep.unplaced and not rep.unassigned
    assert rep.blocks["s1"]["inside"] == rep.blocks["s1"]["parts"]
    assert rep.blocks["s2"]["inside"] == rep.blocks["s2"]["parts"]
    from bdgen.layout.model import LayoutContext
    ctx = LayoutContext(d, Board(40, 20))
    assert _overlaps(layout, ctx.keepout) == 0
    # every support part sits close to the pin it serves
    assert rep.pin_distance and max(v[2] for v in rep.pin_distance.values()) < 4.0
    # the shared-rail capacitors were shared out between the two sensors, not all given to one
    owners = {d.instances[r].attributes["decouples"] for r in d.instances if r.startswith("C")}
    assert owners == {"U1", "U2"}


def test_a_block_too_small_is_reported_not_hidden():
    d = _sensors(1)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 8, 8), main="U1")})
    layout, rep = place_blocks(d, plan, Board(30, 20))
    assert rep.overflow                                    # parts that did not fit, named
    assert set(layout.placements) == set(d.instances)      # and still placed, outside the block
    assert rep.blocks["s1"]["inside"] < rep.blocks["s1"]["parts"]


def test_support_parts_go_to_the_support_block_underneath():
    d = _sensors(1)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1", support_block="s1b"),
                      "s1b": Block("s1b", Box(5, 5, 15, 15), side=BOTTOM)})
    layout, rep = place_blocks(d, plan, Board(20, 20))
    caps = [r for r in d.instances if r.startswith(("C", "R"))]
    assert caps and all(layout.placements[r].side == BOTTOM for r in caps)
    assert layout.placements["U1"].side == TOP
    assert not rep.overflow and not rep.unplaced


def test_keepout_is_respected():
    d = _sensors(1)
    plan = BlockPlan({"s1": Block("s1", Box(0, 0, 20, 20), main="U1", anchor="nw")},
                     keepouts=[Keepout(Box(0, 0, 10, 20), "both")])
    layout, rep = place_blocks(d, plan, Board(20, 20))
    for p in layout.placements.values():
        assert p.x > 9.0                                   # nothing in the left half


def test_keepout_inside_a_block_stays_closed_to_that_blocks_parts():
    # a part that overflows its block is placed with every other block closed and its own block's box opened; that
    # opening erased the keep-outs inside the box: escape-via keep-outs under four switching controllers each got 1-10
    # parts (2026-11-29). Here the block's free strip is too small, so its parts overflow.
    d = _sensors(1)
    ko = Box(2, 2, 17.5, 18)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1", support_block="s1b"),
                      "s1b": Block("s1b", Box(2, 2, 18, 18), side=BOTTOM)},
                     keepouts=[Keepout(ko, BOTTOM)])
    layout, rep = place_blocks(d, plan, Board(30, 20))
    inside = [p.ref for p in layout.placements.values()
              if p.side == BOTTOM and ko.x0 < p.x < ko.x1 and ko.y0 < p.y < ko.y1]
    assert rep.overflow, "the test needs an overflow to reach the own-block mask"
    assert not inside, inside


def test_a_zero_height_keepout_closes_parts_of_unknown_height():
    from bdgen.layout.blocks import _Grid
    plan = BlockPlan({"s1": Block("s1", Box(0, 0, 20, 20))}, keepouts=[Keepout(Box(0, 0, 10, 20), BOTTOM)])
    g = _Grid(Board(20, 20), plan)
    i0, j0, i1, j1 = g.cells(Box(0, 0, 10, 20))
    assert g.keepout_mask(BOTTOM, 0.0)[j0:j1, i0:i1].all()        # height unknown (0.0): still closed
    assert not g.keepout_mask(TOP, 0.0)[j0:j1, i0:i1].any()       # the other side is not


def test_anchor_point_holds_the_main_part():
    d = _sensors(1)
    plan = BlockPlan({"s1": Block("s1", Box(0, 0, 30, 10), main="U1", anchor=(22.0, 5.0))})
    assert not plan.validate(d)
    layout, rep = place_blocks(d, plan, Board(30, 10))
    p = layout.placements["U1"]
    assert abs(p.x - 22.0) < 0.3 and abs(p.y - 5.0) < 0.3
    assert not rep.overflow and not rep.unplaced
    bad = BlockPlan({"s1": Block("s1", Box(0, 0, 30, 10), main="U1", anchor=(40.0, 5.0))})
    assert any("anchor point" in m for m in bad.validate(d))
    assert plan_from_dict({"blocks": {"s1": {"box_mm": [0, 0, 30, 10], "main": "U1",
                                             "anchor": [22, 5]}}}).blocks["s1"].anchor == (22.0, 5.0)


def test_ac_caps_of_a_pair_sit_together():
    """the two AC capacitors of a differential pair go side by side, even when the IC's P and N pins are
    apart (aimed at their own pins they land at opposite ends of the package)"""
    from bdgen.model import Design, Instance, Part, Pin, PinType
    so8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
    names = {"1": "TXP", "8": "TXN", "4": "GND", "5": "VDD"}
    ic = Part(key="ic", mpn="IC", footprint=so8,
              pins=[Pin(str(i), names.get(str(i), "NC%d" % i), PinType.BIDIR) for i in range(1, 9)])
    cap = Part(key="C", mpn="C", footprint="Capacitor_SMD:C_0402_1005Metric",
               pins=[Pin("1", "~", PinType.PASSIVE), Pin("2", "~", PinType.PASSIVE)])
    d = Design("pair")
    d.add_instance(Instance("U1", ic, footprint=so8))
    d.add_instance(Instance("U2", ic, footprint=so8))
    d.connect("TXP", ("U1", "1"))
    d.connect("TXN", ("U1", "8"))
    d.connect("TXP_C", ("U2", "1"))
    d.connect("TXN_C", ("U2", "8"))
    for ref, a, b in (("C1", "TXP", "TXP_C"), ("C2", "TXN", "TXN_C")):
        d.add_instance(Instance(ref, cap, value="100nF", footprint=cap.footprint))
        d.connect(a, (ref, "1"))
        d.connect(b, (ref, "2"))
    plan = BlockPlan({"b": Block("b", Box(0, 0, 30, 20), main="U1", refs=("U2", "C1", "C2"), anchor=(8.0, 10.0))})
    layout, rep = place_blocks(d, plan, Board(30, 20))
    c1, c2 = layout.placements["C1"], layout.placements["C2"]
    assert not rep.unplaced
    assert ((c1.x - c2.x) ** 2 + (c1.y - c2.y) ** 2) ** 0.5 < 2.0


def _qfn_with_caps(ncaps=6):
    from bdgen.model import Design, Instance, Part, Pin, PinType
    fp = "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm"
    names = {str(i): ("VDD" if i % 4 == 0 else "IO%d" % i) for i in range(1, 25)}
    names["25"] = "GND"
    ic = Part(key="qfn", mpn="QFN", footprint=fp,
              pins=[Pin(n, v, PinType.POWER_IN if v == "VDD" else PinType.BIDIR) for n, v in names.items()])
    cap = Part(key="C", mpn="C", footprint="Capacitor_SMD:C_0402_1005Metric",
               pins=[Pin("1", "~", PinType.PASSIVE), Pin("2", "~", PinType.PASSIVE)])
    d = Design("qfn")
    d.add_instance(Instance("U1", ic, footprint=fp))
    for n, v in names.items():
        d.connect(v, ("U1", n))
    d.nets["VDD"].is_power = True
    for k in range(1, ncaps + 1):
        d.add_instance(Instance("C%d" % k, cap, value="100nF", footprint=cap.footprint, attributes={"decouples": "U1"}))
        d.connect("VDD", ("C%d" % k, "1"))
        d.connect("GND", ("C%d" % k, "2"))
    return d


def test_escape_ring_keeps_a_fine_pitch_ic_clear():
    from bdgen.layout import geometry as geo
    from bdgen.layout.model import LayoutContext

    def nearest(ring, block_ring=None):
        d = _qfn_with_caps()
        plan = BlockPlan({"b": Block("b", Box(0, 0, 20, 20), main="U1", anchor=(10.0, 10.0),
                                     escape_ring_mm=block_ring)}, escape_ring_mm=ring)
        layout, rep = place_blocks(d, plan, Board(20, 20))
        assert not rep.unplaced
        ctx = LayoutContext(d, Board(20, 20))
        box = lambda r: geo.rotated_box(ctx.keepout[r], layout.placements[r].x, layout.placements[r].y,
                                        layout.placements[r].rotation, layout.placements[r].flipped)
        u = box("U1")
        gap = []
        for r in layout.placements:
            if r.startswith("C"):
                c = box(r)
                gap.append(max(c.x0 - u.x1, u.x0 - c.x1, c.y0 - u.y1, u.y0 - c.y1))
        return min(gap)

    assert nearest(0.0) < 0.6                  # without the band the caps sit against the package
    assert nearest(0.6) >= 0.6 - 0.06          # with it they keep out of the escape band (grid 0.05 mm)
    assert nearest(0.0, block_ring=0.6) >= 0.6 - 0.06     # set for the one block only
    assert nearest(0.6, block_ring=0.0) < 0.6


def test_plan_errors_are_refused():
    d = _sensors(1)
    with pytest.raises(ValueError):
        place_blocks(d, BlockPlan({"a": Block("a", Box(0, 0, 5, 5), main="U9")}), Board(10, 10))
    with pytest.raises(ValueError):
        place_blocks(d, BlockPlan({"a": Block("a", Box(0, 0, 5, 5), main="U1"),
                                   "b": Block("b", Box(5, 0, 9, 5), refs=("U1",))}), Board(10, 10))
    with pytest.raises(ValueError):
        place_blocks(d, BlockPlan({"a": Block("a", Box(0, 0, 5, 5), anchor="middle")}), Board(10, 10))
    with pytest.raises(ValueError):
        plan_from_dict({"blocks": {"a": {"box_mm": [0, 0, 1, 1], "colour": "red"}}})
    with pytest.raises(ValueError):
        plan_from_dict({"blocks": {}, "floorplan": {}})


def test_plan_from_dict():
    plan = plan_from_dict({
        "blocks": {"s1": {"box_mm": [5, 5, 15, 15], "main": "U1", "anchor": "w", "support_block": "s1b"},
                   "s1b": {"box_mm": [5, 5, 15, 15], "side": "bottom"}},
        "keepouts": [{"box_mm": [0, 0, 2, 2], "max_height_mm": 1.0, "note": "low only"}],
        "holes": [[1, 1, 0.8]],
        "settings": {"clearance_mm": 0.2}})
    assert plan.blocks["s1"].anchor == "w" and plan.blocks["s1b"].side == BOTTOM
    assert plan.keepouts[0].max_height_mm == 1.0 and plan.clearance_mm == 0.2
    layout, rep = place_blocks(_sensors(1), plan, Board(20, 20))
    assert not rep.unplaced


def _bga_board(ncaps=12):
    """A 0.8 mm BGA (KiCad library footprint) with supply and ground balls, decoupled from the other side."""
    from bdgen.layout import geometry as geo
    from bdgen.model import Design, Instance, Part, Pin, PinType
    fp = "Package_BGA:BGA-121_9.0x9.0mm_Layout11x11_P0.8mm_Ball0.4mm_Pad0.35mm_NSMD"
    g = geo.load(fp)
    assert g.provenance == "kicad_mod"
    pads = sorted(p.number for p in g.pads)
    bga = Part(key="bga", mpn="BGA121", footprint=fp,
               pins=[Pin(n, "VDD" if i % 3 == 0 else ("GND" if i % 3 == 1 else "IO%d" % i),
                         PinType.POWER_IN if i % 3 < 2 else PinType.BIDIR) for i, n in enumerate(pads)])
    cap = Part(key="C", mpn="C", footprint="Capacitor_SMD:C_0402_1005Metric",
               pins=[Pin("1", "~", PinType.PASSIVE), Pin("2", "~", PinType.PASSIVE)])
    d = Design("bga")
    d.add_instance(Instance("U1", bga, footprint=fp))
    for i, n in enumerate(pads):
        d.connect("VDD" if i % 3 == 0 else ("GND" if i % 3 == 1 else "IO%d" % i), ("U1", n))
    d.nets["VDD"].is_power = True
    for k in range(1, ncaps + 1):
        d.add_instance(Instance("C%d" % k, cap, value="100nF", footprint=cap.footprint,
                                attributes={"decouples": "U1"}))
        d.connect("VDD", ("C%d" % k, "1"))
        d.connect("GND", ("C%d" % k, "2"))
    return d


def test_decoupling_under_a_bga_keeps_the_via_sites_free():
    from bdgen.layout.blocks import bga_site_conflicts
    from bdgen.layout.model import LayoutContext
    d = _bga_board()
    plan = BlockPlan({"soc": Block("soc", Box(5, 5, 20, 20), main="U1", support_block="soc_b"),
                      "soc_b": Block("soc_b", Box(5, 5, 20, 20), side=BOTTOM, under_bga=("U1",))})
    layout, rep = place_blocks(d, plan, Board(25, 25))
    caps = [r for r in d.instances if r.startswith("C")]
    assert all(layout.placements[r].side == BOTTOM for r in caps)
    assert not rep.overflow and not rep.unplaced
    ctx = LayoutContext(d, Board(25, 25))
    assert bga_site_conflicts(d, ctx, plan, layout.placements) == {"U1": []}
    assert sum(1 for r in caps if layout.placements[r].note == "via grid") >= len(caps) // 2
    # without under_bga the same parts are packed over the field, and the measure sees it
    plan2 = BlockPlan({"soc": Block("soc", Box(5, 5, 20, 20), main="U1", support_block="soc_b"),
                       "soc_b": Block("soc_b", Box(5, 5, 20, 20), side=BOTTOM)})
    layout2, _ = place_blocks(_bga_board(), plan2, Board(25, 25))
    plan2.blocks["soc_b"].under_bga = ("U1",)
    assert bga_site_conflicts(d, ctx, plan2, layout2.placements)["U1"]


def test_decoupling_under_a_via_in_pad_bga_keeps_the_ball_vias_free():
    from bdgen.layout.blocks import bga_site_conflicts
    from bdgen.layout.model import LayoutContext
    d = _bga_board()
    plan = BlockPlan({"soc": Block("soc", Box(5, 5, 20, 20), main="U1", support_block="soc_b"),
                      "soc_b": Block("soc_b", Box(5, 5, 20, 20), side=BOTTOM, under_bga=("U1",))},
                     bga_via_in_pad=("U1",), bga_via_radius_mm=0.175, bga_via_clearance_mm=0.09,
                     bga_via_drill_mm=0.15, bga_hole_clearance_mm=0.19)
    layout, rep = place_blocks(d, plan, Board(25, 25))
    ctx = LayoutContext(d, Board(25, 25))
    assert not rep.unplaced
    assert bga_site_conflicts(d, ctx, plan, layout.placements) == {"U1": []}
    # a cap on the grid has a pad centred on a ball (via-in-pad site), not between balls
    on = [r for r in d.instances if r.startswith("C") and layout.placements[r].note == "via grid"]
    assert on


def test_identical_parts_on_connector_lines_swap_to_their_own_pins():
    """Two identical resistors on two connector lines, each placed at the other's pin: swap_twins exchanges
    them; a part on no connector line is left alone."""
    from bdgen.layout.blocks import swap_twins
    from bdgen.layout.model import LayoutContext, Placement
    b = BoardBuilder("t", standard_library())
    b.rail("V3", 3.3, kind="input")
    b.place("conn_header_2x10", ref="J1")
    b.wire("LINE_A", ("J1", "1"))
    b.wire("LINE_B", ("J1", "19"))
    ra = b.resistor("100", "LINE_A", "V3").ref
    rb = b.resistor("100", "LINE_B", "V3").ref
    d = b.build()
    ctx = LayoutContext(d, Board(60, 40))
    j1 = Placement("J1", 30.0, 20.0, 0.0, TOP, locked=True)
    pads = {pin: ctx.pads["J1"][pin] for pin in ("1", "19")}
    pa = (j1.x + pads["1"].x, j1.y + pads["1"].y)
    pb = (j1.x + pads["19"].x, j1.y + pads["19"].y)
    placed = {"J1": j1,
              ra: Placement(ra, pb[0], pb[1] - 4.0, 0.0, TOP),      # each at the other's pin
              rb: Placement(rb, pa[0], pa[1] - 4.0, 0.0, TOP)}
    n = swap_twins(d, ctx, placed, {ra: "e", rb: "e"})
    assert n == 1
    assert abs(placed[ra].x - (pa[0])) < 1e-6 and abs(placed[rb].x - (pb[0])) < 1e-6


# ---------------------------------------------------------------------------- repeated channels (copy_of)

def test_a_copy_block_repeats_its_templates_placement():
    """Two identical channels: the copy's parts sit exactly where their template partners sit, shifted by the
    offset between the boxes, and are matched by connectivity, not by name (ALERT1 and ALERT2 differ)."""
    from bdgen.layout.blocks import match_copy
    d = _sensors(2)
    # each channel's own parts declared (left to ownership balancing, the shared-rail capacitors of the two
    # sensors are shared out by value, and the two blocks would not hold the same circuit)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1", refs=("C1", "C2", "R1")),
                      "s2": Block("s2", Box(25, 5, 35, 15), main="U2", refs=("C3", "C4", "R2"), copy_of="s1")})
    layout, rep = place_blocks(d, plan, Board(40, 20))
    assert not rep.unplaced
    m = match_copy(d, ["U1", "C1", "C2", "R1"], ["U2", "C3", "C4", "R2"])
    assert m == {"U2": "U1", "C3": "C1", "C4": "C2", "R2": "R1"}
    assert rep.copies["s2"]["copied"] >= 4
    copied = [c for c in m if layout.placements[c].note.startswith("copy of")]
    assert len(copied) == rep.copies["s2"]["copied"]
    for c in copied:
        a, b = layout.placements[m[c]], layout.placements[c]
        assert abs(b.x - a.x - 20.0) < 1e-6 and abs(b.y - a.y) < 1e-6 and a.rotation == b.rotation, c
    from bdgen.layout.model import LayoutContext
    assert _overlaps(layout, LayoutContext(d, Board(40, 20)).keepout) == 0


def test_a_copy_falls_back_where_its_spot_is_taken():
    """Positive control for the legality check: a keep-out over the copy box sends the blocked parts to the
    usual placement instead of overlapping it."""
    d = _sensors(2)
    plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1", refs=("C1", "C2", "R1")),
                      "s2": Block("s2", Box(25, 5, 35, 15), main="U2", refs=("C3", "C4", "R2"), copy_of="s1")},
                     keepouts=[Keepout(Box(25, 5, 30, 15), "both")])
    layout, rep = place_blocks(d, plan, Board(40, 20))
    assert rep.copies["s2"]["placed_own"]
    for r, p in layout.placements.items():
        from bdgen.layout.model import LayoutContext
        from bdgen.layout import geometry as geo
        ctx = LayoutContext(d, Board(40, 20))
        assert geo.rotated_box(ctx.keepout[r], p.x, p.y, p.rotation, p.flipped).overlap(Box(25, 5, 30, 15)) <= 1e-6, r


def test_a_copy_with_another_box_size_or_side_is_refused():
    d = _sensors(2)
    for b2 in (Block("s2", Box(25, 5, 36, 15), main="U2", copy_of="s1"),
               Block("s2", Box(25, 5, 35, 15), side=BOTTOM, main="U2", copy_of="s1"),
               Block("s2", Box(25, 5, 35, 15), main="U2", copy_of="nope")):
        plan = BlockPlan({"s1": Block("s1", Box(5, 5, 15, 15), main="U1"), "s2": b2})
        with pytest.raises(ValueError):
            place_blocks(d, plan, Board(40, 20))


# ---------------------------------------------------------------------------- order and swap passes (review KAKI-425)

def test_fill_order_puts_capacitors_before_larger_pull_ups():
    """fill_order: a decoupling capacitor (priority 2/3) is placed before a pull-up (priority 5) even when the
    pull-up is larger; the size-only order it replaced put the larger part first (positive control)."""
    from bdgen.layout.blocks import fill_order, priority
    from bdgen.layout.model import LayoutContext
    d = _sensors(1)
    ctx = LayoutContext(d, Board(40, 40))
    caps = [r for r in d.instances if r.startswith("C")]
    pull = [r for r in d.instances if r.startswith("R")]
    assert caps and pull
    big_pull = max(pull, key=lambda r: ctx.keepout[r].area)
    cap = caps[0]
    assert priority(d, cap) < priority(d, big_pull)
    order = fill_order(d, ctx.keepout, [big_pull, cap])
    assert order.index(cap) < order.index(big_pull)
    # the old key (largest first) orders them the other way when the pull-up is the larger part
    ctx.keepout[big_pull] = Box(0, 0, 10, 10)
    assert sorted([big_pull, cap], key=lambda r: (-ctx.keepout[r].area, r))[0] == big_pull
    assert fill_order(d, ctx.keepout, [big_pull, cap]).index(cap) == 0


def _two_dividers():
    """Two identical resistors, each beside the other's pin of a header, in one or two blocks."""
    from bdgen.layout.model import LayoutContext, Placement
    b = BoardBuilder("t", standard_library())
    b.rail("V3", 3.3, kind="input")
    b.place("conn_header_2x10", ref="J1")
    b.wire("NA", ("J1", "1"))
    b.wire("NB", ("J1", "19"))
    ra = b.resistor("10k", "NA", "V3").ref
    rb = b.resistor("10k", "NB", "V3").ref
    d = b.build()
    ctx = LayoutContext(d, Board(60, 40))
    j1 = Placement("J1", 30.0, 20.0, 0.0, TOP, locked=True)
    pa = (j1.x + ctx.pads["J1"]["1"].x, j1.y + ctx.pads["J1"]["1"].y)
    pb = (j1.x + ctx.pads["J1"]["19"].x, j1.y + ctx.pads["J1"]["19"].y)
    placed = {"J1": j1, ra: Placement(ra, pb[0], pb[1] - 3.0, 0.0, TOP), rb: Placement(rb, pa[0], pa[1] - 3.0, 0.0, TOP)}
    return d, ctx, placed, ra, rb, pa, pb


def test_swap_supports_swaps_inside_one_block_only():
    from bdgen.layout.blocks import swap_supports
    d, ctx, placed, ra, rb, pa, pb = _two_dividers()
    res = swap_supports(d, ctx, placed, member={ra: "x", rb: "x"})
    assert res["swaps"] == 1 and res["after"] < res["before"]          # positive control: same block, swapped
    assert abs(placed[ra].x - pa[0]) < 1e-6
    d, ctx, placed, ra, rb, pa, pb = _two_dividers()
    res = swap_supports(d, ctx, placed, member={ra: "x", rb: "y"})
    assert res["swaps"] == 0                                           # different blocks: never exchanged
    d, ctx, placed, ra, rb, pa, pb = _two_dividers()
    ctx.height[ra] = (1.0, "declared")
    ctx.height[rb] = (3.0, "declared")
    assert swap_supports(d, ctx, placed, member={ra: "x", rb: "x"})["swaps"] == 0   # different heights


def test_swap_supports_is_opt_in():
    d = _sensors(1)
    plan = BlockPlan({"a": Block("a", Box(2, 2, 38, 38), main="U1")})
    assert plan.support_swaps is False
    _layout, rep = place_blocks(d, plan, Board(40, 40))
    assert rep.support_swaps.get("skipped")
    plan.support_swaps = True
    _layout, rep = place_blocks(d, plan, Board(40, 40))
    assert "skipped" not in rep.support_swaps and "swaps" in rep.support_swaps


def test_swap_twins_stops_after_swap_rounds(monkeypatch):
    from bdgen.layout import blocks
    d, ctx, placed, ra, rb, pa, pb = _two_dividers()
    monkeypatch.setattr(blocks, "SWAP_ROUNDS", 0)
    assert blocks.swap_twins(d, ctx, placed, {ra: "e", rb: "e"}) == 0  # no round allowed: nothing swapped
    monkeypatch.setattr(blocks, "SWAP_ROUNDS", 8)
    assert blocks.swap_twins(d, ctx, placed, {ra: "e", rb: "e"}) == 1  # positive control


def test_copy_of_a_copy_is_refused():
    d = _sensors(3)
    plan = BlockPlan({"a": Block("a", Box(0, 0, 10, 10), main="U1"),
                      "b": Block("b", Box(10, 0, 20, 10), main="U2", copy_of="a"),
                      "c": Block("c", Box(20, 0, 30, 10), main="U3", copy_of="b")})
    with pytest.raises(ValueError, match="itself a copy"):
        place_blocks(d, plan, Board(40, 20))
