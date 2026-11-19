"""Vendor SPICE models: where each comes from, how its pins are ordered, and how it was checked.

Vendor models are the vendors' copyright and are not committed to design repos. A design declares the models
it needs as ``ModelSpec`` entries; ``include_line`` finds the file in the LTspice library (or a directory in
BDGEN_SPICE_MODELS) and fails with download instructions when it is missing. Before a model is trusted,
check it against its datasheet (``check_fet`` for transistors) and record the result.

Pin order is the most common silent error: LTspice's contributed EPC models are ``D G S`` while EPC's own
library is ``gatein drainin sourcein``. ``ModelSpec.pins`` states the order once and ``instance`` uses it.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field

from bdgen.sim.runner import ltspice_lib_dir, run_ltspice, write_netlist


class ModelMissing(FileNotFoundError):
    pass


@dataclass
class ModelSpec:
    name: str                 # subcircuit name as the netlist uses it
    lib: str                  # file name, searched under the LTspice lib/sub tree and BDGEN_SPICE_MODELS
    pins: tuple               # subcircuit pin names in order, e.g. ("G", "D", "S")
    vendor: str = ""
    source: str = ""          # where to download it
    licence: str = ""         # e.g. "vendor copyright, not redistributable"
    encrypted: bool = False   # encrypted models run in LTspice only
    datasheet: dict = field(default_factory=dict)   # figures the model is checked against
    directive: str = ".lib"   # ".lib" or ".include"

    def path(self) -> str:
        roots = [os.path.join(ltspice_lib_dir(), "sub")]
        roots += [p for p in os.environ.get("BDGEN_SPICE_MODELS", "").split(os.pathsep) if p]
        for root in roots:
            direct = os.path.join(root, self.lib)
            if os.path.isfile(direct):
                return direct
            for dirpath, _dirs, files in os.walk(root):
                if os.path.basename(self.lib) in files:
                    return os.path.join(dirpath, os.path.basename(self.lib))
        raise ModelMissing("SPICE model %s (%s) not found under %s. Get it from %s%s"
                           % (self.name, self.lib, " or ".join(roots), self.source or "the vendor",
                              (" (%s)" % self.licence) if self.licence else ""))

    def include_line(self) -> str:
        return '%s "%s"' % (self.directive, self.path())

    def instance(self, ref: str, **nets) -> str:
        """``X<ref>`` line with nets given by pin name: spec.instance("QT", G="TG", D="VIN", S="SW")."""
        missing = [p for p in self.pins if p not in nets]
        if missing:
            raise ValueError("%s: no net for pin(s) %s" % (self.name, ", ".join(missing)))
        return "X%s %s %s" % (ref, " ".join(nets[p] for p in self.pins), self.name)


def check_fet(spec: ModelSpec, workdir: str, vgs: float, id_a: float, vds_c: float, gate="G", drain="D",
              source="S") -> dict:
    """Measure an N-channel FET model: RDS(on) at (vgs, id_a) and CISS, COSS at vds_c (1 MHz small signal),
    the conditions a datasheet states them at. Returns {rds, ciss, coss}."""
    os.makedirs(workdir, exist_ok=True)

    def inst(ref, g, d, s):
        return spec.instance(ref, **{gate: g, drain: d, source: s})

    ac = os.path.join(workdir, spec.name + "_cap.cir")
    write_netlist(ac, "%s capacitance check" % spec.name, "\n".join([
        spec.include_line(),
        inst("2", "g2", "d2", "0"), "VD2 d2 0 %g" % vds_c, "VG2 g2 0 0 AC 1",
        inst("3", "0", "d3", "0"), "VD3 d3 0 %g AC 1" % vds_c,
        ".ac list 1Meg",
        ".meas AC iciss FIND mag(I(VG2)) AT 1Meg",
        ".meas AC icoss FIND mag(I(VD3)) AT 1Meg"]))
    r = run_ltspice(ac, ascii=True, read=False)
    db = lambda nm: float(re.search(nm + r".*?=\(([0-9.eE+-]+)dB", r["log"]).group(1))
    w = 2 * math.pi * 1e6
    ciss, coss = 10 ** (db("iciss") / 20) / w, 10 ** (db("icoss") / 20) / w
    dc = os.path.join(workdir, spec.name + "_rds.cir")
    write_netlist(dc, "%s RDS(on) check" % spec.name, "\n".join([
        spec.include_line(), inst("1", "g1", "d1", "0"), "VG1 g1 0 %g" % vgs, "I1 0 d1 %g" % id_a,
        ".op", ".meas OP vds FIND V(d1)"]))
    log = run_ltspice(dc, ascii=True, read=False)["log"]
    vds = float(re.search(r"vds.*?=\s*([0-9.eE+-]+)", log).group(1))
    return {"rds": vds / id_a, "ciss": ciss, "coss": coss}
