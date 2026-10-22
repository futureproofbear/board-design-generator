"""Board features that are copper and mask rather than components.

A fiducial and a test point are not devices -- nobody solders anything to
them -- but they are real artwork the fabricator and the assembler both need,
and the only way this framework can express "there is copper here" is as a
placed part with a footprint.

They are kept out of ``discretes`` deliberately. A discrete is something you
buy; these have no supplier, no ordering code and no reel, so a BOM rule
should be able to tell the difference rather than reporting a fiducial as an
unorderable line item.

Footprint pad names were read off the installed footprints rather than
assumed, because pad-to-pin binding here is a direct lookup by name and a
mismatch leaves the pad silently unbound:

===========================================  ==========  ==========
footprint                                    pad name    type
===========================================  ==========  ==========
``Fiducial:Fiducial_1mm_Mask2mm``            *(empty)*   smd
``TestPoint:TestPoint_Pad_1.0x1.0mm``        ``1``       smd
===========================================  ==========  ==========
"""
from __future__ import annotations

from bdgen.model import Part, Pin, PinType

P = PinType

#: Marks a part as artwork rather than a purchasable component. An assembler
#: cannot place a fiducial and quoting one as a BOM line is a question they
#: have to ask back, so both outputs need to be able to skip these.
ARTWORK = {"board_feature": True, "provisional_pins": False,
           "no_bom": True, "no_place": True}


def fiducial() -> Part:
    """A global fiducial: bare copper dot inside a larger mask opening.

    **No pins, deliberately.** The footprint's single pad is unnamed, so there
    is nothing for pad binding to match, and that is correct: a fiducial must
    stay unconnected. Tying it to ground would let a plane pour reach it and
    destroy the optical contrast the placement camera is looking for.

    Three non-collinear fiducials let a pick-and-place solve for board rotation
    as well as offset; two only fix translation, which is why
    ``layout.fiducial_coverage`` asks for three.
    """
    return Part(
        key="fiducial_1mm",
        mpn="",
        manufacturer="",
        description="global fiducial, 1 mm copper dot, 2 mm mask opening",
        footprint="Fiducial:Fiducial_1mm_Mask2mm",
        pins=[],
        attributes=dict(ARTWORK, fiducial=True,
                        pin_source="footprint pad set, 1 unnamed pad"),
    )


def test_point() -> Part:
    """A 1 x 1 mm probe pad on a rail.

    An SMD pad rather than a through-hole loop. A loop is easier to hook a
    scope probe to and would be the better bench part, but it is through-hole,
    and this router blocks every layer under a through-hole courtyard and
    carves a one-cell fanout corridor out to it. Spending that on a rail that
    gets measured with a DMM occasionally is the wrong trade on a board already
    at 58% courtyard utilisation.
    """
    return Part(
        key="test_point_pad",
        mpn="",
        manufacturer="",
        description="test point, 1.0 x 1.0 mm SMD probe pad",
        footprint="TestPoint:TestPoint_Pad_1.0x1.0mm",
        pins=[Pin("1", "TP", P.PASSIVE)],
        attributes=dict(ARTWORK, test_point=True,
                        pin_source="footprint pad set, 1 pad"),
    )


def register(lib) -> None:
    lib.add(fiducial())
    lib.add(test_point())
