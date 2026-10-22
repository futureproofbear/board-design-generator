"""Vendor pin tables, transcribed from datasheets.

A part built from one of these carries real pin numbers, so the netlist maps
onto the physical package.  Anything without a table here stays tagged
provisional, because a plausible-looking pinout that is wrong is worse than one
that announces itself.

Each CSV is ``pin,name,type,supply`` with the legacy KiCad electrical-type
letters (see ``kicad_legacy.ETYPE``).  The header comment in
``vendor/pinouts/README.md`` records which document each came from.
"""
from __future__ import annotations

import csv
import functools
import os

from bdgen.library.kicad_legacy import ETYPE
from bdgen.model import Part, Pin, PinType

PINOUT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "vendor", "pinouts")


@functools.lru_cache(maxsize=1)
def available() -> tuple:
    if not os.path.isdir(PINOUT_DIR):
        return ()
    return tuple(sorted(f[:-4] for f in os.listdir(PINOUT_DIR)
                        if f.endswith(".csv")))


@functools.lru_cache(maxsize=64)
def load(key: str) -> tuple:
    """``((pin, name, PinType, supply), ...)`` for a part key, or ()."""
    path = os.path.join(PINOUT_DIR, key + ".csv")
    if not os.path.isfile(path):
        return ()
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            num = (r.get("pin") or "").strip()
            if not num:
                continue
            rows.append((num, (r.get("name") or "").strip(),
                         ETYPE.get((r.get("type") or "").strip(),
                                   PinType.UNSPECIFIED),
                         (r.get("supply") or "").strip()))
    return tuple(rows)


def _pair_of(name: str) -> tuple:
    """(pair, polarity) for a differential pin name, from its suffix."""
    for suffix, pol in (("+", "P"), ("-", "N"), ("_P", "P"), ("_N", "N"),
                        ("P", "P"), ("N", "N")):
        if name.endswith(suffix) and len(name) > len(suffix):
            base = name[: -len(suffix)]
            # only treat it as a pair when the base looks like a signal root
            if base and not base.endswith(("_", "V", "D")):
                return base, pol
    if name.endswith("*"):                    # TI convention: CLKout0*
        return name[:-1], "N"
    return "", ""


def apply(part: Part, key: str = "") -> bool:
    """Rebuild a part's pins from its vendor table.  True if one was found."""
    rows = load(key or part.key)
    if not rows:
        return False

    pins = []
    for num, name, ptype, supply in rows:
        pair, pol = _pair_of(name)
        # a TI-style X / X* pair: the plain name is the positive half
        if not pair and any(r[1] == name + "*" for r in rows):
            pair, pol = name, "P"
        pins.append(Pin(num, name, ptype, pair=pair, polarity=pol,
                        supply=supply, functions=(name,)))

    part.pins = pins
    part.reindex()
    part.attributes["provisional_pins"] = False
    part.attributes["pin_source"] = "datasheet:vendor/pinouts/%s.csv" % (
        key or part.key)
    return True
