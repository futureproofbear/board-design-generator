"""Netlist building blocks for what vendors do not model, each stated with what it leaves out.

Use a vendor model where one exists (models.py); use these for sources and for parts whose detail does not
matter to the question being asked, and say so in the report.
"""
from __future__ import annotations

import numpy as np


def fit_iv_shape(voc: float, isc: float, vmp: float) -> float:
    """Shape voltage ``a`` of I(V) = Isc (1 - exp((V - Voc)/a)) that puts the maximum power point at ``vmp``."""
    v = np.linspace(0, voc, 40001)
    best = None
    for a in np.linspace(voc * 0.002, voc * 0.2, 4000):
        p = v * isc * (1 - np.exp((v - voc) / a))
        err = abs(v[p.argmax()] - vmp)
        if best is None or err < best[0]:
            best = (err, a)
    return float(best[1])


def solar_string(name: str, node: str, voc: float, isc: float, vmp: float, irradiance: str = "1",
                 ref: str = "0") -> tuple:
    """A solar string (or parallel group) as a behavioural current source into ``node``: Voc, Isc and Vmp from
    the cell datasheet scaled to the string and temperature, an exponential I-V curve fitted to Vmp.
    ``irradiance`` is an expression scaling Isc (e.g. "(1-0.4*(time>12m))").
    Leaves out: series and shunt resistance as separate terms, the cells' capacitance, bypass diodes.
    Returns (netlist text, {a, vmp, imp, pmax})."""
    a = fit_iv_shape(voc, isc, vmp)
    v = np.linspace(0, voc, 40001)
    i = isc * (1 - np.exp((v - voc) / a))
    k = (v * i).argmax()
    text = ("B_%s %s %s I=%.6g*%s*(1-exp(limit((V(%s)-%.6g)/%.6g,-50,10)))\n"
            "R_%s_leak %s %s 1Meg" % (name, ref, node, isc, irradiance, node, voc, a, name, node, ref))
    return text, {"a": a, "vmp": float(v[k]), "imp": float(i[k]), "pmax": float(v[k] * i[k])}


def single_pole_opamp(name: str = "OPAMP", a0_db: float = 100.0, gbw: float = 1.2e6, vol: float = 0.02,
                      headroom: float = 1.5, rout: float = 50.0) -> str:
    """Subcircuit ``name inp inn out vcc``: one pole, gain a0, gain-bandwidth gbw, output from ``vol`` to
    vcc - ``headroom`` behind ``rout``. Leaves out: slew rate, input range limits, output current limits
    (an LM358-class output sinks only tens of microamps near ground: check that separately)."""
    a0 = 10 ** (a0_db / 20)
    gm = 1e-3
    r = a0 / gm
    c = gm / (2 * np.pi * gbw)
    return ("\n".join([
        ".subckt %s inp inn out vcc" % name,
        "G1 0 n1 inp inn %g" % gm,
        "R1 n1 0 %g" % r,
        "C1 n1 0 %g" % c,
        "B1 n2 0 V=limit(V(n1),%g,V(vcc)-%g)" % (vol, headroom),
        "R2 n2 out %g" % rout,
        ".ends"]))


def ideal_diode_model(name: str = "DIDEAL", ron: float = 5e-3, roff: float = 10e6) -> str:
    """LTspice ideal diode (piecewise linear): stands in for an ideal-diode controller and its FET.
    Leaves out: the controller's turn-on time, reverse-recovery threshold and gate drive."""
    return ".model %s D(Ron=%g Roff=%g Vfwd=0)" % (name, ron, roff)


def shunt_reference_model(name: str = "DREF", vz: float = 2.5, zz: float = 0.9) -> str:
    """A shunt reference as an LTspice ideal diode with Vfwd = Vz and Ron = the datasheet dynamic impedance.
    Leaves out: the minimum operating current (check the bias current separately), noise, drift."""
    return ".model %s D(Ron=%g Roff=100Meg Vfwd=%g)" % (name, zz, vz)
