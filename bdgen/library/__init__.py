"""Part library: a registry plus loaders.

Two sources of pin data:

*   ``kicad_symbols`` -- imports stock KiCad ``.kicad_sym`` libraries, so common
    parts carry real, footprint-correct pin numbers rather than invented ones.
*   ``devices`` -- hand-written structural models for the large programmable
    devices, where the bank/rail topology matters far more than the ball map.

Provisional pin data is always tagged (``part.attributes["provisional_pins"]``)
so the rule engine can refuse to sign a design off on invented ball numbers.
"""
from __future__ import annotations

from bdgen.model import Part


class Library:
    """A flat namespace of parts keyed by library key."""

    def __init__(self) -> None:
        self._parts: dict = {}

    def add(self, part: Part) -> Part:
        self._parts[part.key] = part
        return part

    def get(self, key: str) -> Part:
        try:
            return self._parts[key]
        except KeyError:
            raise KeyError("no part %r in library (have %d)"
                           % (key, len(self._parts))) from None

    def has(self, key: str) -> bool:
        return key in self._parts

    def keys(self) -> list:
        return sorted(self._parts)

    def search(self, term: str) -> list:
        t = term.lower()
        return [p for p in self._parts.values()
                if t in p.key.lower() or t in p.mpn.lower()
                or t in p.description.lower()]

    def __len__(self) -> int:
        return len(self._parts)

    def __iter__(self):
        return iter(self._parts.values())


def standard_library() -> Library:
    """Build the library used by the bundled designs."""
    from bdgen.library import board_features, devices, discretes

    lib = Library()
    devices.register(lib)
    discretes.register(lib)
    board_features.register(lib)
    return lib
