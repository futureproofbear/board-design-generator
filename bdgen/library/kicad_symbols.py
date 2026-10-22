"""Import stock KiCad ``.kicad_sym`` libraries as bdgen Parts.

Using KiCad's own libraries means the common parts on a board carry real pin
numbers, real electrical types and a real default footprint, rather than pin
data invented by a language model.  Anything the framework emits for these parts
therefore round-trips back into KiCad cleanly.
"""
from __future__ import annotations

import functools
import os
import re

from bdgen import sexpr
from bdgen.model import Part, Pin, PinType


# KiCad electrical type -> our PinType
_ETYPE = {
    "input": PinType.INPUT,
    "output": PinType.OUTPUT,
    "bidirectional": PinType.BIDIR,
    "tri_state": PinType.TRISTATE,
    "passive": PinType.PASSIVE,
    "free": PinType.PASSIVE,
    "unspecified": PinType.UNSPECIFIED,
    "power_in": PinType.POWER_IN,
    "power_out": PinType.POWER_OUT,
    "open_collector": PinType.OPEN_COLLECTOR,
    "open_emitter": PinType.OPEN_COLLECTOR,
    "no_connect": PinType.NC,
}

_WIN_DEFAULT = r"C:\Users\%s\AppData\Local\Programs\KiCad" % os.environ.get(
    "USERNAME", "")

_SEARCH = [
    os.environ.get("KICAD_SYMBOL_DIR", ""),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad"),
    r"C:\Program Files\KiCad",
    "/usr/share/kicad",
    "/usr/local/share/kicad",
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport",
]


@functools.lru_cache(maxsize=1)
def find_symbol_dir() -> str:
    """Locate the stock symbol directory of the installed KiCad."""
    direct = os.environ.get("KICAD_SYMBOL_DIR")
    if direct and os.path.isdir(direct):
        return direct
    for root in _SEARCH:
        if not root or not os.path.isdir(root):
            continue
        cand = os.path.join(root, "share", "kicad", "symbols")
        if os.path.isdir(cand):
            return cand
        if os.path.isdir(os.path.join(root, "symbols")):
            return os.path.join(root, "symbols")
        # versioned installs: <root>/10.0/share/kicad/symbols
        try:
            subs = sorted(os.listdir(root), reverse=True)
        except OSError:
            continue
        for sub in subs:
            cand = os.path.join(root, sub, "share", "kicad", "symbols")
            if os.path.isdir(cand):
                return cand
    raise FileNotFoundError(
        "KiCad symbol libraries not found; set KICAD_SYMBOL_DIR")


@functools.lru_cache(maxsize=64)
def _load_lib(path: str):
    with open(path, encoding="utf-8") as fh:
        return sexpr.parse_one(fh.read())


def _properties(node) -> dict:
    out = {}
    for p in sexpr.children(node, "property"):
        if len(p) >= 3:
            out[str(p[1])] = str(p[2])
    return out


def _collect_pins(symbol_node) -> list:
    """Gather pins from a symbol and all of its sub-units."""
    pins = []
    seen = set()
    for node in sexpr.walk(symbol_node):
        if sexpr.head(node) != "pin":
            continue
        etype = str(node[1]) if len(node) > 1 else "unspecified"
        name = sexpr.value(node, "name", 1, "")
        number = sexpr.value(node, "number", 1, "")
        if not number or number in seen:
            continue
        seen.add(number)
        pins.append(Pin(
            number=str(number),
            name=str(name) or str(number),
            type=_ETYPE.get(etype, PinType.UNSPECIFIED),
        ))
    return pins


def load_symbol(lib_name: str, symbol_name: str, key: str = "",
                symbol_dir: str = "") -> Part:
    """Load one symbol, e.g. ``load_symbol("Memory_RAM", "MT40A512M16JY")``."""
    sdir = symbol_dir or find_symbol_dir()
    path = os.path.join(sdir, lib_name + ".kicad_sym")
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    root = _load_lib(path)

    by_name = {str(s[1]): s for s in sexpr.children(root, "symbol")
               if len(s) > 1}
    target = by_name.get(symbol_name)
    if target is None:
        raise KeyError("symbol %r not in %s" % (symbol_name, lib_name))

    # Derived symbols carry only overridden properties and defer their pins to
    # a base symbol via (extends "Base").  Follow the chain.
    props = _properties(target)
    pins = _collect_pins(target)
    base = target
    guard = 0
    while not pins and guard < 8:
        parent = sexpr.value(base, "extends", 1)
        if parent is None:
            break
        base = by_name.get(str(parent))
        if base is None:
            break
        pins = _collect_pins(base)
        for k, v in _properties(base).items():
            props.setdefault(k, v)
        guard += 1

    if not pins:
        raise ValueError("symbol %r has no pins" % symbol_name)

    return Part(
        key=key or _slug(symbol_name),
        mpn=props.get("Value", symbol_name),
        manufacturer=props.get("Manufacturer", ""),
        description=props.get("Description", ""),
        footprint=props.get("Footprint", ""),
        datasheet=props.get("Datasheet", ""),
        pins=pins,
        attributes={
            "source": "kicad:%s/%s" % (lib_name, symbol_name),
            "kicad_lib": lib_name,
            "kicad_symbol": symbol_name,
            "keywords": props.get("ki_keywords", ""),
            "provisional_pins": False,
        },
    )


def list_symbols(lib_name: str, pattern: str = "",
                 symbol_dir: str = "") -> list:
    """Names of symbols in a stock library, optionally regex-filtered."""
    sdir = symbol_dir or find_symbol_dir()
    path = os.path.join(sdir, lib_name + ".kicad_sym")
    root = _load_lib(path)
    names = [str(s[1]) for s in sexpr.children(root, "symbol")
             if len(s) > 1 and "_0_" not in str(s[1])
             and not re.search(r"_\d+_\d+$", str(s[1]))]
    if pattern:
        rx = re.compile(pattern, re.I)
        names = [n for n in names if rx.search(n)]
    return sorted(names)


def available_libs(symbol_dir: str = "") -> list:
    sdir = symbol_dir or find_symbol_dir()
    return sorted(f[:-len(".kicad_sym")] for f in os.listdir(sdir)
                  if f.endswith(".kicad_sym"))


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
