"""Which nets are routed by hand first: step 1 of the routing flow (FRAMEWORK.md).

The flow:

1. **Pre-route the critical nets by hand** (or by a script under their own rules) and lock them:
   high-speed and differential pairs, memory buses, clocks, analog and sense traces, and the power rails
   that are not planes.
2. **Autoroute the rest** with Freerouting, locally, in batches; a net with any locked copper is never
   given to the autorouter.
3. **Clean up by hand**, helped by a script that removes what is plainly redundant and lists the rest
   (acute angles, needless vias, stubs) for a person to judge.

This module answers step 1's question for a design: every net that should not be left to the
autorouter, with its category and the reason it was put there.  Topology decides first -- what the net
touches -- and names only fill in, because names mislead: an active-low ``_N`` is not half of a pair,
``ADCS_*`` is a bus to a module and not an ADC input, an SPI ``SCLK`` is a bus clock the autorouter
handles well.  A design adds its own categories or patterns (``extra``) and takes nets out (``exclude``).
"""
from __future__ import annotations

import re

#: categories, in the order a person routes them
CATEGORIES = ("memory", "pair", "clock", "sense", "power")

_PAIR_SUFFIX = (("_P", "_N"), ("P", "N"), ("_DP", "_DM"), ("+", "-"), ("_T", "_C"))
_CLOCK_PIN = re.compile(r"^(X?IN|XI|XO|XOUT|XTAL\w*|OSC\w*|CLK\w*|REFCLK\w*|EXTAL|XTAL[12])$", re.I)
_CLOCK_NAME = re.compile(r"(REFCLK|XTAL|_OSC|OSC_|PPS|^CLK\d|CLKGEN|_XI$|_XO$|OSCI|OSCO)", re.I)
_SENSE_PIN = re.compile(r"^(FB|VFB|FBK|SNS\w*|SENSE\w*|IN[+-]|INP|INN|ISNS\w*|VSNS\w*|IMON|VREF\w*|REFIN|"
                        r"CS[+-]|CSP|CSN|SET|ILIM)$", re.I)
_OSC_PART = re.compile(r"(XTAL|OSC|CRYSTAL|DSC\d|SIT\d|ASFL|ECS-|NX\d|ABM\d)", re.I)


def _prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]+", ref).group(0) if re.match(r"[A-Za-z]+", ref) else ""


def _ohms(value: str):
    m = re.match(r"\s*([0-9.]+)\s*(m|k|M)?\s*(Ω|R|ohm)", value or "")
    return float(m.group(1)) * {"m": 1e-3, "k": 1e3, "M": 1e6, None: 1.0}[m.group(2)] if m else None


def _ground(name: str) -> bool:
    n = name.upper()
    return n.startswith(("GND", "AGND", "DGND", "PGND", "VSS")) or n == "EARTH"


def pairs(names) -> dict:
    """{net: partner} for nets whose partner by suffix exists too."""
    s = set(names)
    out = {}
    for n in s:
        for p, q in _PAIR_SUFFIX:
            if n.endswith(p) and n[: -len(p)] + q in s:
                out[n], out[n[: -len(p)] + q] = n[: -len(p)] + q, n
        # P/N before a lane index or a short tag (TXP0/TXN0, TXP_C/TXN_C), when the partner exists
        for i, ch in enumerate(n):
            if ch in "PN" and i > 0 and re.fullmatch(r"\d*(_[A-Za-z0-9]*)?", n[i + 1:]) and n[i + 1:]:
                m = n[:i] + ("N" if ch == "P" else "P") + n[i + 1:]
                if m in s and n not in out:
                    out[n], out[m] = m, n
    return out


