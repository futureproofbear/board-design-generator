"""Resolve footprint names against the installed KiCad footprint libraries.

A part definition can name a footprint that does not exist -- package naming
drifts between KiCad releases, and a hand-written part is a guess until it is
checked.  Rather than let that surface at layout time, every footprint is
looked up here; misses are resolved to the nearest real package with the same
pin count and body size, and the substitution is reported.
"""
from __future__ import annotations

import functools
import os
import re

from bdgen.library import kicad_symbols as ks


@functools.lru_cache(maxsize=1)
def footprint_dir() -> str:
    sdir = ks.find_symbol_dir()
    cand = os.path.join(os.path.dirname(sdir), "footprints")
    if os.path.isdir(cand):
        return cand
    raise FileNotFoundError("KiCad footprint libraries not found")


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))


def _extra_footprint_dirs() -> list:
    """Any *.pretty supplied under references/, alongside vendor symbols, and
    the design's own: BDGEN_FOOTPRINT_DIRS (os.pathsep-separated), each a
    .pretty folder or a folder searched for them."""
    out = []
    roots = [os.path.join(_project_root(), "references")]
    for d in os.environ.get("BDGEN_FOOTPRINT_DIRS", "").split(os.pathsep):
        if not d:
            continue
        if d.rstrip("/\\").endswith(".pretty") and os.path.isdir(d):
            out.append(d)
        else:
            roots.append(d)
    for refs in roots:
        for dirpath, dirnames, _files in os.walk(refs):
            for d in dirnames:
                if d.endswith(".pretty"):
                    out.append(os.path.join(dirpath, d))
    return out


@functools.lru_cache(maxsize=1)
def index() -> dict:
    """``{"Lib:Name": path}`` over every footprint we can see."""
    out = {}
    # supplied libraries first, so a vendor footprint wins over a stock one
    for d in _extra_footprint_dirs():
        for f in os.listdir(d):
            if not f.endswith(".kicad_mod"):
                continue
            name = f[: -len(".kicad_mod")].replace("&slash_", "/")
            out[name] = os.path.join(d, f)
            out["%s:%s" % (os.path.basename(d)[: -len(".pretty")], name)] =                 os.path.join(d, f)
    try:
        root = footprint_dir()
    except FileNotFoundError:
        return out
    for lib in os.listdir(root):
        if not lib.endswith(".pretty"):
            continue
        libname = lib[: -len(".pretty")]
        d = os.path.join(root, lib)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for f in names:
            if f.endswith(".kicad_mod"):
                out["%s:%s" % (libname, f[: -len(".kicad_mod")])] = \
                    os.path.join(d, f)
    return out


def exists(footprint: str) -> bool:
    return footprint in index()


_PINS = re.compile(r"-(\d+)[-_]")
_SIZE = re.compile(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm")
_PITCH = re.compile(r"P(\d+(?:\.\d+)?)mm")


#: Leading tokens that name a *vendor*, not a package family. KiCad prefixes
#: vendor-specific footprints this way -- `Texas_DSG0008A_WSON-8-1EP...`,
#: `NXP_LQFN-48-1EP...`, `Maxim_WSON-8-1EP...`.
#:
#: Without this the family of that first name is "TEXAS", which matches every
#: other TI footprint in the library. Measured: a request for
#: `Texas_DSG0008A_WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm` -- with the wrong
#: library prefix, so not an exact hit -- was silently answered with
#: `Texas_UQFN-8_1.5x1.5mm_P0.5mm`: a different package, 1.5 mm square instead
#: of 2 mm, and **no thermal pad at all**, on an eFuse whose datasheet says
#: "the exposed pad ... must be connected to GND". Pin count matched (8 vs 8,
#: because the exposed pad is not in the name) and the size test passed
#: because it allows 4 mm of slack. Nothing reported it; the missing pad
#: surfaced two stages later as an unbindable pin.
_VENDOR_PREFIXES = frozenset({
    "TEXAS", "NXP", "MAXIM", "ANALOG", "ST", "STM", "MICROCHIP", "ATMEL",
    "INFINEON", "ONSEMI", "DIODES", "VISHAY", "BOSCH", "LINEAR", "RENESAS",
    "TI", "AMS", "MURATA", "SAMSUNG", "PANASONIC",
})


def _family(base: str) -> str:
    """Package family, skipping a leading vendor token."""
    parts = [t for t in re.split(r"[-_]", base) if t]
    for tok in parts:
        up = tok.upper()
        if up not in _VENDOR_PREFIXES:
            return up
    return parts[0].upper() if parts else ""


def _features(name: str) -> tuple:
    base = name.split(":")[-1]
    pins = _PINS.search(base)
    size = _SIZE.search(base)
    pitch = _PITCH.search(base)
    family = _family(base)
    return (
        family,
        int(pins.group(1)) if pins else 0,
        (float(size.group(1)), float(size.group(2))) if size else (0.0, 0.0),
        float(pitch.group(1)) if pitch else 0.0,
    )


def resolve(footprint: str, pin_count: int = 0) -> tuple:
    """Return ``(resolved_name, exact, note)``.

    An exact hit comes back unchanged.  Otherwise the closest installed
    footprint with a matching family, pin count, pitch and body size wins; if
    nothing is close enough the original is returned with ``exact=False`` so
    the caller can report it rather than pretend.
    """
    if not footprint:
        return "", False, "no footprint assigned"
    idx = index()
    if not idx:
        return footprint, False, "KiCad footprint libraries not available"
    if footprint in idx:
        return footprint, True, ""

    want_lib = footprint.split(":")[0] if ":" in footprint else ""
    wf, wpins, wsize, wpitch = _features(footprint)
    if pin_count and not wpins:
        wpins = pin_count

    best, best_score = None, -1.0
    for cand in idx:
        cf, cpins, csize, cpitch = _features(cand)
        if cf != wf:
            continue
        score = 1.0
        if wpins and cpins:
            if cpins != wpins:
                continue
            score += 2.0
        if wpitch and cpitch:
            if abs(cpitch - wpitch) > 0.001:
                continue
            score += 1.0
        if wsize != (0.0, 0.0) and csize != (0.0, 0.0):
            d = abs(csize[0] - wsize[0]) + abs(csize[1] - wsize[1])
            if d > 4.0:
                continue
            score += 2.0 - d / 2.0
        if want_lib and cand.startswith(want_lib + ":"):
            score += 0.5
        if score > best_score:
            best, best_score = cand, score

    if best:
        return best, False, "substituted for %s" % footprint
    return footprint, False, "no installed footprint matches %s" % footprint


def apply_to_design(design, report: bool = True) -> list:
    """Resolve every instance's footprint in place.  Returns the changes."""
    changes = []
    for ref, inst in sorted(design.instances.items()):
        current = inst.footprint or inst.part.footprint
        resolved, exact, note = resolve(current, len(inst.part.pins))
        if exact:
            inst.footprint = resolved
            continue
        if resolved != current:
            inst.footprint = resolved
            changes.append({"ref": ref, "from": current, "to": resolved,
                            "note": note, "resolved": True})
        else:
            changes.append({"ref": ref, "from": current, "to": None,
                            "note": note, "resolved": False})
    return changes
