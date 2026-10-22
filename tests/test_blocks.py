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
