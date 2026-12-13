"""bdgen.readable: a small design drawn by a plan, then KiCad's netlist checked against the design pin by pin.

The drawing tests need KiCad's symbol libraries (and kicad-cli for the netlist and ERC); they skip when KiCad is not
installed. The drawing check (pymupdf) runs when the Python running the tests has pymupdf.
"""
from __future__ import annotations

import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bdgen.library import standard_library              # noqa: E402
from bdgen.model import Design, Instance, Rail           # noqa: E402
from bdgen.readable import kisch as K                    # noqa: E402
from bdgen.readable import netcompare, run, styles       # noqa: E402


def _kicad_symbols():
    try:
        return K.symbol_dir().is_dir()
    except FileNotFoundError:
        return False


def _kicad_cli():
    try:
        from bdgen.backends.kicad import find_cli
        return find_cli()
    except FileNotFoundError:
        return None


needs_kicad = pytest.mark.skipif(not _kicad_symbols(), reason="KiCad symbol libraries not installed")


def demo_design():
    """An LDO from a connector, a temperature sensor on its output with I2C pull-ups and decoupling."""
    lib = standard_library()
    d = Design("readable_demo")
    for ref, key, value in (("J1", "conn_header_2x10", ""), ("U1", "ldo_adp7118", ""), ("U2", "tmp116", ""),
                            ("C1", "C", "10 uF"), ("C2", "C", "10 uF"), ("C3", "C", "100 nF"),
                            ("R1", "R", "4.7 k"), ("R2", "R", "4.7 k"), ("R3", "R", "10 k")):
        d.add_instance(Instance(ref, lib.get(key), value=value))
    d.add_rail(Rail("+5V", 5.0, kind="input"))
    d.add_rail(Rail("+3V3", 3.3, source_ref="U1", parent="+5V", kind="ldo"))
    d.connect("+5V", ("J1", "1"), ("J1", "2"), ("U1", "VIN"), ("U1", "EN"), ("C1", "1"))
    d.connect("GND", ("J1", "3"), ("J1", "4"), ("U1", "3"), ("U1", "7"), ("C1", "2"), ("C2", "2"), ("C3", "2"),
              ("U2", "GND"), ("U2", "ADD0"))
    d.connect("+3V3", ("U1", "VOUT"), ("U1", "SENSE/ADJ"), ("C2", "1"), ("U2", "V+"), ("C3", "1"), ("R1", "1"),
              ("R2", "1"), ("R3", "1"))
    d.connect("I2C_SCL", ("U2", "SCL"), ("R1", "2"), ("J1", "5"))
    d.connect("I2C_SDA", ("U2", "SDA"), ("R2", "2"), ("J1", "6"))
    d.connect("TEMP_ALERT_N", ("U2", "ALERT"), ("R3", "2"), ("J1", "7"))
    d.instances["C3"].attributes["decouples"] = "U2"
    d.metadata["schematic_blocks"] = {"power": ["J1", "U1", "C1", "C2"], "sensor": ["U2", "C3", "R1", "R2", "R3"]}
    return d


def demo_plan():
    return types.SimpleNamespace(
        PLAN=[("power", "Input connector and 3.3 V LDO", [
                  ("Input connector J1", "", "power/J1 ", None, []),
                  ("3.3 V LDO (ADP7118)", "", "power/U1 ", None, [])]),
              ("sensor", "Board temperature sensor", [
                  ("Temperature sensor (TMP116)", "I2C address 0x48.", "sensor/U2 ", None, [])])],
        CONNECTOR_KEYS=("conn_",),
        SETTINGS=dict(project="demo", library="DEMO", company="", date="2026-12-13", rev="test"))


@needs_kicad
def test_readable_demo_netlist(tmp_path):
    d, plan = demo_design(), demo_plan()
    run.configure(**plan.SETTINGS)
    res = run.draw(d, plan, tmp_path, title="Readable demo", log=lambda *_: None)
    assert res["pages"] == 2
    assert res["problems"] == 0, res["report"]
    assert res["drawn"] == set(d.instances)
    assert (tmp_path / "demo.kicad_sch").is_file() and (tmp_path / "demo_gen.kicad_sym").is_file()
    cli = _kicad_cli()
    if not cli:
        pytest.skip("kicad-cli not installed")
    chk = run.check(d, tmp_path, res["drawn"], cli=cli, check_python=os.environ.get("CHECK_PYTHON"),
                    log=lambda *_: None)
    assert chk["pins"] == sum(len(n.connections) for n in d.nets.values())
    assert chk["wrong"] == 0, chk["wrong_list"]
    assert chk["erc"] == 0
    # the KiCad netlist compared with itself through netcompare (parser smoke test: every net and part read)
    comps, nets = netcompare.parse(str(tmp_path / "demo.net"))
    assert set(comps) == set(d.instances)
    assert {n.rsplit("/", 1)[-1] for n in nets} >= {"I2C_SCL", "I2C_SDA", "TEMP_ALERT_N", "+3V3", "+5V", "GND"}


def test_unit_style_by_part_key_and_unused_warning():
    """A unit style keyed by the bdgen part key still applies after an MPN change; an entry that matches nothing is
    reported instead of silently dropped."""
    run.configure(library="DEMO")
    sym = K.make_symbol("NEWMPN-Q1", [("U", [("1", "IN", "input"), ("2", "EN", "input")],
                                       [("3", "OUT", "output"), ("4", "GND", "power_in")])], "U")
    rec = dict(sym=sym, ref="U9", key="sup1", unit=1, nets={})
    grp = types.SimpleNamespace(recs=[rec])
    said = []
    styles.apply([grp], {"sup1": [dict(L=["IN", 2, "EN"], R=["OUT"], B=["GND"])],
                         "OLDMPN": [dict(L=["IN"], R=["OUT"])]}, warn=said.append)
    assert rec["sym"] is not sym and rec["sym"].lib_id == "DEMO:NEWMPN-Q1"
    assert rec["sym"].pins["4"][5] == 90          # GND moved to the bottom side by the style
    assert said and "OLDMPN" in said[0] and "sup1" not in said[0]
