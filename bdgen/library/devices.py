"""Structural models of the two programmable devices.

For a big BGA the thing a board generator actually has to reason about is the
bank topology: which bank a signal can live in, what that bank's supply may be,
which pins are hard-wired to a peripheral, and what the device's own power rails
are.  That is modelled exactly, from the vendor documentation.

Ball numbers for the fabric I/O are *generated*, not transcribed -- the real
assignment lives in Microchip's Packaging Pin Assignment Table (PPAT) and
Xilinx's package file, neither of which is machine-readable from the datasheet
PDFs.  Every such pin is tagged provisional and
``rules.fpga_io.ProvisionalPinData`` reports it, so a design can never be
declared release-ready on invented balls.  ``import_ppat()`` swaps in the real
map when the CSV is supplied.
"""
from __future__ import annotations

import csv

from bdgen.model import Bank, BankKind, IOStandard, Part, Pin, PinType
from bdgen.library import kicad_legacy


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

_ROWS = [c for c in "ABCDEFGHJKLMNPRTUVWY"] + \
        ["A" + c for c in "ABCDEFGHJKLMNPRTUVWY"]


def _ball(index: int, cols: int = 22) -> str:
    """Deterministic provisional ball id, row-major over a cols x n grid."""
    return "%s%d" % (_ROWS[index // cols], (index % cols) + 1)


class _BallAllocator:
    def __init__(self, start: int = 0, cols: int = 22):
        self.i = start
        self.cols = cols

    def next(self) -> str:
        b = _ball(self.i, self.cols)
        self.i += 1
        return b


def _diff_pair_pins(alloc, bank_id, prefix, pair_index, kind="GPIO",
                    functions=()):
    """Emit the P and N pin of one differential-capable I/O pair."""
    pair = "%s%dB%s" % (prefix, pair_index, bank_id)
    return [
        Pin(alloc.next(), "%s%dPB%s" % (prefix, pair_index, bank_id),
            PinType.BIDIR, bank=bank_id, pair=pair, polarity="P",
            functions=tuple(functions)),
        Pin(alloc.next(), "%s%dNB%s" % (prefix, pair_index, bank_id),
            PinType.BIDIR, bank=bank_id, pair=pair, polarity="N",
            functions=tuple(functions)),
    ]


def _power(alloc, name, count, ptype=PinType.POWER_IN):
    return [Pin(alloc.next(), name, ptype, supply=name) for _ in range(count)]


# --------------------------------------------------------------------------
# Microchip PolarFire SoC MPFS095T-FCVG484
# --------------------------------------------------------------------------

# Table 1-1, "PolarFire SoC FPGA Packaging and Pin Descriptions" (DS60001692E).
# FCVG484 populates banks 0-6 only; banks 7/8/9 and XCVR1-3 are not bonded out.
MPFS095T_BANKS = {
    "0": Bank("0", BankKind.HSIO, (1.2, 1.5, 1.8), "VDDI0",
              "HSIO, optimised for 1.2 Gbps DDR4-class signalling"),
    "1": Bank("1", BankKind.GPIO, (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI1",
              "GPIO, true differential output driver, on-die 100R term"),
    "2": Bank("2", BankKind.MSSIO, (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI2",
              "MSS I/O bank 2"),
    "3": Bank("3", BankKind.JTAG, (1.8, 2.5, 3.3), "VDDI3",
              "JTAG and dedicated I/O"),
    "4": Bank("4", BankKind.MSSIO, (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI4",
              "MSS I/O bank 4; SD/SDIO and eMMC share these pins"),
    "5": Bank("5", BankKind.MSS_SGMII, (2.5, 3.3), "VDDI5",
              "MSS SGMII / GEM serdes"),
    "6": Bank("6", BankKind.MSS_DDR, (1.1, 1.2, 1.5, 1.8), "VDDI6",
              "MSS DDR controller; 1.1 V is LPDDR4 only"),
    "XCVR0": Bank("XCVR0", BankKind.XCVR, (), "VDDA",
                  "4 lanes, up to 12.7 Gbps"),
}

# Device core / analogue supplies, from Table 1-3 (supply pins) and the
# recommended operating conditions in the PolarFire SoC datasheet DS00004248.
MPFS095T_RAILS = {
    "VDD":           dict(nominal=1.05, min=1.02, max=1.08, pins=44,
                          description="Device core digital supply",
                          sequence_group=0),
    "VDD18":         dict(nominal=1.80, min=1.71, max=1.89, pins=8,
                          description="Programming and HSIO receiver supply",
                          sequence_group=1),
    "VDD25":         dict(nominal=2.50, min=2.425, max=2.575, pins=6,
                          description="FPGA core and FPGA PLL high-voltage supply",
                          sequence_group=2),
    # "There is no required sequence for powering up or down VDDA and
    # XCVR_VREF"; sequence_group None means unordered.
    "VDDA":          dict(nominal=1.05, min=1.02, max=1.08, pins=6,
                          description="Transceiver Tx/Rx lane supply",
                          sequence_group=None, optional_if="no_xcvr"),
    "VDDA25":        dict(nominal=2.50, min=2.425, max=2.575, pins=4,
                          description="Transceiver PLL high-voltage supply",
                          sequence_group=None, optional_if="no_xcvr"),
    "VDD_XCVR_CLK":  dict(nominal=2.50, min=2.375, max=2.625, pins=2,
                          description="Transceiver reference clock input buffers",
                          sequence_group=None, optional_if="no_xcvr"),
    "XCVR_VREF":     dict(nominal=0.90, min=0.855, max=0.945, pins=2,
                          description="Transceiver voltage reference",
                          sequence_group=None, optional_if="no_xcvr"),
}

# The 38 MSS I/O are muxed.  This is the peripheral -> signal map the MSS
# Configurator exposes; the checker uses it to reject impossible pin requests
# and to detect two peripherals contending for the same bank pins.
MSS_PERIPHERALS = {
    "GEM0":  dict(bank="2", signals=["GEM0_MDC", "GEM0_MDIO"], serdes="5"),
    "GEM1":  dict(bank="2", signals=["GEM1_MDC", "GEM1_MDIO"], serdes="5"),
    "USB":   dict(bank="2", signals=[
        "USB_CLK", "USB_DIR", "USB_NXT", "USB_STP",
        "USB_DATA0", "USB_DATA1", "USB_DATA2", "USB_DATA3",
        "USB_DATA4", "USB_DATA5", "USB_DATA6", "USB_DATA7"]),
    # Required signals are what the interface cannot run without; the
    # optional ones (card detect, write protect, power and voltage control)
    # are commonly left off or handled in fabric, and counting them as
    # mandatory over-states the bank budget.
    "SDIO":  dict(bank="4", signals=[
        "SDIO_CLK", "SDIO_CMD", "SDIO_DATA0", "SDIO_DATA1", "SDIO_DATA2",
        "SDIO_DATA3"],
        optional=["SDIO_CD", "SDIO_WP", "SDIO_POW_EN", "SDIO_VOLT_SEL"],
        conflicts=["EMMC"]),
    "EMMC":  dict(bank="4", signals=[
        "EMMC_CLK", "EMMC_CMD", "EMMC_DATA0", "EMMC_DATA1", "EMMC_DATA2",
        "EMMC_DATA3", "EMMC_DATA4", "EMMC_DATA5", "EMMC_DATA6", "EMMC_DATA7",
        "EMMC_STRB", "EMMC_RSTN"], conflicts=["SDIO"]),
    "MMUART0": dict(bank="2", signals=["MMUART0_TXD", "MMUART0_RXD"]),
    "MMUART1": dict(bank="2", signals=["MMUART1_TXD", "MMUART1_RXD"]),
    "MMUART2": dict(bank="4", signals=["MMUART2_TXD", "MMUART2_RXD"]),
    "SPI0":  dict(bank="4", signals=["SPI0_CLK", "SPI0_DO", "SPI0_DI",
                                     "SPI0_SS0"]),
    "SPI1":  dict(bank="4", signals=["SPI1_CLK", "SPI1_DO", "SPI1_DI",
                                     "SPI1_SS0"]),
    "I2C0":  dict(bank="2", signals=["I2C0_SCL", "I2C0_SDA"]),
    "I2C1":  dict(bank="4", signals=["I2C1_SCL", "I2C1_SDA"]),
    "QSPI":  dict(bank="4", signals=["QSPI_CLK", "QSPI_SS", "QSPI_DATA0",
                                     "QSPI_DATA1", "QSPI_DATA2", "QSPI_DATA3"]),
    "CAN0":  dict(bank="2", signals=["CAN0_TX", "CAN0_RX"]),
    "CAN1":  dict(bank="4", signals=["CAN1_TX", "CAN1_RX"]),
}

# Fabric I/O provision per package.  Vendor distributor data lists 276 FPGA
# user I/O for MPFS095T-1FCVG484I; the split across banks is provisional.
# Which banks exist in which package is *not* provisional -- it is Table 1-1.
MPFS095T_FABRIC_IO = {"0": 96, "1": 180}

#: Per-die fabric resources, from the PolarFire SoC Product Overview
#: (DS60001656).  The MSS is identical across the family; only the fabric,
#: the transceiver count and the DDR data-bus width scale.
MPFS_DICE = {
    "MPFS095T": dict(logic_elements=93000, math_blocks=292,
                     lsram_blocks=308, usram_blocks=876, ram_mbit=6.7,
                     xcvr_lanes_die=4, ddr_widths=(16, 32),
                     die_user_io=276),
    "MPFS160T": dict(logic_elements=161000, math_blocks=498,
                     lsram_blocks=520, usram_blocks=1494, ram_mbit=11.3,
                     xcvr_lanes_die=8, ddr_widths=(32,),
                     die_user_io=312),
    "MPFS250T": dict(logic_elements=254000, math_blocks=784,
                     lsram_blocks=812, usram_blocks=2352, ram_mbit=17.6,
                     xcvr_lanes_die=16, ddr_widths=(32,),
                     die_user_io=372),
}

#: Transceiver lanes actually bonded out, per (die, package).  Table 1-1 shows
#: FCVG784 bringing out XCVR0 and XCVR1 for the 250T/160T but XCVR0 only for
#: the 095T; FCVG484 is XCVR0 only throughout.  Four lanes per XCVR block.
MPFS_XCVR_BONDED = {
    ("MPFS095T", "FCVG484"): 4,
    ("MPFS095T", "FCVG784"): 4,
    ("MPFS160T", "FCVG784"): 8,
    ("MPFS250T", "FCVG784"): 8,
    ("MPFS250T", "FCVG484"): 4,
}

MPFS095T_PACKAGES = {
    # package: (bonded fabric banks, per-bank I/O, ball grid columns, balls)
    "FCVG484": dict(
        fabric={"0": 96, "1": 180},
        banks=["0", "1", "2", "3", "4", "5", "6", "XCVR0"],
        cols=22, balls=484, body_mm=19.0,
        ordering="MPFS095T-1FCVG484I"),
    "FCVG784": dict(
        # Counted from the real MPFS250T-FCVG784 ball map in the vendored
        # transcription, less bank 7 which Table 1-1 says the MPFS095T does
        # not bond out in this package.  A proxy, not the MPFS095T's own PPAT.
        fabric={"0": 84, "1": 72, "8": 60, "9": 84},
        banks=["0", "1", "2", "3", "4", "5", "6", "8", "9", "XCVR0"],
        cols=28, balls=784, body_mm=23.0,
        ordering="MPFS095T-1FCVG784I"),
}

# Banks 8 and 9 exist only on the larger packages (Table 1-1).
_EXTRA_BANKS = {
    "8": Bank("8", BankKind.HSIO, (1.2, 1.5, 1.8), "VDDI8",
              notes="HSIO, bonded out on FCVG784 and larger"),
    "9": Bank("9", BankKind.GPIO, (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI9",
              notes="Second GPIO bank, bonded out on FCVG784 and larger"),
}

#: On FCVG484 there is no independent bank 9 supply: twelve bank-9 I/O are
#: connected to bank-1 power in the package substrate "to maintain pin
#: migration among devices and to maximize pin count in this package"
#: (DS60001692E, Table 1-1 note).  They extend bank 1 rather than forming a
#: bank that can hold its own voltage.
_FCVG484_BANK9 = Bank("9", BankKind.GPIO, (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI1",
                      ties_to="1",
                      notes="12 I/O bonded to bank 1 power in the substrate")


def _vendored_symbol(die: str, package: str) -> str:
    return "%s-%s" % (die, package)


#: Authoritative vendor symbols supplied under references/, preferred over
#: everything else.  Microchip's own symbol generator emits these per ordering
#: part number, so they are the ball map, not a transcription of it.
_SUPPLIED_SYMBOL = {
    ("MPFS095T", "FCVG784"): (
        "references/MPFS095T_FCVG784I", "2026-08-29_22-43-46",
        "MPFS095T-FCVG784I"),
}


#: The vendor symbol generator marks the DDR address and command pins
#: "unspecified", which makes ERC treat the memory's inputs as undriven.  Their
#: direction is not ambiguous -- the controller drives them -- so they are
#: corrected here rather than left to produce noise on every DDR net.
_DDR_CONTROLLER_OUTPUTS = ("MSS_DDR_A", "MSS_DDR_BA", "MSS_DDR_BG",
                           "MSS_DDR_CS", "MSS_DDR_ODT", "MSS_DDR_CKE",
                           "MSS_DDR_ACT_N", "MSS_DDR_RAM_RST_N",
                           "MSS_DDR_PARITY", "MSS_DDR_CK", "MSS_DDR3_WE_N",
                           "MSS_DDR3_CAS_N", "MSS_DDR3_RAS_N",
                           "MSS_DDR_DM")


def _refine_type(name: str, ptype):
    from bdgen.model import PinType
    if ptype is not PinType.UNSPECIFIED:
        return ptype
    base = name.split("/")[0]
    if base == "MSS_DDR_ALERT_N":
        return PinType.INPUT              # open drain, driven by the DRAM
    if base.startswith(_DDR_CONTROLLER_OUTPUTS):
        return PinType.OUTPUT
    # SerDes direction is named from the MAC's point of view
    if base.startswith("MSS_SGMII_TX"):
        return PinType.OUTPUT
    if base.startswith("MSS_SGMII_RX") or base.startswith("MSS_REFCLK_IN"):
        return PinType.INPUT
    return ptype


def _load_supplied(die: str, package: str):
    """Pins from a vendor symbol dropped into references/, or None."""
    spec = _SUPPLIED_SYMBOL.get((die, package))
    if not spec:
        return None
    import os
    from bdgen.library import kicad_symbols as ks
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    subdir, libname, symbol = spec
    path = os.path.join(root, subdir)
    if not os.path.isdir(path):
        return None
    try:
        part = ks.load_symbol(libname, symbol, symbol_dir=path)
    except (FileNotFoundError, KeyError, ValueError):
        return None
    # The vendor footprint is named "MPFS250T/MPFS160T/MPFS095T-FCVG784_MCH".
    # KiCad escapes the slashes on disk but will not resolve the name through
    # a library table, so the stock footprint is used instead -- it is the same
    # 784-ball 23 x 23 mm 0.8 mm package. The vendor .kicad_mod stays available
    # under references/ for anyone who prefers it.
    fp = ("Package_BGA:Microchip_FCVG784_BGA-784_23x23mm"
          "_Layout28x28_P0.8mm")
    return [(x.name, x.number, x.type) for x in part.pins], fp


#: Where a die has no transcribed ball map, borrow one from a sibling in the
#: same package.  This is sound because within a package the ball -> (bank,
#: polarity, special function) map is die-independent: comparing all three
#: FCVG484 transcriptions gives *zero* structural differences across 484 balls,
#: with only the die-internal GPIO index changing.  That is what Table 1-1
#: means by listing several dice under one package column.
#:
#: FCVG784 is the case where Table 1-1 splits the dice into two columns, and
#: the documented difference is bank 7: present on the 250T/160T, absent on the
#: 095T.  So the borrowed map is used with bank 7 dropped, and those balls are
#: marked unknown rather than guessed.
_PROXY_PIN_MAP = {
    ("MPFS095T", "FCVG784"): ("MPFS250T-FCVG784", ("7",)),
}


def _derive_from_proxy(die: str, package: str):
    """(rows, proxy symbol, dropped banks) borrowed from a sibling die."""
    spec = _PROXY_PIN_MAP.get((die, package))
    if not spec:
        return None
    proxy, drop = spec
    rows = kicad_legacy.vendored().get(proxy)
    if not rows:
        return None

    kept = []
    dropped_supplies = tuple("VDDI" + b for b in drop) + \
                       tuple("VDDAUX" + b for b in drop)
    for name, ball, ptype in rows:
        if kicad_legacy.supply_of(name) in dropped_supplies:
            # The bank is not bonded out, so neither is its supply.
            kept.append(("RESERVED_%s" % ball, ball, PinType.UNSPECIFIED))
            continue
        bank, _pair, _pol = kicad_legacy.classify(name)
        if bank in drop:
            # Bank 7 is not bonded out on this die.  What Microchip does with
            # those 24 balls instead is not documented here, so they are left
            # explicitly unknown rather than assumed to be no-connects.
            kept.append(("RESERVED_%s" % ball, ball, PinType.UNSPECIFIED))
            continue
        kept.append((name, ball, ptype))
    return kept, proxy, drop


def _build_from_pin_table(package: str, pkg: dict, die: str = "MPFS095T"):
    """Build the device from the vendored ball map, or return None."""
    supplied = _load_supplied(die, package)
    if supplied:
        rows, supplied_fp = supplied
        rows = [(n, b, _refine_type(n, t)) for n, b, t in rows]
        return _rows_to_part(rows, package, pkg, "supplied", supplied_fp)

    table = kicad_legacy.vendored()
    rows = table.get(_vendored_symbol(die, package))
    derived_from = ""
    if not rows:
        proxy = _derive_from_proxy(die, package)
        if not proxy:
            return None
        rows, derived_from, _drop = proxy

    return _rows_to_part(rows, package, pkg, derived_from, "")


def _rows_to_part(rows, package, pkg, derived_from, supplied_fp):
    pins, fabric_io = [], {}
    for name, ball, ptype in rows:
        supply = kicad_legacy.supply_of(name)
        if supply:
            # The transcription marks one ball of each supply as a power pin
            # and stacks the rest as no-connect; they are all really supplies.
            pins.append(Pin(ball, supply, PinType.POWER_IN, supply=supply))
            continue
        bank, pair, pol = kicad_legacy.classify(name)
        pins.append(Pin(ball, name, ptype, bank=bank, pair=pair,
                        polarity=pol,
                        functions=tuple(name.split("/"))))
        if bank in ("0", "1", "7", "8", "9"):
            fabric_io[bank] = fabric_io.get(bank, 0) + 1

    banks = {bid: b for bid, b in
             dict(MPFS095T_BANKS, **_EXTRA_BANKS).items()
             if bid in pkg["banks"] or bid in fabric_io}
    for bid in fabric_io:
        banks.setdefault(bid, Bank(bid, BankKind.GPIO,
                                   (1.2, 1.5, 1.8, 2.5, 3.3), "VDDI" + bid,
                                   notes="bonded out in this package"))
    # On FCVG484 the twelve bank-9 I/O share bank-1 power; on the larger
    # packages bank 9 is a supply of its own.
    if package == "FCVG484" and "9" in fabric_io:
        banks["9"] = _FCVG484_BANK9

    return pins, banks, fabric_io, derived_from, supplied_fp


def build_mpfs095t(package: str = "FCVG484", die: str = "MPFS095T") -> Part:
    try:
        pkg = MPFS095T_PACKAGES[package]
    except KeyError:
        raise KeyError("unknown MPFS095T package %r; have %s"
                       % (package, sorted(MPFS095T_PACKAGES))) from None

    real = _build_from_pin_table(package, pkg, die)
    if real is not None:
        pins, banks, fabric_io, derived_from, supplied_fp = real
        return _finish_mpfs095t(package, pkg, pins, banks, fabric_io,
                                provisional=False, die=die,
                                derived_from=derived_from,
                                supplied_fp=supplied_fp)

    fabric_io = pkg["fabric"]
    alloc = _BallAllocator(cols=pkg["cols"])
    pins: list = []

    # -- fabric banks ----------------------------------------------------
    for bank_id in sorted(fabric_io):
        prefix = "HSIO" if bank_id in ("0", "8") else "GPIO"
        for i in range(fabric_io[bank_id] // 2):
            pins += _diff_pair_pins(alloc, bank_id, prefix, i)

    # -- Banks 2 and 4: MSS I/O, muxed -----------------------------------
    bank_slots = {"2": [], "4": []}
    for periph, spec in MSS_PERIPHERALS.items():
        for sig in spec["signals"]:
            bank_slots[spec["bank"]].append((sig, periph))
    for bank_id, slots in bank_slots.items():
        # Group signals that can share a physical pin (mux options).
        seen: dict = {}
        for sig, periph in slots:
            seen.setdefault(sig, []).append(periph)
        for idx, (sig, periphs) in enumerate(sorted(seen.items())):
            pins.append(Pin(alloc.next(), "MSSIO%d_B%s" % (idx, bank_id),
                            PinType.BIDIR, bank=bank_id,
                            functions=(sig,) + tuple(periphs)))

    # -- Bank 3: JTAG and dedicated I/O ----------------------------------
    for nm, ty in [("TCK", PinType.INPUT), ("TMS", PinType.INPUT),
                   ("TDI", PinType.INPUT), ("TDO", PinType.OUTPUT),
                   ("TRSTB", PinType.INPUT), ("JTAGSEL", PinType.INPUT),
                   ("DEVRST_N", PinType.INPUT)]:
        pins.append(Pin(alloc.next(), nm, ty, bank="3", functions=(nm,)))

    # -- Bank 5: MSS SGMII (GEM serdes) ----------------------------------
    for lane in range(2):
        for d, pol in (("TX", "P"), ("TX", "N"), ("RX", "P"), ("RX", "N")):
            pins.append(Pin(alloc.next(),
                            "SGMII%d_%s%s" % (lane, d, pol),
                            PinType.BIDIR, bank="5",
                            pair="SGMII%d_%s" % (lane, d), polarity=pol,
                            functions=("GEM%d_%s" % (lane, d),)))
    for pol in ("P", "N"):
        pins.append(Pin(alloc.next(), "SGMII_REFCLK" + pol, PinType.INPUT,
                        bank="5", pair="SGMII_REFCLK", polarity=pol))

    # -- Bank 6: MSS DDR (x32 + ECC-capable byte lanes) ------------------
    for i in range(32):
        pins.append(Pin(alloc.next(), "DDR_DQ%d" % i, PinType.BIDIR, bank="6",
                        functions=("DDR_DQ%d" % i,)))
    for i in range(4):
        for pol in ("P", "N"):
            pins.append(Pin(alloc.next(), "DDR_DQS%d%s" % (i, pol),
                            PinType.BIDIR, bank="6",
                            pair="DDR_DQS%d" % i, polarity=pol))
        pins.append(Pin(alloc.next(), "DDR_DM%d" % i, PinType.BIDIR, bank="6"))
    for i in range(17):
        pins.append(Pin(alloc.next(), "DDR_A%d" % i, PinType.OUTPUT, bank="6"))
    for nm in ["DDR_BA0", "DDR_BA1", "DDR_BG0", "DDR_CS_N", "DDR_ODT",
               "DDR_CKE", "DDR_ACT_N", "DDR_RESET_N", "DDR_PARITY"]:
        pins.append(Pin(alloc.next(), nm, PinType.OUTPUT, bank="6"))
    # ALERT_n is driven by the DRAM, open drain; the controller listens.
    pins.append(Pin(alloc.next(), "DDR_ALERT_N", PinType.INPUT, bank="6"))
    for pol in ("P", "N"):
        pins.append(Pin(alloc.next(), "DDR_CK" + pol, PinType.OUTPUT,
                        bank="6", pair="DDR_CK", polarity=pol))
    pins.append(Pin(alloc.next(), "DDR_VREF", PinType.PASSIVE, bank="6"))
    pins.append(Pin(alloc.next(), "DDR_RZQ", PinType.PASSIVE, bank="6"))

    # -- XCVR0: 4 lanes --------------------------------------------------
    for lane in range(4):
        for d in ("TX", "RX"):
            for pol in ("P", "N"):
                pins.append(Pin(alloc.next(),
                                "XCVR0_%s%d%s" % (d, lane, pol),
                                PinType.BIDIR, bank="XCVR0",
                                pair="XCVR0_%s%d" % (d, lane), polarity=pol))
    for r in range(2):
        for pol in ("P", "N"):
            pins.append(Pin(alloc.next(), "XCVR0_REFCLK%d%s" % (r, pol),
                            PinType.INPUT, bank="XCVR0",
                            pair="XCVR0_REFCLK%d" % r, polarity=pol))

    # -- Supplies --------------------------------------------------------
    banks = {bid: b for bid, b in
             dict(MPFS095T_BANKS, **_EXTRA_BANKS).items()
             if bid in pkg["banks"]}

    for rail, spec in MPFS095T_RAILS.items():
        pins += _power(alloc, rail, spec["pins"])
    for bank_id, bank in banks.items():
        if bank.kind is BankKind.XCVR:
            continue
        n = 8 if bank.kind in (BankKind.HSIO, BankKind.GPIO,
                               BankKind.MSS_DDR) else 4
        pins += _power(alloc, bank.supply_pin_name, n)
    pins += _power(alloc, "VSS", int(pkg["balls"] * 0.25))

    return _finish_mpfs095t(package, pkg, pins, banks, fabric_io,
                            provisional=True, die=die)


def _finish_mpfs095t(package, pkg, pins, banks, fabric_io, provisional,
                     die="MPFS095T", derived_from="", supplied_fp=""):
    """Assemble the Part.  Shared by the real-pin and placeholder paths."""
    if provisional:
        note = ("Ball numbers and the per-bank I/O split are generated "
                "placeholders. Import the Microchip PolarFire SoC PPAT for "
                "%s-%s with bdgen.library.devices.import_ppat() before "
                "fabrication. Which banks exist in this package is taken "
                "from Table 1-1 of DS60001692E and is not provisional."
                % (die, package))
        source = "generated"
    else:
        note = ("Ball numbers come from a third-party transcription of the "
                "PPAT (KiCad symbol PR #2843, unmerged), not from Microchip "
                "directly. Cross-checks pass -- 484 balls, 38 MSS I/O, bank "
                "set and the bank-9-on-bank-1-power quirk all match "
                "DS60001692E -- but diff against the official PPAT before "
                "committing to fabrication. See vendor/README.md.")
        source = "kicad-symbols#2843"
        if derived_from == "supplied":
            note = ("Ball map from the vendor symbol supplied under "
                    "references/, generated by Microchip for this exact "
                    "ordering part number. Authoritative.")
            source = "vendor-symbol:references/"
            derived_from = ""
        elif derived_from:
            note = ("Ball map DERIVED from %s in the same package, on the "
                    "evidence that within a package the ball-to-bank-and-role "
                    "map is die-independent (all three FCVG484 transcriptions "
                    "agree on every one of 484 balls). Bank 7 is dropped "
                    "because Table 1-1 shows the %s does not bond it out, and "
                    "those balls are marked RESERVED rather than guessed. "
                    "This is an inference, not a transcription -- confirm "
                    "against Microchip's PPAT for %s-%s before fabrication."
                    % (derived_from, die, die, package))
            source = "derived:" + derived_from

    spec = MPFS_DICE[die]
    ordering = pkg["ordering"].replace("MPFS095T", die)
    return Part(
        key="%s_%s" % (die.lower(), package.lower()),
        mpn=ordering,
        manufacturer="Microchip",
        description=("PolarFire SoC FPGA, %dK logic elements, quad 64-bit "
                     "RV64GC U54 + E51 monitor, %d-ball %.3g x %.3g mm %s"
                     % (spec["logic_elements"] // 1000, pkg["balls"],
                        pkg["body_mm"], pkg["body_mm"], package)),
        footprint=(supplied_fp or
                   ("Package_BGA:Microchip_%s_BGA-%d_%gx%gmm"
                    "_Layout%dx%d_P0.8mm"
                    % (package, pkg["balls"], pkg["body_mm"], pkg["body_mm"],
                       pkg["cols"], pkg["cols"]))),
        datasheet="https://ww1.microchip.com/downloads/aemDocuments/documents/FPGA/ProductDocuments/DataSheets/PolarFire-SoC-Datasheet-DS00004248.pdf",
        pins=pins,
        banks=banks,
        rails=dict(MPFS095T_RAILS),
        attributes={
            "family": "polarfire_soc",
            "vendor": "microchip",
            "toolchain": "libero_soc",
            "mpn_source": ("datasheet: Microchip PolarFire SoC ordering code, "
                           "die %s in package %s, speed grade -1, industrial"
                           % (die, package)),
            "die": die,
            "logic_elements": spec["logic_elements"],
            "math_blocks": spec["math_blocks"],
            "lsram_blocks": spec["lsram_blocks"],
            "usram_blocks": spec["usram_blocks"],
            "fabric_ram_mbit": spec["ram_mbit"],
            "ddr_widths": spec["ddr_widths"],
            "ram_kb": 857.6,
            "xcvr_lanes": MPFS_XCVR_BONDED.get((die, package),
                                               spec["xcvr_lanes_die"]),
            "xcvr_lanes_die": spec["xcvr_lanes_die"],
            "xcvr_max_gbps": 12.7,
            "mss": {
                "app_cores": 4, "app_core": "SiFive U54 RV64GC",
                "monitor_core": "SiFive E51 RV64IMAC",
                "l2_cache_kb": 2048,
                "peripherals": sorted(MSS_PERIPHERALS),
            },
            "package": package,
            "balls": pkg["balls"],
            "fabric_io": dict(fabric_io),
            "mss_io_count": 38,
            "nonvolatile_config": True,   # flash FPGA: no external bitstream ROM
            "pin_source": source,
            "pin_source_derived": bool(derived_from),
            "provisional_pins": provisional,
            "provisional_note": note,
        },
    )


# --------------------------------------------------------------------------
# AMD/Xilinx Zynq-7020 XC7Z020-CLG400 (the reference design's device)
# --------------------------------------------------------------------------

XC7Z020_BANKS = {
    "0":  Bank("0", BankKind.PS_MIO, (1.8, 2.5, 3.3), "VCCO_MIO",
               "Processing-system multiplexed I/O"),
    "34": Bank("34", BankKind.PL_IO, (1.2, 1.5, 1.8, 2.5, 3.3), "VCCO_34",
               "PL HR bank, 48 I/O"),
    "35": Bank("35", BankKind.PL_IO, (1.2, 1.5, 1.8, 2.5, 3.3), "VCCO_35",
               "PL HR bank, 48 I/O"),
    "PS_DDR": Bank("PS_DDR", BankKind.MSS_DDR, (1.35, 1.5), "VCCO_DDR",
                   "Hard PS DDR3 controller"),
}

XC7Z020_RAILS = {
    "VCCINT":     dict(nominal=1.00, pins=20, description="PL core",
                       sequence_group=0),
    "VCCBRAM":    dict(nominal=1.00, pins=6, description="PL block RAM",
                       sequence_group=0),
    "VCCAUX":     dict(nominal=1.80, pins=8, description="PL auxiliary",
                       sequence_group=1),
    "VCCPINT":    dict(nominal=1.00, pins=10, description="PS core",
                       sequence_group=0),
    "VCCPAUX":    dict(nominal=1.80, pins=4, description="PS auxiliary",
                       sequence_group=1),
    "VCCPLL":     dict(nominal=1.80, pins=3, description="PS PLL",
                       sequence_group=1),
    "VCCADC":     dict(nominal=1.80, pins=2, description="XADC supply",
                       sequence_group=2),
}

# PS peripherals available on Zynq bank 0 MIO, as used by the Alpha15.
ZYNQ_PS_PERIPHERALS = {
    "ENET0": ["ENET0_TX_CLK", "ENET0_TXD0", "ENET0_TXD1", "ENET0_TXD2",
              "ENET0_TXD3", "ENET0_TX_CTL", "ENET0_RX_CLK", "ENET0_RXD0",
              "ENET0_RXD1", "ENET0_RXD2", "ENET0_RXD3", "ENET0_RX_CTL",
              "ENET0_MDC", "ENET0_MDIO"],
    "USB0":  ["USB0_CLK", "USB0_DIR", "USB0_NXT", "USB0_STP"] +
             ["USB0_DATA%d" % i for i in range(8)],
    "SD0":   ["SD0_CLK", "SD0_CMD", "SD0_DATA0", "SD0_DATA1", "SD0_DATA2",
              "SD0_DATA3", "SD0_CD"],
    "UART0": ["UART0_TX", "UART0_RX"],
    "I2C0":  ["I2C0_SCL", "I2C0_SDA"],
    "I2C1":  ["I2C1_SCL", "I2C1_SDA"],
    "QSPI":  ["QSPI_CLK", "QSPI_CS", "QSPI_IO0", "QSPI_IO1", "QSPI_IO2",
              "QSPI_IO3"],
}


def build_xc7z020_clg400() -> Part:
    alloc = _BallAllocator(cols=20)
    pins: list = []

    # PL banks 34 and 35, 48 I/O each, arranged in 24 differential pairs.
    for bank_id in ("34", "35"):
        for i in range(24):
            pair = "IO_L%dB%s" % (i, bank_id)
            for pol, suffix in (("P", "P"), ("N", "N")):
                pins.append(Pin(alloc.next(),
                                "IO_L%d%s_%s" % (i, suffix, bank_id),
                                PinType.BIDIR, bank=bank_id, pair=pair,
                                polarity=pol))

    # PS MIO 0..53
    for i in range(54):
        fns = tuple(p for p, sigs in ZYNQ_PS_PERIPHERALS.items()
                    for _ in sigs)  # muxable set; MIO map is broad
        pins.append(Pin(alloc.next(), "MIO%d" % i, PinType.BIDIR, bank="0",
                        functions=fns[:0] or ("MIO",)))

    # PS DDR3
    for i in range(32):
        pins.append(Pin(alloc.next(), "DDR_DQ%d" % i, PinType.BIDIR,
                        bank="PS_DDR"))
    for i in range(4):
        for pol in ("P", "N"):
            pins.append(Pin(alloc.next(), "DDR_DQS%d%s" % (i, pol),
                            PinType.BIDIR, bank="PS_DDR",
                            pair="DDR_DQS%d" % i, polarity=pol))
        pins.append(Pin(alloc.next(), "DDR_DM%d" % i, PinType.OUTPUT,
                        bank="PS_DDR"))
    for i in range(15):
        pins.append(Pin(alloc.next(), "DDR_A%d" % i, PinType.OUTPUT,
                        bank="PS_DDR"))
    for nm in ["DDR_BA0", "DDR_BA1", "DDR_BA2", "DDR_CS_N", "DDR_RAS_N",
               "DDR_CAS_N", "DDR_WE_N", "DDR_ODT", "DDR_CKE", "DDR_RESET_N",
               "DDR_VRP", "DDR_VRN", "DDR_VREF0", "DDR_VREF1"]:
        pins.append(Pin(alloc.next(), nm, PinType.OUTPUT, bank="PS_DDR"))
    for pol in ("P", "N"):
        pins.append(Pin(alloc.next(), "DDR_CK" + pol, PinType.OUTPUT,
                        bank="PS_DDR", pair="DDR_CK", polarity=pol))

    for nm in ["PS_CLK", "PS_PORB", "PS_SRSTB", "TCK", "TMS", "TDI", "TDO",
               "PROGRAM_B", "INIT_B", "DONE", "CFGBVS", "M0", "M1", "M2"]:
        pins.append(Pin(alloc.next(), nm, PinType.BIDIR, bank="0"))

    for rail, spec in XC7Z020_RAILS.items():
        pins += _power(alloc, rail, spec["pins"])
    for bank_id, bank in XC7Z020_BANKS.items():
        pins += _power(alloc, bank.supply_pin_name, 6)
    pins += _power(alloc, "GND", 90)

    return Part(
        key="xc7z020_clg400",
        mpn="XC7Z020-2CLG400I",
        manufacturer="AMD Xilinx",
        description=("Zynq-7020 SoC, dual Cortex-A9 PS + Artix-7 PL, "
                     "400-ball 17x17 mm CLG"),
        footprint="Package_BGA:Xilinx_CLG400",
        pins=pins,
        banks=dict(XC7Z020_BANKS),
        rails=dict(XC7Z020_RAILS),
        attributes={
            "family": "zynq7000",
            "vendor": "amd_xilinx",
            "toolchain": "vivado",
            "logic_cells": 85000,
            "dsp_slices": 220,
            "ps_cores": 2,
            "ps_core": "ARM Cortex-A9",
            "xcvr_lanes": 0,
            "fabric_io": {"34": 48, "35": 48},
            "ps_peripherals": sorted(ZYNQ_PS_PERIPHERALS),
            "nonvolatile_config": False,   # SRAM FPGA: needs a boot device
            "provisional_pins": True,
        },
    )


# --------------------------------------------------------------------------
# PPAT / package-file import
# --------------------------------------------------------------------------

def import_ppat(part: Part, csv_path: str,
                pin_col: str = "Pin Number",
                name_col: str = "Pin Name",
                bank_col: str = "Bank Number") -> int:
    """Replace generated ball ids with a vendor pin table.

    Accepts the CSV export of Microchip's Packaging Pin Assignment Table or a
    Xilinx package file with equivalent columns.  Matching is by pin *name*.
    Returns the number of pins re-mapped.
    """
    by_name: dict = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            nm = (row.get(name_col) or "").strip()
            num = (row.get(pin_col) or "").strip()
            if nm and num:
                by_name.setdefault(nm, []).append(
                    (num, (row.get(bank_col) or "").strip()))

    remapped = 0
    new_pins = []
    counters: dict = {}
    for p in part.pins:
        hits = by_name.get(p.name)
        if hits:
            k = counters.get(p.name, 0)
            counters[p.name] = k + 1
            if k < len(hits):
                num, bank = hits[k]
                new_pins.append(Pin(num, p.name, p.type,
                                    bank=bank or p.bank, pair=p.pair,
                                    polarity=p.polarity, supply=p.supply,
                                    functions=p.functions))
                remapped += 1
                continue
        new_pins.append(p)

    part.pins = new_pins
    part.reindex()
    if remapped and remapped >= len([p for p in part.pins if not p.is_power]):
        part.attributes["provisional_pins"] = False
    part.attributes["ppat_source"] = csv_path
    part.attributes["ppat_remapped"] = remapped
    return remapped


def build_mpfs095t_fcvg484() -> Part:
    return build_mpfs095t("FCVG484")


def register(lib) -> None:
    for package in MPFS095T_PACKAGES:
        lib.add(build_mpfs095t(package))
    # Larger dice in the same FCVG784 package -- a drop-in density upgrade.
    for die in ("MPFS160T", "MPFS250T"):
        lib.add(build_mpfs095t("FCVG784", die=die))
    lib.add(build_xc7z020_clg400())
