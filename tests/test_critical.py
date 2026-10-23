"""Step 1 of the routing flow: the nets left out of the autorouter (bdgen.layout.critical)."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bdgen.layout.critical import classify, pairs, report_md   # noqa: E402
from bdgen.model import Design, Instance, Part, Pin, PinType   # noqa: E402

P = PinType


def _part(key, *pins):
    return Part(key=key, mpn=key, pins=[Pin(str(i + 1), n, t) for i, (n, t) in enumerate(pins)])


def _board():
    d = Design("t")
    osc = _part("osc", ("EN", P.INPUT), ("GND", P.POWER_IN), ("OUT", P.OUTPUT), ("VDD", P.POWER_IN))
    amp = _part("csa", ("IN+", P.INPUT), ("IN-", P.INPUT), ("OUT", P.OUTPUT), ("VDD", P.POWER_IN))
    buck = _part("buck", ("VIN", P.POWER_IN), ("SW", P.POWER_OUT), ("FB", P.INPUT), ("EN", P.INPUT))
    mcu = _part("mcu", ("CLKIN", P.INPUT), ("PA0", P.BIDIR), ("SCK", P.OUTPUT), ("RX_P", P.INPUT),
                ("RX_N", P.INPUT), ("RST_N", P.INPUT), ("VDD", P.POWER_IN))
    two = _part("R", ("1", P.PASSIVE), ("2", P.PASSIVE))
    for ref, part, val in (("Y1", osc, "50 MHz"), ("U1", amp, ""), ("U2", buck, ""), ("U3", mcu, ""),
                           ("R1", two, "5 mΩ"), ("R2", two, "10 kΩ")):
        d.add_instance(Instance(ref, part, value=val))
    d.connect("OSC_EN", ("Y1", "1"), ("U3", "2"))
    d.connect("CLK50", ("Y1", "3"), ("U3", "1"))
    d.connect("V5", ("U2", "1"), ("R1", "1"), ("U1", "1"))
    d.net("V5").is_power = True
    d.connect("V5_SH", ("R1", "2"), ("U1", "2"))
    d.connect("FB1", ("U2", "3"), ("R2", "1"))
    d.connect("SPI_SCK", ("U3", "3"))
    d.connect("LINK_P", ("U3", "4"))
    d.connect("LINK_N", ("U3", "5"))
    d.connect("RESET_N", ("U3", "6"))
    d.connect("GND", ("Y1", "2"))
    d.connect("V3", ("Y1", "4"), ("U3", "7"), ("U1", "4"))
    d.net("V3").is_power = True
    return d


def test_categories_by_topology():
    c = classify(_board(), plane_nets={"V3"})
    assert c["CLK50"][0] == "clock"                    # oscillator output
    assert "OSC_EN" not in c                            # oscillator enable: a control line
    assert c["FB1"][0] == "sense"                       # regulator feedback
    assert c["V5_SH"][0] == "power"                     # current path through a shunt
    assert c["V5"][0] == "power"
    assert c["LINK_P"][0] == "pair" and c["LINK_N"][0] == "pair"
    assert "SPI_SCK" not in c and "RESET_N" not in c   # a bus clock and an active-low line: autorouted
    assert "V3" not in c and "GND" not in c             # plane and ground


def test_kelvin_pair_is_sense_and_overrides_apply():
    d = _board()
    d.connect("SNS_P", ("U1", "1"))
    d.nets["V5"].connections = [x for x in d.nets["V5"].connections if x.ref != "U1"]
    d.connect("SNS_N", ("U1", "2"))
    d.nets["V5_SH"].connections = [x for x in d.nets["V5_SH"].connections if x.ref != "U1"]
    c = classify(d, extra={"memory": [r"^LINK_"]}, exclude=[r"^CLK50$"])
    assert c["SNS_P"][0] == "sense" and "Kelvin" in c["SNS_P"][1]
    assert c["LINK_P"] == ("memory", "design pattern")
    assert "CLK50" not in c
    assert set(pairs(["A_P", "A_N", "B_N", "C+", "C-"])) == {"A_P", "A_N", "C+", "C-"}
    md = report_md(d, c)
    assert "## sense" in md and "SNS_P" in md


def test_pairs_with_lane_index_or_tag_after_p_n():
    from bdgen.layout.critical import pairs
    got = pairs(["MSS_SGMII_TXP0", "MSS_SGMII_TXN0", "SGMII1_TXP_C", "SGMII1_TXN_C", "RESET_N", "PCIE_PERST",
                 "PCIE_NERST"])
    assert got["MSS_SGMII_TXP0"] == "MSS_SGMII_TXN0" and got["SGMII1_TXN_C"] == "SGMII1_TXP_C"
    assert "RESET_N" not in got and "PCIE_PERST" not in got
