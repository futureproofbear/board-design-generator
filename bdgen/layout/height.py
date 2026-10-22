"""Component height above the board -- the framework's largest missing input.

Placement and every rule in :mod:`bdgen.rules.layout` work in two dimensions:
a courtyard is a footprint in the XY plane, and ``layout.keepout``/
``layout.courtyard_overlap`` reject any intrusion in that plane regardless of
what either part actually looks like standing up. That gap produced, on this
project's own board: 1914 mm2 of carrier reserved for a module a low-profile
part could legitimately sit beneath; the false conclusion that a mezzanine
split made wirelength *worse* (both traced to the same footprint standing in
for a body it did not describe, since fixed); and no way at all to ask
whether a placement fits under an enclosure lid, or whether pick-and-place and
reflow have room to work.

KiCad's own footprint format carries no height field. Pad and courtyard
geometry come from the same ``.kicad_mod`` a fabricator will see
(:mod:`bdgen.layout.geometry`'s stated discipline); height is 3D information
the 2D footprint format was never built to hold, so it cannot be read the same
way -- it has to come from somewhere weaker, and that has to be visible.
Three sources, most to least trusted:

1. ``declared`` -- ``Instance.attributes["height_mm"]``, set by whoever knows
   the real part (a datasheet mechanical drawing, a real measurement).
2. ``table`` -- a package-family lookup below: standard envelope maxima for
   the family the footprint name identifies itself as (0402, SOT-23, QFN...).
   These are generic industry nominals, not a per-part datasheet figure --
   real for the *family*, approximate for any specific member of it.
3. ``unknown`` -- nothing matched. Height reads 0.0, and 0.0-with-unknown is
   not a fact about the part; it is a gap in the data. A rule must never treat
   it as "flush with the board".
"""
from __future__ import annotations

import re

