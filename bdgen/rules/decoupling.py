"""Decoupling and bulk capacitance rules."""
from __future__ import annotations

import re

from bdgen.model import Severity
from bdgen.rules import Rule

#: KiCad symbols that are capacitors (Device library), for designs built from
#: stock symbols rather than the bdgen library's generic "C"
_CAP_SYMBOLS = {"C", "C_Small", "C_Polarized", "C_Polarized_Small", "CP",
                "CP_Small", "C_Feedthrough"}


def is_capacitor(inst) -> bool:
    """A capacitor placement, whichever library the part came from."""
    part = inst.part
    if part.key == "C" or part.attributes.get("passive_class") == "C":
        return True
    return (part.attributes.get("kicad_lib") == "Device"
            and part.attributes.get("kicad_symbol") in _CAP_SYMBOLS)


def capacitance_uf(value: str):
    """Capacitance in uF from a value such as "10uF", "4.7 µF 16 V X7R",
    "100n", "220 nF"; None when there is no capacitance in it.  The first
    number-with-unit wins, so a voltage or tolerance after it is ignored."""
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([pnuµμm])\s*f?\b",
                  value.replace(",", "."), re.IGNORECASE)
    if not m:
        return None
    unit = m.group(2).lower().replace("μ", "u").replace("µ", "u")
    return float(m.group(1)) * {"p": 1e-6, "n": 1e-3, "u": 1.0, "m": 1e3}[unit]

#: Minimum high-frequency decoupling caps per power pin, by rail role.
#: Microchip UG0726 asks for roughly one 100 nF per VDD pin group plus bulk;
#: the analogue rails on the signal chain are held to a stricter ratio.
CAPS_PER_PIN = {
    "core": 0.75,
    "io": 0.5,
    "analog": 1.0,
    "default": 0.5,
}

ANALOG_HINTS = ("AVDD", "VDDA", "VREF", "OVDD", "VCC_CLK", "VCCA")
CORE_HINTS = ("VDD", "VCCINT", "VCCPINT", "VCCBRAM", "CORE")


def _role(supply: str) -> str:
    s = supply.upper()
    if any(h in s for h in ANALOG_HINTS):
        return "analog"
    if s.startswith("VDDI") or "VCCO" in s or "_IO" in s:
        return "io"
    if any(s.startswith(h) for h in CORE_HINTS):
        return "core"
    return "default"


class DecouplingCoverage(Rule):
    id = "power.decoupling"
    description = "Each supply group needs enough local decoupling"
    severity = Severity.WARNING

    def check(self, design, ctx):
        # Map each rail net to the capacitors sitting on it.
        caps_on: dict = {}
        for ref, inst in design.instances.items():
            if not is_capacitor(inst):
                continue
            nets = design.nets_on(ref)
            for name in nets:
                caps_on[name] = caps_on.get(name, 0) + 1

        for ref, inst in sorted(design.instances.items()):
            if not inst.part.rails and not inst.part.banks:
                continue
            supplies: dict = {}
            for p in inst.part.pins:
                if p.type.value == "power_in" and p.supply and p.supply not in (
                        "GND", "VSS", "AGND"):
                    supplies[p.supply] = supplies.get(p.supply, 0) + 1

            for supply, pin_count in sorted(supplies.items()):
                pins = inst.part.power_pins(supply)
                net = design.net_of(ref, pins[0].number) if pins else None
                if net is None:
                    continue
                role = _role(supply)
                need = max(1, int(round(pin_count * CAPS_PER_PIN[role])))
                have = caps_on.get(net.name, 0)
                if have < need:
                    yield self.warn(
                        "%s %s (%d pins, %s rail): %d decoupling cap(s) on %s, "
                        "want >= %d" % (ref, supply, pin_count, role, have,
                                        net.name, need),
                        refs=(ref,), nets=(net.name,),
                        fix={"action": "add_decoupling", "ref": ref,
                             "net": net.name, "count": need - have,
                             "value": "100nF" if role != "core" else "22nF"},
                        data={"have": have, "need": need, "role": role})


class BulkCapacitance(Rule):
    id = "power.bulk_capacitance"
    description = "Every generated rail needs bulk capacitance at its source"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for name, rail in sorted(design.rails.items()):
            if rail.kind == "input":
                continue
            net = design.nets.get(name)
            if net is None:
                continue
            bulk = 0
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not is_capacitor(inst):
                    continue
                uf = capacitance_uf(inst.value)
                if uf is not None and uf >= 1.0:
                    bulk += uf
            if bulk < 4.7:
                yield self.warn(
                    "rail %s has %.1f uF of bulk capacitance; want >= 4.7 uF"
                    % (name, bulk), nets=(name,),
                    fix={"action": "add_bulk_cap", "net": name,
                         "value": "22uF"})


