"""PCB stackup definition and impedance sanity-checking.

The stackup is a placement input, not a routing detail: it fixes the escape
geometry under the BGA, and therefore the keepouts every nearby component has
to respect.  It also fixes trace widths, so it has to be settled before anyone
places a part.

The impedance model here is the standard closed-form approximation (IPC-2141
style) rather than a field solver.  It is accurate to a few percent for
ordinary geometries and is meant for choosing a starting stack, not for signing
one off -- the fabricator's own solver decides the final numbers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Layer:
    name: str
    kind: str                 # signal | plane | mixed
    purpose: str = ""
    copper_um: float = 35.0   # 1 oz = 35 um
    #: dielectric *below* this layer, in mm, and its Dk
    dielectric_mm: float = 0.0
    dk: float = 4.3
    #: net(s) poured on this layer.  One name floods the layer; several make
    #: it a split plane, and :mod:`bdgen.layout.pour` derives the regions from
    #: where those nets' pads landed.
    #:
    #: Declared rather than read out of ``purpose``, which is prose for a
    #: human.  Inferring "VDD_1V05 core flood" -> ``VDD_1V05`` works until a
    #: rail is renamed in the netlist, at which point the layer silently pours
    #: nothing and the only symptom is a bare Gerber -- the failure this field
    #: exists to make impossible.  ``purpose`` stays as the note; ``pour`` is
    #: the data, and :meth:`Stackup.check` compares the two states it can:
    #: a plane with no pour is reported.
    pour: tuple = ()


@dataclass
class Stackup:
    name: str
    layers: list = field(default_factory=list)
    finished_thickness_mm: float = 1.6
    material: str = "FR-4, mid-Dk (Dk 4.3 at 1 GHz)"
    notes: str = ""
    #: Via technologies the fabricator will drill, beyond through vias, as
    #: pairs of *signal layer names*: ``(("L1_TOP", "L3_SIG2"),)`` declares a
    #: blind via from the top layer to the first inner signal layer.  Empty
    #: means through vias only, which is every standard multilayer tier.
    #:
    #: This is a fab-tier and cost decision, so it lives on the stackup where
    #: the other fab-facing facts are, and is read by the router (to know what
    #: it may drill), the emitter (to write the span) and the project rules
    #: (to let DRC enforce it).  See D-080 for what happens when the three
    #: disagree, and D-081 for why a board would declare one.
    via_technology: tuple = ()

    def via_types(self) -> list:
        """``(lo, hi)`` signal-layer index spans, smallest first, through last.

        Indices are into :meth:`signal_layers`, which is how the router counts
        layers.  A declared pair naming a layer that is not a signal layer is
        reported by raising, because a blind via to a plane is not a routing
        resource and a silently dropped declaration is the D-080 failure again.
        """
        sig = [l.name for l in self.signal_layers()]
        out = []
        for a, b in self.via_technology:
            if a not in sig or b not in sig:
                raise ValueError("via_technology names %r-%r but the signal "
                                 "layers are %s" % (a, b, sig))
            i, j = sig.index(a), sig.index(b)
            out.append((min(i, j), max(i, j)))
        out = sorted(set(out), key=lambda t: (t[1] - t[0], t[0]))
        if (0, len(sig) - 1) not in out:
            out.append((0, len(sig) - 1))
        return out

    @property
    def layer_count(self) -> int:
        return len(self.layers)

    def signal_layers(self) -> list:
        return [l for l in self.layers if l.kind == "signal"]

    def planes(self) -> list:
        return [l for l in self.layers if l.kind == "plane"]

    def pour_nets(self) -> dict:
        """``{layer name: (net, ...)}`` for every layer declaring a pour."""
        return {l.name: tuple(l.pour) for l in self.layers if l.pour}

    def reference_for(self, index: int) -> tuple:
        """Nearest plane above and below a layer index."""
        above = next((self.layers[i].name for i in range(index - 1, -1, -1)
                      if self.layers[i].kind == "plane"), None)
        below = next((self.layers[i].name for i in range(index + 1,
                                                         len(self.layers))
                      if self.layers[i].kind == "plane"), None)
        return above, below

    def check(self) -> list:
        """Structural problems a fabricator or an SI engineer would flag."""
        issues = []
        n = len(self.layers)
        if n % 2:
            issues.append("odd layer count (%d); boards are built in pairs"
                          % n)
        for i, layer in enumerate(self.layers):
            if layer.kind != "signal":
                continue
            above, below = self.reference_for(i)
            outer = i == 0 or i == n - 1
            if not above and not below:
                issues.append("%s has no reference plane" % layer.name)
            elif not (above and below) and not outer:
                # An outer layer is microstrip and references the one plane
                # beneath it; that is normal.  An *inner* signal layer with a
                # single reference is not.
                issues.append("%s is an inner layer referenced on one side "
                              "only; returns have nowhere to go at a layer "
                              "change" % layer.name)
        # A plane that names no net is copper nobody will ever pour.  This is
        # the check the project did not have: six plane layers were declared,
        # emitted bare, and exported as Gerbers holding zero region fills,
        # while every impedance target and every return path in the design
        # assumed they were solid.  Nothing compared "the stack says plane"
        # against "something poured it", so nothing reported it.
        for layer in self.layers:
            if layer.kind == "plane" and not layer.pour:
                issues.append("%s is a plane with no pour net declared; it "
                              "will be emitted bare and reference nothing"
                              % layer.name)
        # A multilayer is pressed symmetric about its centre; a mismatched
        # mirror pair bows, and the fab sends the stack-up back after routing.
        for i in range(n // 2):
            a, b = self.layers[i], self.layers[n - 1 - i]
            if abs(a.copper_um - b.copper_um) > 3.0:
                issues.append("%s and %s are mirror layers with %g and %g um "
                              "copper; the stack is not symmetric"
                              % (a.name, b.name, a.copper_um, b.copper_um))
        for i in range((n - 1) // 2):
            da = self.layers[i].dielectric_mm
            db = self.layers[n - 2 - i].dielectric_mm
            if abs(da - db) > 0.05 * max(da, db):
                issues.append("the dielectrics below %s and %s are mirror "
                              "gaps of %g and %g mm; the stack is not "
                              "symmetric" % (self.layers[i].name,
                                             self.layers[n - 2 - i].name,
                                             da, db))
        # adjacent signal layers couple into each other
        for a, b in zip(self.layers, self.layers[1:]):
            if a.kind == "signal" and b.kind == "signal":
                issues.append("%s and %s are adjacent signal layers with no "
                              "plane between them" % (a.name, b.name))
        return issues

    def text(self) -> str:
        w = max(len(l.name) for l in self.layers)
        out = ["%s  --  %d layers, %.2f mm finished, %s"
               % (self.name, self.layer_count, self.finished_thickness_mm,
                  self.material),
               "=" * 78,
               "%-3s %-*s %-8s %-7s %-8s %-24s %s"
               % ("#", w, "LAYER", "KIND", "Cu(um)", "DIEL(mm)", "POUR",
                  "PURPOSE")]
        for i, l in enumerate(self.layers, 1):
            out.append("%-3d %-*s %-8s %-7.0f %-8s %-24s %s"
                       % (i, w, l.name, l.kind, l.copper_um,
                          ("%.3f" % l.dielectric_mm) if l.dielectric_mm
                          else "-", " / ".join(l.pour) or "-", l.purpose))
        problems = self.check()
        out.append("-" * 78)
        out.append("structure: " + ("clean" if not problems
                                    else "%d issue(s)" % len(problems)))
        for p in problems:
            out.append("   " + p)
        if self.notes:
            out.append("")
            out.append(self.notes)
        return "\n".join(out)


# --------------------------------------------------------------------------
# Impedance
# --------------------------------------------------------------------------

def microstrip_z0(w_mm: float, h_mm: float, t_mm: float = 0.035,
                  dk: float = 4.3) -> float:
    """Single-ended microstrip characteristic impedance, IPC-2141."""
    w, h = w_mm * 1000, h_mm * 1000          # mils-agnostic; ratio only
    t = t_mm * 1000
    return (87.0 / math.sqrt(dk + 1.41)) * math.log(
        5.98 * h / (0.8 * w + t))


def stripline_z0(w_mm: float, h_mm: float, t_mm: float = 0.035,
                 dk: float = 4.3) -> float:
    """Single-ended symmetric stripline, IPC-2141.  h is plane-to-plane."""
    w, h = w_mm * 1000, h_mm * 1000
    t = t_mm * 1000
    return (60.0 / math.sqrt(dk)) * math.log(
        1.9 * (2 * h + t) / (0.8 * w + t))


def differential_z0(single_z0: float, w_mm: float, s_mm: float,
                    stripline: bool = True) -> float:
    """Edge-coupled differential impedance from the single-ended value."""
    k = 0.748 if stripline else 0.96
    return 2 * single_z0 * (1 - k * math.exp(-2.9 * s_mm / w_mm))


def solve_width(target_z0: float, h_mm: float, dk: float = 4.3,
                stripline: bool = True, t_mm: float = 0.035) -> float:
    """Trace width, in mm, that lands nearest a single-ended target."""
    fn = stripline_z0 if stripline else microstrip_z0
    lo, hi = 0.02, 2.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if fn(mid, h_mm, t_mm, dk) > target_z0:
            lo = mid                      # wider trace -> lower Z0
        else:
            hi = mid
    return round((lo + hi) / 2, 4)


def solve_diff(target_zdiff: float, h_mm: float, gap_mm: float,
               dk: float = 4.3, stripline: bool = True,
               t_mm: float = 0.035) -> tuple:
    """(width, achieved Zdiff) for a differential target at a fixed gap.

    Solving the single-ended value and hoping the pair lands on target is the
    classic mistake: edge coupling pulls the differential impedance *down*, so
    a pair built from 50 ohm traces comes out well under 100.
    """
    fn = stripline_z0 if stripline else microstrip_z0
    lo, hi = 0.02, 2.0
    for _ in range(60):
        mid = (lo + hi) / 2
        z = differential_z0(fn(mid, h_mm, t_mm, dk), mid, gap_mm, stripline)
        if z > target_zdiff:
            lo = mid                      # wider -> lower Zdiff
        else:
            hi = mid
    w = round((lo + hi) / 2, 4)
    return w, round(differential_z0(fn(w, h_mm, t_mm, dk), w, gap_mm,
                                    stripline), 1)