#: (pattern, height_mm, note).  Matched against the footprint's ``Lib:Name``
#: with :func:`re.search`, case-insensitive, first match wins -- so put a
#: more specific pattern before the general one it would otherwise shadow.
#: Values are standard package-envelope maxima (JEDEC/IPC nominal, "how tall
#: this family is allowed to be"), not a measurement of any one part.
PACKAGE_HEIGHTS = (
    # passives
    (r"C_0201|R_0201", 0.35, "0201 chip max height"),
    (r"C_0402|R_0402", 0.50, "0402 chip max height"),
    (r"C_0603|R_0603", 0.55, "0603 chip max height"),
    (r"C_0805|R_0805", 0.70, "0805 chip max height"),
    (r"C_1206|R_1206", 0.70, "1206 chip max height"),
    (r"C_1210|R_1210", 0.70, "1210 chip max height"),
    (r"CP_Elec|CP_Alum|Aluminum.*Capacitor", 12.0,
     "generic radial electrolytic; wide real range, verify for tall cases"),
    (r"CP_Tant|Tantalum", 2.2, "SMD tantalum, generic nominal"),
    (r"Crystal_SMD_3225|_3225", 1.1, "3225 crystal/oscillator package"),
    (r"Crystal_SMD_5032|_5032|Oscillator_SMD_Abracon_ABLNO", 1.4,
     "5032 crystal/oscillator package (matches the ABLNO VCXO used here)"),
    (r"Crystal_SMD_2016|_2016", 0.7, "2016 crystal package"),
    (r"Inductor.*_2520|_2520Metric", 1.2, "2520 SMD inductor, generic nominal"),
    (r"Inductor.*_0603|L_0603", 0.95, "0603 chip inductor, generic nominal"),
    (r"Inductor.*_0805|L_0805", 1.10, "0805 chip inductor, generic nominal"),
    (r"Inductor.*_1210|L_1210", 1.40, "1210 chip inductor, generic nominal"),
    (r"Inductor.*_4x4|_4020|_5030", 3.0, "power inductor, generic nominal"),

    # small ICs
    (r"SOT-23-3|SOT-23_3|SOT-23(?!-)", 1.45, "SOT-23 max height (JEDEC TO-236)"),
    (r"SOT-23-5|SOT-23-6", 1.45, "SOT-23-5/6 max height"),
    (r"SOT-223", 1.80, "SOT-223 max height"),
    (r"SOT-353|SOT-363|SC-70|SC70", 1.10, "SC-70 family max height"),
    (r"SOIC-8|SOIC-14|SOIC-16|SO-8|SO-14|SO-16", 1.75, "SOIC max height"),
    (r"SSOP|TSSOP", 1.20, "SSOP/TSSOP max height"),
    (r"MSOP|VSSOP", 1.10, "MSOP/VSSOP max height"),
    (r"SON-|WSON", 0.80, "SON/WSON family, generic nominal"),
    (r"DFN|LFCSP.*ThermalVias|LFCSP", 0.90, "QFN/DFN family, generic nominal"),
    (r"WQFN|QFN", 1.00, "QFN family, generic nominal"),
    (r"uTFBGA|WLCSP|CSP(?!.*LFCSP)", 0.60, "ultra-thin BGA/wafer-level CSP, generic nominal"),
    (r"TO-220|TO-252|D2PAK|DPAK", 4.6, "power package, generic nominal"),
    (r"Package_BGA", 1.70,
     "generic BGA nominal -- no per-part datasheet mechanical drawing was "
     "consulted; verify for anything enclosure-critical, the FPGA especially"),

    # oscillators without a numeric size code in the footprint name
    (r"Oscillator_SMD_.*-4Pin_9\.1x7\.2", 2.7,
     "Fordahl DFAS3-class 4-pin oscillator, generic nominal"),
    (r"Oscillator_SMD", 2.0,
     "oscillator, generic nominal -- no size code matched, verify per part"),

    # connectors and mechanical -- coarse, real values vary a great deal by
    # part; a design that cares about one of these precisely should declare it
    (r"PinHeader|PinSocket", 8.5, "generic pin header/socket, verify per part"),
    (r"BarrelJack", 9.5, "generic barrel jack, verify per part"),
    (r"USB_A_", 11.0, "full-size USB-A receptacle, generic nominal"),
    (r"USB.*Micro|USB.*Mini", 3.0, "generic micro/mini USB connector"),
    (r"RJ45|Modular", 13.0, "generic RJ45/modular jack, often has a magnetics module"),
    (r"SMA", 5.0, "generic SMA edge/board connector"),
    (r"microSD|Connector_Card", 1.4, "generic empty card-socket housing"),
    (r"SW_Push|Switch.*SMD|Switch.*THT", 5.0, "generic pushbutton switch"),

    # this project's own generated footprints
    (r"bdgen_local:Card_Edge|bdgen_local:SODIMM_200_Fingers", 0.05,
     "flush gold-finger contact -- copper on the board's own edge, not a "
     "standing component"),
    (r"bdgen_local:SODIMM_200_.*Socket", 3.5,
     "generic SO-DIMM receiving socket, generic nominal"),
)

_COMPILED = tuple((re.compile(p, re.IGNORECASE), h, n)
                  for p, h, n in PACKAGE_HEIGHTS)


def table_height(footprint_name: str):
    """``(height_mm, note)`` from the package table, or ``(None, "")``."""
    for pat, h, note in _COMPILED:
        if pat.search(footprint_name):
            return h, note
    return None, ""


def height_of(inst, footprint_name: str) -> tuple:
    """``(height_mm, source)`` for one placed instance.

    Checks the instance's own declaration first -- the one source that can
    override the table with a real, specific number -- then falls back to the
    package-family table, then to "unknown".
    """
    declared = inst.attributes.get("height_mm") if inst is not None else None
    if declared is not None:
        return float(declared), "declared"
    h, _note = table_height(footprint_name or "")
    if h is not None:
        return h, "table"
    return 0.0, "unknown"