class SupportPartOwnership(Rule):
    """Guard against a whole class of bug: information the call site had and
    the data model threw away.

    A two-terminal support part carries no placement signal in the netlist --
    a decap's only nets are a rail and a ground plane, both of which touch
    half the board.  Downstream placement therefore has to *reconstruct* who
    each one serves, and reconstruction is guesswork exactly where it matters:
    when an FPGA and the PMIC feeding it share a rail, the netlist cannot say
    which of them a given 100 nF belongs beside, and getting it wrong drags
    core decoupling to the power corner.

    The builder knows the answer at the moment it creates the part.  This rule
    fires when that was not written down, so the omission surfaces here rather
    than as a quietly poor floorplan.
    """
    id = "layout.support_ownership"
    description = ("Every two-terminal support part records the part it "
                   "serves, so placement is not left to reconstruct it")
    severity = Severity.WARNING

    def check(self, design, ctx):
        from bdgen.builder import SUPPORT_PREFIXES, _prefix

        for ref, inst in sorted(design.instances.items()):
            if _prefix(ref) not in SUPPORT_PREFIXES:
                continue
            if inst.attributes.get("decouples"):
                continue
            # Board artwork is not a support part. A test point serves the
            # *rail* it probes, and a fiducial serves nothing at all -- there
            # is no owning device to record, so asking for one would be a
            # warning nobody can ever clear.
            if (inst.attributes.get("board_feature")
                    or inst.part.attributes.get("board_feature")):
                continue
            nets = [n for n in design.nets.values()
                    if any(c.ref == ref for c in n.connections)]
            actives = {c.ref for n in nets for c in n.connections
                       if _prefix(c.ref) not in SUPPORT_PREFIXES}
            # Two or more active endpoints is a real relationship -- series
            # termination, AC coupling -- and the netlist already carries it.
            if len(actives) >= 2:
                continue
            yield self.warn(
                "%s serves no recorded part; placement would have to guess"
                % ref, refs=(ref,),
                nets=tuple(sorted(n.name for n in nets))[:4],
                fix={"action": "record_owner", "ref": ref,
                     "how": "b.owned_by(<ic>) around the call, owner=<ic>, "
                            "or builder.resolve_ownership(design)"},
                data={"active_endpoints": sorted(actives)})


#: Generic decoupling-loop distance guidance, by rail role (the same
#: taxonomy ``CAPS_PER_PIN`` uses). Pad-to-pad, because that is the loop
#: length that actually gets routed -- see ``layout.matched_distance``'s own
#: note on the same point. These are industry-guideline nominals (tighter
#: loop for faster switching), **not swept or fitted against this board** --
#: unlike ``calibration.SPREAD0``, there is no sweep backing these numbers,
#: and that absence is the honest thing to say about them, not something to
#: paper over with false precision.
DECAP_DISTANCE_MM = {
    "core": 3.0,
    "analog": 4.0,
    "io": 6.0,
    "default": 6.0,
}


class DecapDistance(Rule):
    id = "power.decap_distance"
    description = "A decoupling cap sits close to the pin it serves"
    severity = Severity.WARNING

    def check(self, design, ctx):
        from bdgen.layout import pipeline as _pipeline
        from bdgen.rules.layout import _layout, _pad_distance

        layout, lctx = _layout(ctx)
        if layout is None or lctx is None:
            return

        for cap_ref, owner in _pipeline.ownership_pairs(design):
            inst = design.instances.get(cap_ref)
            if inst is None or not is_capacitor(inst):
                continue        # decoupling ownership only; SET/ILIM-style
                                 # resistors share the same attribute
            d = _pad_distance(design, lctx, layout, cap_ref, owner)
            if d is None:
                continue
            owner_nets = set(design.nets_on(owner))
            supply = next((n for n in design.nets_on(cap_ref)
                          if n in owner_nets), "")
            role = _role(supply) if supply else "default"
            limit = DECAP_DISTANCE_MM[role]
            if d > limit:
                yield self.warn(
                    "%s decouples %s %.1f mm away (pad to pad); %s-rail "
                    "guideline is %.1f mm" % (cap_ref, owner, d, role, limit),
                    refs=(cap_ref, owner),
                    fix={"action": "move_closer", "refs": [cap_ref, owner],
                         "max_mm": limit},
                    data={"actual_mm": round(d, 2), "guideline_mm": limit,
                          "role": role, "note": "guideline, not a fitted "
                          "or swept constant"})


def rules():
    return [DecouplingCoverage(), BulkCapacitance(), SupportPartOwnership(),
            DecapDistance()]
