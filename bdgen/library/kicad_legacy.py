"""Reader for KiCad's legacy ``.lib`` symbol format.

Needed because the only machine-readable transcription of the PolarFire SoC
Packaging Pin Assignment Tables sits in a KiCad symbol pull request that has
not been merged, and predates the s-expression format.  See ``vendor/README.md``
for provenance and the caveat that goes with it.

Format of a pin line::

    X <name> <number> <x> <y> <len> <dir> <snum> <snom> <unit> <conv> <etype>
"""
from __future__ import annotations

import os
import re

from bdgen.model import PinType

#: legacy electrical-type letter -> our PinType
ETYPE = {
    "I": PinType.INPUT,
    "O": PinType.OUTPUT,
    "B": PinType.BIDIR,
    "T": PinType.TRISTATE,
    "P": PinType.PASSIVE,
    "W": PinType.POWER_IN,
    "w": PinType.POWER_OUT,
    "C": PinType.OPEN_COLLECTOR,
    "E": PinType.OPEN_COLLECTOR,
    "N": PinType.NC,
    "U": PinType.UNSPECIFIED,
}

VENDOR_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "vendor")


def parse(path: str) -> dict:
    """``{symbol name: [(pin name, ball, PinType), ...]}``."""
    out: dict = {}
    cur = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("DEF "):
                cur = line.split()[1]
                out[cur] = []
            elif line.startswith("ENDDEF"):
                cur = None
            elif cur and line.startswith("X "):
                f = line.split()
                if len(f) < 12:
                    continue
                out[cur].append((f[1], f[2], ETYPE.get(f[-1],
                                                       PinType.UNSPECIFIED)))
    return out


def vendored(filename: str = "SoC_PolarFire.lib") -> dict:
    """Parse a library bundled under ``vendor/``.  Empty dict if absent."""
    path = os.path.join(VENDOR_DIR, filename)
    if not os.path.isfile(path):
        return {}
    return parse(path)


# --------------------------------------------------------------------------
# PolarFire SoC specifics
# --------------------------------------------------------------------------

_FABRIC = re.compile(r"^(HSIO|GPIO)(\d+)([PN])B(\d+)")
_MSSIO = re.compile(r"^MSSIO(\d+)B(\d+)")

#: dedicated pins that live in the JTAG / fixed-I/O bank
_BANK3 = {"TCK", "TMS", "TDI", "TDO", "TRSTB", "DEVRST_N", "SPI_EN",
          "SDI", "SDO", "SCK", "SS", "FF_EXIT_N", "IO_CFG_INTF",
          "JTAGSEL"}


def classify(name: str) -> tuple:
    """``(bank, pair, polarity)`` inferred from a PolarFire SoC pin name."""
    base = name.split("/")[0]

    m = _FABRIC.match(base)
    if m:
        kind, idx, pol, bank = m.groups()
        return bank, "%s%sB%s" % (kind, idx, bank), pol

    m = _MSSIO.match(base)
    if m:
        return m.group(2), "", ""

    if base.startswith("MSS_DDR"):
        # MSS_DDR_DQS_P2 / MSS_DDR_DQS_N2  -> pair MSS_DDR_DQS2
        m2 = re.match(r"^(MSS_DDR_DQS)_([PN])(\d+)$", base)
        if m2:
            return "6", m2.group(1) + m2.group(3), m2.group(2)
        # MSS_DDR_CK1 / MSS_DDR_CK_N1      -> pair MSS_DDR_CK1
        m2 = re.match(r"^(MSS_DDR_CK)_N(\d+)$", base)
        if m2:
            return "6", m2.group(1) + m2.group(2), "N"
        m2 = re.match(r"^(MSS_DDR_CK)(\d+)$", base)
        if m2:
            return "6", m2.group(1) + m2.group(2), "P"
        return "6", "", ""

    if base.startswith("MSS_SGMII") or base.startswith("MSS_REFCLK"):
        # MSS_SGMII_TXP0 / MSS_SGMII_TXN0  -> pair MSS_SGMII_TX0
        m2 = re.match(r"^(MSS_SGMII_(?:RX|TX))([PN])(\d*)$", base)
        if m2:
            return "5", m2.group(1) + m2.group(3), m2.group(2)
        # MSS_REFCLK_IN_P / MSS_REFCLK_IN_N
        m2 = re.match(r"^(MSS_REFCLK_IN)_([PN])$", base)
        if m2:
            return "5", m2.group(1), m2.group(2)
        return "5", "", ""

    if base.startswith("XCVR_"):
        # XCVR_0_TX0_P / XCVR_0A_REFCLK_N
        m2 = re.match(r"^(XCVR_\w+?)_([PN])$", base)
        if m2:
            return "XCVR0", m2.group(1), m2.group(2)
        return "XCVR0", "", ""

    if base in _BANK3:
        return "3", "", ""

    return "", "", ""


def supply_of(name: str) -> str:
    """Supply group for a power/ground ball, or "" if it is not one."""
    base = name.split("/")[0]
    if re.fullmatch(r"VSS|VSSA|GND", base):
        return "VSS"
    if re.fullmatch(r"VDD|VDD18|VDD25|VDDA|VDDA25|VDD_XCVR_CLK|XCVR_VREF"
                    r"|VDDI\d+|VDDAUX\d+", base):
        return base
    return ""
