"""bdgen.sim: reading .raw files (ASCII and binary), netlist title line, waveform measurements, checks and
report, the solar-string fit, model pin order; one live LTspice run when LTspice is installed."""
from __future__ import annotations

import os
import struct
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bdgen.sim import Check, Report, SimulatorNotFound, Waveforms, blocks, find_ltspice, read_raw, run_ltspice  # noqa: E402
from bdgen.sim import write_netlist  # noqa: E402
from bdgen.sim.models import ModelMissing, ModelSpec  # noqa: E402


def _header(names, npoints, flags="real forward"):
    lines = ["Title: t", "Date: x", "Plotname: Transient Analysis", "Flags: " + flags,
             "No. Variables: %d" % len(names), "No. Points: %d" % npoints, "Variables:"]
    lines += ["\t%d\t%s\t%s" % (i, n, "time" if i == 0 else "voltage") for i, n in enumerate(names)]
    return "\n".join(lines) + "\n"


def test_read_ascii_raw_utf16(tmp_path):
    t = [0.0, 1e-3, 2e-3]
    v = [0.0, 1.0, 2.0]
    body = _header(["time", "V(a)"], 3) + "Values:\n" + "".join(
        "%d\t%g\n\t%g\n" % (i, t[i], v[i]) for i in range(3))
    p = tmp_path / "a.raw"
    p.write_bytes(body.encode("utf-16-le"))
    w = read_raw(str(p))
    assert list(w.t) == t and list(w.trace("v(A)")) == v


def test_read_binary_raw_float32_with_double_time(tmp_path):
    names = ["time", "V(a)", "I(L1)"]
    rows = [(0.0, 1.0, 0.5), (1e-6, 2.0, 0.25), (2e-6, 3.0, 0.125)]
    body = _header(names, 3).encode("latin-1") + b"Binary:\n"
    for r in rows:
        body += struct.pack("<dff", -r[0] if r[0] else 0.0, r[1], r[2])     # LTspice may flag time by sign
    p = tmp_path / "b.raw"
    p.write_bytes(body)
    w = read_raw(str(p))
    assert np.allclose(w.t, [0, 1e-6, 2e-6]) and np.allclose(w.trace("I(L1)"), [0.5, 0.25, 0.125])


def test_write_netlist_title_and_end(tmp_path):
    p = write_netlist(str(tmp_path / "n.cir"), "my case", '.include "x.lib"\nR1 a 0 1')
    lines = open(p).read().splitlines()
    assert lines[0].startswith("* my case") and lines[1].startswith(".include") and lines[-1] == ".end"


def test_waveform_mean_is_time_weighted_and_settling():
    t = np.array([0.0, 1.0, 1.001, 3.0])
    y = np.array([0.0, 0.0, 1.0, 1.0])
    w = Waveforms({"time": t, "V(x)": y})
    assert abs(w.mean("V(x)", 0, 3) - (0.0005 + 1.999) / 3) < 1e-6
    assert w.settle_time("V(x)", 1.0, 0.01) == pytest.approx(1.001)
    assert w.settle_time("V(x)", 2.0, 0.01) is None


def test_checks_and_report():
    r = Report("t")
    r.add(Check("c", "in", 5.0, lo=4, hi=6, unit="V"), Check("c", "out", 7.0, hi=6, unit="V", basis="req"))
    assert not r.passed
    md = r.to_markdown()
    assert "FAIL" in md and "4 to 6 V" in md and "<= 6 V" in md


def test_solar_fit_puts_mpp_at_vmp():
    text, info = blocks.solar_string("S", "SA", voc=24.3, isc=1.04, vmp=21.7)
    assert abs(info["vmp"] - 21.7) < 0.05 and info["pmax"] > 21 and "B_S 0 SA" in text


def test_model_spec_pin_order_and_missing():
    m = ModelSpec("EPCX", "no_such_file_x.lib", pins=("G", "D", "S"), source="the vendor site")
    assert m.instance("Q1", D="VIN", G="TG", S="SW") == "XQ1 TG VIN SW EPCX"
    with pytest.raises(ValueError):
        m.instance("Q1", D="VIN", G="TG")
    with pytest.raises(ModelMissing):
        m.path()


def _have_ltspice():
    try:
        find_ltspice()
        return True
    except SimulatorNotFound:
        return False


@pytest.mark.skipif(not _have_ltspice(), reason="LTspice not installed")
def test_live_ltspice_rc(tmp_path):
    p = write_netlist(str(tmp_path / "rc.cir"), "rc", "V1 a 0 PULSE(0 1 0 1n 1n 1 2)\nR1 a b 1k\nC1 b 0 1u\n"
                      ".tran 0 5m 0 10u")
    w = run_ltspice(p)["waveforms"]
    assert abs(w.last("V(b)", 1e-4) - (1 - np.exp(-5))) < 0.01


def test_settle_time_with_ripple_bound_and_no_edge_artefact():
    t = np.linspace(0, 10e-3, 20001)
    y = 22.0 + 0.05 * np.sin(2 * np.pi * 400e3 * t)                  # ripple inside the band
    y[(t > 2e-3) & (t < 2.3e-3)] = 20.0                                # first disturbance, settled by 2.3 ms
    y[(t > 6e-3) & (t < 6.1e-3)] = 25.0                                # second disturbance, outside the window
    w = Waveforms({"time": t, "V(x)": y})
    assert w.settle_time("V(x)", 22.0, 0.5, after=2e-3, until=6e-3, smooth=5e-6) == pytest.approx(2.3e-3, abs=2e-5)
    assert w.settle_time("V(x)", 22.0, 0.5, after=6e-3, smooth=5e-6) == pytest.approx(6.1e-3, abs=2e-5)