def classify(design, plane_nets=(), extra: dict = None, exclude=()) -> dict:
    """{net: (category, reason)} for the nets to pre-route.  ``plane_nets`` (served by a plane, reached
    through the fan-out) and ground are left out.  ``extra``: {category: [regex, ...]} matched on net
    names, applied first (a design's memory bus, its own clocks).  ``exclude``: regexes of nets to leave
    to the autorouter whatever they look like."""
    extra = extra or {}
    planes = set(plane_nets)
    out = {}
    names = [n for n in design.nets if not _ground(n) and n not in planes]
    skip = [re.compile(x) for x in exclude]
    names = [n for n in names if not any(x.search(n) for x in skip)]

    for cat, pats in extra.items():
        rx = [re.compile(p) for p in pats]
        for n in names:
            if n not in out and any(r.search(n) for r in rx):
                out[n] = (cat, "design pattern")
    for n, q in pairs(names).items():
        if n in out:
            continue
        # a pair into sense inputs (a current-sense amplifier's IN+/IN-) is a Kelvin sense pair
        sense = next(("%s pin %s" % (c.ref, design.instances[c.ref].part.pin(c.pin).name)
                      for c in design.nets[n].connections
                      if c.ref in design.instances and design.instances[c.ref].part.has_pin(c.pin)
                      and _prefix(c.ref) not in ("R", "C", "L", "FB", "D", "TP", "J")
                      and _SENSE_PIN.match(design.instances[c.ref].part.pin(c.pin).name)), None)
        out[n] = ("sense", "Kelvin pair with %s, %s" % (q, sense)) if sense else \
            ("pair", "differential pair with %s" % q)

    for n in names:
        if n in out:
            continue
        net = design.nets[n]
        if net.is_power:
            out[n] = ("power", "rail, not a plane")
            continue
        for c in net.connections:
            inst = design.instances.get(c.ref)
            if inst is None:
                continue
            pin = inst.part.pin(c.pin) if inst.part.has_pin(c.pin) else None
            pname = pin.name if pin else ""
            pre = _prefix(c.ref)
            label = " ".join((inst.part.key, inst.part.mpn, inst.value, inst.footprint or ""))
            is_osc = pre == "Y" or (pre in ("U", "X") and _OSC_PART.search(label))
            if is_osc and pin is not None:
                crystal = all(p.type.value == "passive" for p in inst.part.pins if p.name.upper() not in
                              ("GND", "VSS", "EP", "PAD")) and len(inst.part.pins) <= 4
                clock_out = pin.type.value == "output" or re.search(r"OUT|CLK|^XO|^XI|^X\d$", pname, re.I)
                control = re.search(r"^(EN|ENABLE|OE|ST|STBY|VDD|VCC|NC)", pname, re.I)
                if (crystal or clock_out) and not control:
                    out[n] = ("clock", "%s (%s) pin %s" % (c.ref, "crystal" if crystal else "oscillator",
                                                          pname or c.pin))
                    break
                continue
            if pre == "R" and (_ohms(inst.value) or 1e9) <= 1.0:
                out[n] = ("power", "current path through the %s %s shunt" % (c.ref, inst.value.split(" ")[0]))
                break
            if pre not in ("R", "C", "L", "FB", "D", "TP", "J") and pname:
                if _SENSE_PIN.match(pname):
                    out[n] = ("sense", "%s pin %s" % (c.ref, pname))
                    break
                if _CLOCK_PIN.match(pname) and not re.search(r"SCLK|SCK|SPI|I2C|SCL", n, re.I):
                    out[n] = ("clock", "%s pin %s" % (c.ref, pname))
                    break
        if n not in out and _CLOCK_NAME.search(n) and not re.search(r"_(OE|EN|REQ|SEL|STBY)(_N)?$", n, re.I):
            out[n] = ("clock", "name")
    return out


def report_md(design, classes: dict, routed: dict = None, title: str = "") -> str:
    """Markdown list of the nets to pre-route, by category; ``routed`` {net: "done" | "partial" | ...}
    adds a status column."""
    lines = ["# %s" % (title or "Nets to route before the autorouter (%s)" % design.name), "",
             "Step 1 of the routing flow: route these by hand (or by their own script) and lock them; the",
             "autorouter gets everything else and never a net with locked copper.", "",
             "| category | nets |", "|---|---|"]
    by = {}
    for n, (cat, why) in classes.items():
        by.setdefault(cat, []).append(n)
    for cat in CATEGORIES + tuple(sorted(set(by) - set(CATEGORIES))):
        if cat in by:
            lines.append("| %s | %d |" % (cat, len(by[cat])))
    for cat in CATEGORIES + tuple(sorted(set(by) - set(CATEGORIES))):
        if cat not in by:
            continue
        lines += ["", "## %s" % cat, "", "| net | pins | why |" + (" status |" if routed else ""),
                  "|---|---|---|" + ("---|" if routed else "")]
        for n in sorted(by[cat]):
            row = "| %s | %d | %s |" % (n, len(design.nets[n].connections), classes[n][1])
            if routed:
                row += " %s |" % routed.get(n, "")
            lines.append(row)
    return "\n".join(lines) + "\n"
