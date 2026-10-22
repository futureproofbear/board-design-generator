"""Everything on the board that is not the FPGA.

Parts come from two places:

*   ``_kicad(...)`` pulls a stock KiCad symbol, so pin numbers, electrical types
    and the default footprint are the real ones.
*   ``_native(...)`` defines a part bdgen needs that KiCad does not ship.  These
    are signal-accurate (names and directions taken from the vendor datasheet)
    but their pin *numbers* are sequential placeholders, so they are tagged
    provisional and the rule engine reports them.
"""
from __future__ import annotations

from bdgen.model import Part, Pin, PinType

from bdgen.library import kicad_symbols as ks
from bdgen.library import pinouts

P = PinType


def _native(key, mpn, mfr, desc, signals, footprint="", rails=None,
            attributes=None) -> Part:
    """Build a part from an ordered list of (name, PinType) signal tuples."""
    pins = []
    for i, spec in enumerate(signals, start=1):
        if len(spec) == 3:
            name, ty, supply = spec
        else:
            name, ty = spec
            supply = name if ty in (P.POWER_IN, P.POWER_OUT) else ""
        pair = polarity = ""
        if name.endswith("_P") or name.endswith("+"):
            pair, polarity = name.rstrip("+").rstrip("_P").rstrip("_"), "P"
        elif name.endswith("_N") or name.endswith("-"):
            pair, polarity = name.rstrip("-").rstrip("_N").rstrip("_"), "N"
        pins.append(Pin(str(i), name, ty, supply=supply, pair=pair,
                        polarity=polarity, functions=(name,)))
    # Every ``_native`` part is written down from its datasheet, ordering code
    # included -- that is what "native" means here.  Recording that as
    # ``mpn_source`` is what lets ``bom.orderable`` tell these apart from a
    # stock KiCad symbol, whose "MPN" is only ever its symbol name.
    attrs = {"provisional_pins": True, "source": "native",
             "pin_source": "generated",
             "mpn_source": "datasheet: ordering code for " + mpn}
    attrs.update(attributes or {})
    part = Part(key=key, mpn=mpn, manufacturer=mfr, description=desc,
                footprint=footprint, pins=pins, rails=rails or {},
                attributes=attrs)
    # A transcribed vendor table replaces the placeholder pins outright.
    pinouts.apply(part)
    return part


def _kicad(lib, sym, key="", **attrs) -> Part:
    p = ks.load_symbol(lib, sym, key=key)
    p.attributes.setdefault("pin_source", "kicad:%s/%s" % (lib, sym))
    p.attributes.update(attrs)
    return p


# --------------------------------------------------------------------------
# Signal chain: converters and clocking (Alpha15 originals, carried over)
# --------------------------------------------------------------------------

def ltc2387_18() -> Part:
    """Analog Devices LTC2387-18: 18-bit 15 Msps SAR ADC, LVDS output."""
    return _native(
        "ltc2387_18", "LTC2387IUH-18#PBF", "Analog Devices",
        "18-bit 15 Msps differential-input SAR ADC, 1/2-lane LVDS output",
        [
            ("AIN_P", P.INPUT), ("AIN_N", P.INPUT),
            ("REFBUF", P.PASSIVE), ("REF", P.PASSIVE), ("VCM", P.OUTPUT),
            ("CNV_P", P.INPUT), ("CNV_N", P.INPUT),
            ("CLK_P", P.INPUT), ("CLK_N", P.INPUT),
            ("DA_P", P.OUTPUT), ("DA_N", P.OUTPUT),
            ("DB_P", P.OUTPUT), ("DB_N", P.OUTPUT),
            ("DCO_P", P.OUTPUT), ("DCO_N", P.OUTPUT),
            ("TESTPAT", P.INPUT), ("TWOLANES", P.INPUT), ("PD", P.INPUT),
            ("VDD", P.POWER_IN), ("VDDLBYP", P.PASSIVE),
            ("OVDD", P.POWER_IN), ("OGND", P.POWER_IN, "GND"),
            ("GND", P.POWER_IN),
        ],
        footprint="Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm",
        rails={
            "VDD":  dict(nominal=5.0, min=4.75, max=5.25, current_ma=42,
                         description="5 V analog supply"),
            "VDDL": dict(nominal=2.5, min=2.375, max=2.625, current_ma=30,
                         description="2.5 V analog supply; sets TWOLANES level"),
            "OVDD": dict(nominal=2.5, min=2.375, max=2.625, current_ma=25,
                         description=("2.5 V LVDS output supply; sets PD and "
                                      "TESTPAT logic levels")),
        },
        attributes={"resolution_bits": 18, "msps": 15,
                    "output": "lvds", "lanes": (1, 2),
                    "datasheet": "https://www.analog.com/media/en/technical-documentation/data-sheets/23871fb.pdf"},
    )


def ad9747() -> Part:
    """Analog Devices AD9747: dual 16-bit 250 MSPS current-output DAC."""
    sig = [("CLK_P", P.INPUT), ("CLK_N", P.INPUT),
           ("RESET", P.INPUT), ("SDIO", P.BIDIR), ("SCLK", P.INPUT),
           ("CS_N", P.INPUT), ("SDO", P.TRISTATE),
           ("FSADJ1", P.PASSIVE), ("FSADJ2", P.PASSIVE),
           ("REFIO", P.PASSIVE),
           ("IOUTA1", P.OUTPUT), ("IOUTB1", P.OUTPUT),
           ("IOUTA2", P.OUTPUT), ("IOUTB2", P.OUTPUT),
           ("IRQ", P.OPEN_COLLECTOR)]
    sig += [("P1D%d" % i, P.INPUT) for i in range(16)]
    sig += [("P2D%d" % i, P.INPUT) for i in range(16)]
    sig += [("AVDD33", P.POWER_IN), ("DVDD33", P.POWER_IN),
            ("DVDD18", P.POWER_IN), ("CVDD18", P.POWER_IN),
            ("ACOM", P.POWER_IN, "GND"), ("DCOM", P.POWER_IN, "GND")]
    return _native(
        "ad9747", "AD9747BCPZ", "Analog Devices",
        "Dual 16-bit 250 MSPS current-output DAC, LVCMOS parallel bus",
        sig,
        footprint="Package_CSP:LFCSP-72-1EP_10x10mm_P0.5mm_EP5.3x5.3mm",
        rails={
            "AVDD33": dict(nominal=3.3, min=3.13, max=3.47, current_ma=63,
                           description="DAC analog supply"),
            "DVDD33": dict(nominal=3.3, min=3.13, max=3.47, current_ma=40,
                           description=("Digital supply; sets the P1Dx/P2Dx "
                                        "parallel bus logic level")),
            "DVDD18": dict(nominal=1.8, min=1.71, max=1.89, current_ma=30,
                           description="Digital core supply"),
            "CVDD18": dict(nominal=1.8, min=1.71, max=1.89, current_ma=12,
                           description="Clock supply"),
        },
        attributes={"resolution_bits": 16, "msps": 250, "channels": 2,
                    "bus": "lvcmos33_parallel",
                    "bus_level_rail": "DVDD33",
                    "bus_level_fixed": True,
                    # Data-port inputs are TTL-threshold, NOT ratiometric to
                    # DVDD33 (datasheet "DATA PORT INPUTS": VIH 2.0 V min,
                    # VIL 0.8 V max).  This is what actually decides which
                    # bank voltages can drive the bus.
                    "input_levels": {"vih_min": 2.0, "vil_max": 0.8,
                                     "abs_max": 3.6,
                                     "pins": ["P1D", "P2D"]},
                    "bus_level_note": ("DVDD33 is specified at 3.3 V; the "
                                       "datasheet gives no 2.5 V option, so "
                                       "the parallel bus cannot simply be "
                                       "re-referenced to a lower bank voltage")},
    )


def lmk04906() -> Part:
    """TI LMK04906: dual-PLL ultra-low-jitter clock jitter cleaner."""
    sig = [("CLKin0_P", P.INPUT), ("CLKin0_N", P.INPUT),
           ("CLKin1_P", P.INPUT), ("CLKin1_N", P.INPUT),
           ("CLKin2", P.INPUT),
           ("OSCin_P", P.INPUT), ("OSCin_N", P.INPUT),
           ("OSCout0_P", P.OUTPUT), ("OSCout0_N", P.OUTPUT),
           ("CLKuWire", P.INPUT), ("DATAuWire", P.INPUT),
           ("LEuWire", P.INPUT), ("READBACK", P.TRISTATE),
           ("Status_LD", P.OUTPUT), ("Status_Holdover", P.OUTPUT),
           ("SYNC", P.INPUT), ("CPout1", P.PASSIVE), ("CPout2", P.PASSIVE),
           ("Fin", P.INPUT), ("BYPASS", P.PASSIVE)]
    # 6 differential output pairs are bonded out on the WQFN-64.
    for i in (0, 1, 2, 3, 4, 5):
        sig += [("CLKout%d_P" % i, P.OUTPUT), ("CLKout%d_N" % i, P.OUTPUT)]
    sig += [("Vcc1", P.POWER_IN), ("Vcc2", P.POWER_IN), ("Vcc3", P.POWER_IN),
            ("Vcc_CLK", P.POWER_IN), ("GND", P.POWER_IN)]
    return _native(
        "lmk04906", "LMK04906BISQ", "Texas Instruments",
        "Dual-PLL ultra-low-jitter clock jitter cleaner, 6 differential outputs",
        sig,
        footprint="Package_DFN_QFN:QFN-64-1EP_9x9mm_P0.5mm_EP4.7x4.7mm",
        # The transcribed vendor table (vendor/pinouts/lmk04906.csv) bonds all
        # thirteen supply balls into one group named "Vcc"; there is no "Vcc1"
        # or "Vcc_CLK" pin to hang a requirement on, so declaring those names
        # meant power.device_rails silently checked nothing on this part.
        rails={
            "Vcc": dict(nominal=3.3, min=3.15, max=3.45, current_ma=300,
                        description="Clock generator core (120 mA) plus "
                                    "output drivers (180 mA)"),
        },
        attributes={"outputs": 6, "jitter_fs_rms": 111, "plls": 2},
    )


def ad5686() -> Part:
    """Analog Devices AD5686: quad 16-bit voltage-output DAC, SPI."""
    return _native(
        "ad5686", "AD5686BRUZ", "Analog Devices",
        "Quad 16-bit nanoDAC+, SPI, external reference",
        [
            ("VOUTA", P.OUTPUT), ("VOUTB", P.OUTPUT),
            ("VOUTC", P.OUTPUT), ("VOUTD", P.OUTPUT),
            ("VREF", P.PASSIVE), ("VLOGIC", P.POWER_IN),
            ("SYNC_N", P.INPUT), ("SCLK", P.INPUT), ("DIN", P.INPUT),
            ("SDO", P.TRISTATE), ("LDAC_N", P.INPUT), ("RESET_N", P.INPUT),
            ("GAIN", P.INPUT), ("RSTSEL", P.INPUT),
            ("VDD", P.POWER_IN), ("GND", P.POWER_IN),
        ],
        footprint="Package_SO:TSSOP-16_4.4x5mm_P0.65mm",
        rails={"VDD": dict(nominal=2.5, current_ma=5,
                           description="Precision DAC supply")},
        attributes={"resolution_bits": 16, "channels": 4},
    )


def dp83867() -> Part:
    """TI DP83867IS: single-port Gigabit PHY, SGMII or RGMII to the MAC.

    Chosen over the VSC8552 because this board needs one port.  The VSC8552 is
    a 256-ball dual-port BGA; this is a 48-pin 7 x 7 mm VQFN with the same
    SGMII host interface, a fifth of the area, and 8 kV IEC 61000-4-2 on the
    line side, which matters on a connector-facing part.

    Pins come from vendor/pinouts/phy_dp83867.csv; the placeholders here are
    replaced on load.
    """
    return _native(
        "phy_dp83867", "DP83867ISRGZ", "Texas Instruments",
        "Single-port 10/100/1000BASE-T PHY, SGMII/RGMII, 48-VQFN",
        [("PLACEHOLDER", P.PASSIVE)],
        footprint="Package_DFN_QFN:VQFN-48-1EP_7x7mm_P0.5mm_EP5.15x5.15mm",
        rails={
            "VDD1P0":  dict(nominal=1.0, min=0.95, max=1.155, current_ma=240,
                            description="PHY analogue and digital core"),
            "VDDA2P5": dict(nominal=2.5, min=2.375, max=2.625, current_ma=110,
                            description="2.5 V analogue"),
            "VDDA1P8": dict(nominal=1.8, min=1.71, max=1.89, current_ma=60,
                            description=("1.8 V analogue; internally "
                                         "regulated, external supply optional "
                                         "for lower power")),
            "VDDIO":   dict(nominal=1.8, min=1.71, max=1.89, current_ma=20,
                            description=("MDIO and LED I/O; 1.8 / 2.5 / 3.3 V "
                                         "selectable, set to match the MSS "
                                         "bank driving MDIO")),
        },
        attributes={"ports": 1, "host_interface": "sgmii",
                    "line_rate_mbps": 1000,
                    "power_mw": 457,
                    "esd_contact_kv": 8,
                    "temp_range_c": (-40, 85),
                    "datasheet": "https://www.ti.com/lit/ds/symlink/dp83867is.pdf"},
    )


def vsc8552() -> Part:
    """Microchip VSC8552: dual-port Gigabit PHY with an SGMII host interface.

    This is the pairing Microchip uses on the PolarFire SoC Icicle Kit (a
    VSC8662 there, which is no longer recommended for new designs).  The GEM
    MACs reach it over the bank 5 SerDes, so the host side costs two
    differential pairs per port instead of the twelve MSSIO a RGMII PHY needs
    -- which matters, because the 38 MSS I/O are already nearly spoken for.
    """
    sig = []
    for port in (0, 1):
        sig += [("SGMII%d_TXP" % port, P.INPUT),
                ("SGMII%d_TXN" % port, P.INPUT),
                ("SGMII%d_RXP" % port, P.OUTPUT),
                ("SGMII%d_RXN" % port, P.OUTPUT)]
        for pair in "ABCD":
            sig += [("P%d_MDI%sP" % (port, pair), P.BIDIR),
                    ("P%d_MDI%sN" % (port, pair), P.BIDIR)]
        sig += [("P%d_LED0" % port, P.OUTPUT), ("P%d_LED1" % port, P.OUTPUT)]
    sig += [("MDC", P.INPUT), ("MDIO", P.BIDIR),
            ("REFCLKP", P.INPUT), ("REFCLKN", P.INPUT),
            ("NRESET", P.INPUT), ("NINT", P.OPEN_COLLECTOR),
            ("REFREZ", P.PASSIVE), ("RCVRD_CLK", P.OUTPUT),
            ("VDDAH", P.POWER_IN), ("VDDA_SD", P.POWER_IN),
            ("VDD_1P0", P.POWER_IN), ("VDDIO", P.POWER_IN),
            ("VSS", P.POWER_IN, "GND")]
    return _native(
        "phy_vsc8552", "VSC8552XJG", "Microchip",
        "Dual-port Gigabit Ethernet PHY, SGMII host interface, copper MDI",
        sig,
        footprint="Package_DFN_QFN:VQFN-100-1EP_12x12mm_P0.4mm_EP8x8mm",
        rails={
            "VDD_1P0": dict(nominal=1.0, min=0.95, max=1.05, current_ma=420,
                            description="PHY digital core"),
            "VDDAH":   dict(nominal=3.3, min=3.13, max=3.47, current_ma=180,
                            description="Analogue line driver"),
            "VDDA_SD": dict(nominal=1.0, min=0.95, max=1.05, current_ma=150,
                            description="SerDes analogue"),
            "VDDIO":   dict(nominal=2.5, min=2.375, max=2.625, current_ma=40,
                            description="MDIO / LED I/O"),
        },
        attributes={"ports": 2, "host_interface": "sgmii",
                    "line_rate_mbps": 1000},
    )


def ad9783() -> Part:
    """Analog Devices AD9783: dual 16-bit 500 MSPS DAC, LVDS interface.

    The LVDS sibling of the AD9747 -- same 72-lead LFCSP, same output stage,
    same 8.6 to 31.7 mA full-scale range, same four supplies, same auxiliary
    offset DACs.  What differs is the front end: 16 LVDS data pairs plus a DCI
    input clock and a DCO output clock, instead of 32 single-ended LVCMOS
    lines referenced to a 3.3 V pad ring.  That doubles the sample rate, gains
    about 14 dB of WCDMA ACLR, and lets the bus sit in a 1.8 V or 2.5 V bank.
    """
    sig = [("CLK_P", P.INPUT), ("CLK_N", P.INPUT),
           ("DCI_P", P.INPUT), ("DCI_N", P.INPUT),
           ("DCO_P", P.OUTPUT), ("DCO_N", P.OUTPUT),
           ("RESET", P.INPUT), ("SDIO", P.BIDIR), ("SCLK", P.INPUT),
           ("CS_N", P.INPUT), ("SDO", P.TRISTATE),
           ("FSADJ", P.PASSIVE), ("REFIO", P.PASSIVE),
           ("IOUT1P", P.OUTPUT), ("IOUT1N", P.OUTPUT),
           ("IOUT2P", P.OUTPUT), ("IOUT2N", P.OUTPUT),
           ("AUX1P", P.OUTPUT), ("AUX1N", P.OUTPUT),
           ("AUX2P", P.OUTPUT), ("AUX2N", P.OUTPUT)]
    for i in range(16):
        sig += [("D%dP" % i, P.INPUT), ("D%dN" % i, P.INPUT)]
    sig += [("AVDD33", P.POWER_IN), ("DVDD33", P.POWER_IN),
            ("DVDD18", P.POWER_IN), ("CVDD18", P.POWER_IN),
            ("AVSS", P.POWER_IN, "GND"), ("DVSS", P.POWER_IN, "GND"),
            ("CVSS", P.POWER_IN, "GND")]
    return _native(
        "ad9783", "AD9783BCPZ", "Analog Devices",
        "Dual 16-bit 500 MSPS current-output DAC, LVDS interface",
        sig,
        footprint="Package_CSP:LFCSP-72-1EP_10x10mm_P0.5mm_EP5.3x5.3mm",
        rails={
            "AVDD33": dict(nominal=3.3, min=3.13, max=3.47, current_ma=62,
                           description="DAC analog supply"),
            "DVDD33": dict(nominal=3.3, min=3.13, max=3.47, current_ma=12,
                           description="Digital and output pad ring supply"),
            "DVDD18": dict(nominal=1.8, min=1.71, max=1.89, current_ma=44,
                           description="Digital core and LVDS receivers"),
            "CVDD18": dict(nominal=1.8, min=1.71, max=1.89, current_ma=22,
                           description="Clock supply"),
        },
        attributes={"resolution_bits": 16, "msps": 500, "channels": 2,
                    "bus": "lvds", "bus_pairs": 16,
                    "aclr_dbc_61m44": 80,
                    "iout_fs_ma": (8.6, 31.7),
                    "datasheet": "https://www.analog.com/media/en/technical-documentation/data-sheets/ad9780_9781_9783.pdf"},
    )


# --------------------------------------------------------------------------
# PolarFire-specific additions the Zynq design did not need
# --------------------------------------------------------------------------

def mcp16502() -> Part:
    """Microchip MCP16502: PMIC with sequenced rails, used to sequence the SoC."""
    sig = [("VIN", P.POWER_IN), ("PWRHLD", P.INPUT), ("LPM", P.INPUT),
           ("SCL", P.INPUT), ("SDA", P.BIDIR), ("INT_N", P.OPEN_COLLECTOR),
           ("PG", P.OPEN_COLLECTOR), ("GND", P.POWER_IN)]
    for i in (1, 2, 3, 4):
        sig += [("SW%d" % i, P.POWER_OUT), ("FB%d" % i, P.INPUT)]
    sig += [("LDO1", P.POWER_OUT), ("LDO2", P.POWER_OUT)]
    return _native(
        "mcp16502", "MCP16502TAB-E/S8B", "Microchip",
        "4-buck + 2-LDO PMIC with programmable power-up sequencing",
        sig,
        footprint="Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm",
        attributes={"bucks": 4, "ldos": 2, "sequencer": True},
    )


def buck_lt8645s() -> Part:
    """LT8645S: 65V, 8A synchronous step-down Silent Switcher 2.

    Replaces the ADP7118 `mpn_placeholder` on `VDD_3V3`, which budgets 5000 mA
    against a 200 mA linear part -- 25x over, and 43.5 W if it were real
    (D-053). 5 A is not padded: nine child rails hang off that rail and the
    PMIC alone draws about 2.5 A.

    **Pins are transcribed from the PIN FUNCTIONS table of
    `references/LT8645S.pdf`**, not from a search result -- two searches once
    returned two different and both wrong pinouts for the LTC2387-18.

    Pin order is the standard QFN counter-clockwise from top-left, confirmed
    twice rather than assumed: the datasheet's PIN CONFIGURATION prints the top
    row "32 31 30 29 28 27" left-to-right, so 32 sits beside pin 1 at the
    top-left corner; and the assignment is symmetric about that origin, VIN on
    4,5,6 mirroring 21,22,23 and GND on 8,9,10 mirroring 17,18,19.

    Footprint is generated by `tools/make_lqfn32.py` from LTC DWG
    # 05-08-7027 Rev A. Nothing in any library has this package: KiCad upstream
    carries 515 footprints in `Package_DFN_QFN` and every QFN-32 among them is
    square. **A single-exposed-pad QFN is not a substitute** -- note 6 of the
    drawing says the heat feature is segmented in a 2x3 matrix, so a solid pad
    has the right outline and the wrong structure.
    """
    sig = [("BIAS", P.POWER_IN), ("INTVCC", P.POWER_OUT)]
    sig += [("NC", P.NC)]                                        # 3
    sig += [("VIN", P.POWER_IN)] * 3                             # 4,5,6
    sig += [("NC", P.NC)]                                        # 7
    sig += [("GND", P.POWER_IN)] * 3                             # 8,9,10
    sig += [("BST", P.PASSIVE)]                                  # 11
    # SW is PASSIVE, not POWER_OUT, and the reason is KiCad's ERC rather than
    # taste. One internal switch is brought out on several pins -- the
    # datasheet says "tie these pins together" -- and any pin type that counts
    # as a driver makes KiCad report "Pins of type Power output and Power
    # output are connected" for a contention that cannot exist. The regulated
    # output is the rail *after* the inductor, not this node.
    sig += [("SW", P.PASSIVE)] * 5                               # 12-16
    sig += [("GND", P.POWER_IN)] * 3                             # 17,18,19
    sig += [("NC", P.NC)]                                        # 20
    sig += [("VIN", P.POWER_IN)] * 3                             # 21,22,23
    sig += [("NC", P.NC)]                                        # 24
    sig += [("EN/UV", P.INPUT), ("RT", P.PASSIVE),
            ("CLKOUT", P.OUTPUT), ("SYNC/MODE", P.INPUT),
            ("TR/SS", P.PASSIVE), ("GND", P.POWER_IN),
            ("PG", P.OPEN_COLLECTOR), ("FB", P.INPUT)]           # 25-32
    sig += [("GND", P.POWER_IN)] * 6                             # 33-38 EP
    return _native(
        "buck_lt8645s", "LT8645SIV#PBF", "Analog Devices",
        "65V, 8A Synchronous Step-Down Silent Switcher 2, LQFN-32 6x4mm",
        sig,
        footprint="bdgen_local:LQFN-32-6EP_4x6mm_P0.5mm_EP2.45x4.45mm"
                  "_6xSegment",
        attributes={
            "provisional_pins": False,
            "pin_source": "datasheet:references/LT8645S.pdf PIN FUNCTIONS",
            "footprint_source": "references/"
                                "LQFN-32_6x4mm_LTC-DWG-05-08-7027-RevA.jpg "
                                "via tools/make_lqfn32.py",
            "vin_max_v": 65.0,
            "iout_max_a": 8.0,
            "topology": "synchronous buck",
        },
    )


def buck_lt8610ac() -> Part:
    """LT8610AC: 42V, 3.5A synchronous step-down, MSOP-16E.

    Replaces the ADP7118 `mpn_placeholder` on **both** `VDD_5V0` (2500 mA) and
    `VDD_6V0` (1000 mA) -- one BOM line for two placements, and 3.5 A covers
    the larger of them with headroom. V(IN) absolute maximum **42 V** against a
    12 V jack, where the ADP5074 considered for the negative rail offers only
    15 V.

    Pins from the PIN CONFIGURATION of `references/LT8610AC.pdf` (Farnell
    mirror 1862009; analog.com times out, per `datasheet-source`). The exposed
    pad is pin 17 and is GND -- "MUST BE SOLDERED TO PCB" -- which matches the
    stock footprint's own numbering, checked rather than assumed.
    """
    sig = [("SYNC", P.INPUT), ("TR/SS", P.PASSIVE), ("RT", P.PASSIVE),
           ("EN/UV", P.INPUT), ("VIN", P.POWER_IN), ("VIN", P.POWER_IN),
           ("NC", P.NC), ("GND", P.POWER_IN),
           # PASSIVE for the same reason as the LT8645S above.
           ("SW", P.PASSIVE), ("SW", P.PASSIVE), ("SW", P.PASSIVE),
           ("BST", P.PASSIVE), ("INTVCC", P.POWER_OUT),
           ("BIAS", P.POWER_IN), ("PG", P.OPEN_COLLECTOR), ("FB", P.INPUT),
           ("GND", P.POWER_IN)]                      # 17 = exposed pad
    return _native(
        "buck_lt8610ac", "LT8610ACEMSE#PBF", "Analog Devices",
        "42V, 3.5A Synchronous Step-Down DC/DC Converter, MSOP-16E",
        sig,
        footprint="Package_SO:MSOP-16-1EP_3x4.039mm_P0.5mm_EP1.651x2.845mm",
        attributes={
            "provisional_pins": False,
            "pin_source": "datasheet:references/LT8610AC.pdf "
                          "PIN CONFIGURATION",
            "vin_max_v": 42.0, "iout_max_a": 3.5,
            "topology": "synchronous buck",
        },
    )


def inverting_lt3581() -> Part:
    """LT3581: 3.3A boost/inverting DC/DC converter, MSOP-16E.

    Replaces the `ldo_adp7118` placeholder on `VDD_N3V3_EXP`, the last
    unresolved regulator on the board. A positive linear regulator cannot make
    a negative rail at any current, which `power.source_current_rating` had
    been reporting as an ERROR since the rail was declared.

    Why this part and not the ADP5074 the earlier note named: the ADP5074
    datasheet could not be retrieved from any source, and its 15 V maximum
    input is thin against a 12 V jack sitting at 13.2 V with a +10% adapter.
    The LT3581's is **40 V absolute maximum, 22 V operating** (page 2,
    ABSOLUTE MAXIMUM RATINGS), and in an inverting topology the part's own GND
    sits at VOUT, so it sees VIN + |VOUT| = 15.3 V nominal and 16.5 V worst
    case -- inside the operating range with margin, which the ADP5074 would
    not have been.

    Current: the datasheet's own TA09a typical application is a **700 kHz,
    -5 V dual-inductor inverting converter accepting 3 V to 16 V in**, rated
    "0.9A (VIN = 3.3V), 1.5A (VIN = 12V), 1.6A (VIN = 16V)" (page 32). This
    rail needs 800 mA budgeted (544 mA of declared load, 500 of it the J10
    expansion connector's published limit), from 12 V. That is the same
    circuit at a third of its stated output current, with only R(FB) changed.

    Pins from PIN FUNCTIONS, page 7, which gives DFN/MSOP numbers as
    "(Pin n/Pin m)" -- the second is used here. Pin 17 is the exposed pad and
    is GND, "MUST BE SOLDERED TO PCB" (page 2). The footprint's exposed pad and
    body were checked against the package drawing on page 33 rather than
    recognised by name: LTC DWG 05-08-1667 Rev F gives EP 1.651 x 2.845 mm,
    body 3.00 x 4.039 mm, 0.50 mm BSC pitch, which is exactly what
    `MSOP-16-1EP_3x4.039mm_P0.5mm_EP1.651x2.845mm` is drawn to.

    SW1 and SW2 are PASSIVE for the same reason as the LT8645S's SW: they are
    NPN collectors tied to an inductor, and typing them as outputs makes ERC
    read a switching node as a driver fighting whatever else is on it.
    """
    sig = [("FB", P.INPUT), ("VC", P.PASSIVE), ("GATE", P.OUTPUT),
           ("FAULT", P.OPEN_COLLECTOR), ("VIN", P.POWER_IN),
           ("SW1", P.PASSIVE), ("SW1", P.PASSIVE), ("SW1", P.PASSIVE),
           ("SW2", P.PASSIVE), ("SW2", P.PASSIVE), ("SW2", P.PASSIVE),
           ("CLKOUT", P.OUTPUT), ("SHDN", P.INPUT), ("RT", P.PASSIVE),
           ("SS", P.PASSIVE), ("SYNC", P.INPUT),
           ("GND", P.POWER_IN)]                      # 17 = exposed pad
    return _native(
        "inverting_lt3581", "LT3581EMSE#PBF", "Analog Devices",
        "3.3A Boost/Inverting DC/DC Converter with Fault Protection, "
        "MSOP-16E",
        sig,
        footprint="Package_SO:MSOP-16-1EP_3x4.039mm_P0.5mm_EP1.651x2.845mm",
        attributes={
            "provisional_pins": False,
            "pin_source": "datasheet:references/LT3581.pdf PIN FUNCTIONS "
                          "page 7 (MSOP column); package drawing page 33",
            "vin_max_v": 22.0,          # operating; 40 V absolute maximum
            "iout_max_a": 1.5,          # TA09a at VIN = 12 V, inverting
            "topology": "dual-inductor inverting",
            "negative_output": True,
        },
    )


def schottky_ssb44() -> Part:
    """SSB44: 40 V, 4 A Schottky rectifier, DO-214AA (SMB).

    Named by the LT3581 datasheet's own -5 V inverting typical application --
    "D1: VISHAY SSB44" (page 32) -- so it is entered as the part the reference
    circuit specifies rather than as a generic diode the BOM would have to
    flag as a placeholder.

    40 V reverse against a switch node that swings VIN + |VOUT| = 15.3 V, and
    4 A average against a peak inductor current near 1.3 A at this rail's
    800 mA. Vishay gives the package as DO-214AA (SMB), 2 pins, VF 490 mV max.

    Pin numbering is KiCad's, read from `Device.kicad_sym`'s own `D_Schottky`
    rather than assumed: **pin 1 is K, pin 2 is A**. Getting this backwards
    reverses the diode in a switching loop, which no rule on this board would
    catch -- `Diode_SMD:D_SMB` has pads "1" and "2" and no opinion about
    which is the band.
    """
    sig = [("K", P.PASSIVE), ("A", P.PASSIVE)]
    return _native(
        "schottky_ssb44", "SSB44-E3/52T", "Vishay",
        "40V 4A Schottky rectifier, DO-214AA (SMB)",
        sig,
        footprint="Diode_SMD:D_SMB",
        attributes={
            "provisional_pins": False,
            "pin_source": "kicad-symbol:Device.kicad_sym D_Schottky "
                          "(pin 1 K, pin 2 A)",
            "vr_max_v": 40.0, "if_avg_a": 4.0, "vf_max_v": 0.49,
        },
    )


def usb_phy_usb3320c() -> Part:
    """Microchip USB3320C-EZK: Hi-Speed USB 2.0 ULPI transceiver, QFN-32 5x5.

    Replaces the STULPI01A on the ALPHA15 (D-083): that part is a uTFBGA-36
    at 0.5 mm pitch whose interior balls cannot be escaped on a through-via
    fabrication tier -- seven of U15's nets were sealed by geometry on an
    empty board -- and ST's datasheet was never in `references/`. The MSS USB
    controller speaks ULPI, so the replacement has to be a ULPI PHY, and a
    32-lead QFN has every terminal on the perimeter.

    **Pins are transcribed from Table 2-1 "USB3320 Pin Description" of
    `references/USB3320C.pdf` (DS00001792F, 2023, pages 6-8)** into
    `vendor/pinouts/usb_phy_usb3320c.csv`, which `pinouts.apply()` loads over
    this list. Names are as printed on the pin-location drawing (Figure 2-1):
    `DATA0`, `REFSEL0`; the table's `N/C` is entered as `NC`. Pin 33 is the
    "GND FLAG" row of the table, the exposed pad, and KiCad's `-1EP`
    footprints number it 33.

    Package: Figure 9-1, Microchip drawing 32QFN-3304-5x5B Rev H, JEDEC
    MO-220 (pages 64-65). Body D/E 5.00 nom (4.90-5.10), exposed pad D2/E2
    3.20/3.30/3.40, lead b 0.25 nom, pitch e 0.50 BSC; the land pattern on
    sheet 2 gives D2'/E2' 3.10-3.30 and pad width X 0.24-0.28. KiCad's
    `QFN-32-1EP_5x5mm_P0.5mm_EP3.3x3.3mm` has 33 pads, a 3.3 mm heatsink pad
    and 0.25 mm perimeter pads -- the drawing's nominals, not the 3.1 or 3.45
    variants either side of it. The KiCad footprint's own `descr` cites a
    Microchip 32-QFN drawing. Checked for an exact index hit, not resolved.

    Supplies, Table 3-2 recommended operating conditions (page 9): VBAT
    3.1-5.5 V (regulator input), VDD33 3.0-3.6 V, VDDIO 1.6-3.6 V (sets ULPI
    VOH), VDD18 1.6-2.0 V. Currents are Table 4-1 HS-operation figures
    (page 10): I33 11.1 mA, I18 29.4 mA, IIO 5.9 mA; "the current for 3.3V
    circuits is sourced at the VBAT pin, except when using an external 3.3V
    supply as shown in Figure 5-7". Section 5.5.3: VDD18 must be up before
    VDDIO unless the two are tied together.

    VDD33 is the integrated LDO's output (pin 20, "3.3V Regulator Output")
    and is typed POWER_IN here on purpose: Section 5.5.1 / Figure 5-7 powers
    the part from an external 3.3 V rail by tying VBAT and VDD33 together,
    which is the ALPHA15 configuration; as a POWER_OUT it would fight the rail
    regulator in ERC. The 2.2 uF (<1 ohm ESR) bypass on VDD33 is required in
    either configuration (pin 20 description; Table 4-9).

    Facts that must reach the design, all from the pin table unless noted:
    RBIAS needs 8.06 k (+/-1%) to ground, close to the part (pin 24); each
    VDD18 pad and VDDIO 0.1 uF to ground (pins 28, 30, 32); XO "should be
    floated" when REFCLK is driven by an external clock (pin 25); RESETB has
    no pull-down and "the Link must drive the RESETB pin ... at all times or
    connect the RESETB pin to VDDIO" (Section 5.5.2); CPEN is the external
    VBUS switch enable, low on POR (pin 17); VBUS must go through RVBUS --
    10 k device-only, 1 k OTG, 10 k host (Table 5-7); ID "can be connected to
    VDD33" if unused (pin 23). Clock: in ULPI Output Clock Mode the PHY makes
    the 60 MHz ULPI clock on CLKOUT from a REFCLK whose frequency REFSEL[2:0]
    selects per Table 5-10 -- 111 = 24 MHz, 110 = 26 MHz, 010 = 12 MHz, 011 =
    27 MHz, 000 = 52 MHz, 001 = 38.4 MHz, 100 = 13 MHz, 101 = 19.2 MHz. In
    ULPI Input Clock Mode the Link drives 60 MHz into REFCLK, CLKOUT is tied
    to VDDIO and all three REFSEL pins go to VDDIO (Section 5.4.1.1). Digital
    input thresholds are ratiometric -- VIH 0.68 x VDDIO, VIL 0.4 x VDDIO
    (Table 4-4) -- so there is no fixed `input_levels` entry; REFCLK's VIH is
    0.68 x VDD18.
    """
    sig = [("CLKOUT", P.OUTPUT), ("NXT", P.OUTPUT),                 # 1, 2
           ("DATA0", P.BIDIR), ("DATA1", P.BIDIR), ("DATA2", P.BIDIR),
           ("DATA3", P.BIDIR), ("DATA4", P.BIDIR),                  # 3-7
           ("REFSEL0", P.INPUT),                                    # 8
           ("DATA5", P.BIDIR), ("DATA6", P.BIDIR),                  # 9, 10
           ("REFSEL1", P.INPUT), ("NC", P.NC),                      # 11, 12
           ("DATA7", P.BIDIR), ("REFSEL2", P.INPUT),                # 13, 14
           ("SPK_L", P.BIDIR), ("SPK_R", P.BIDIR),                  # 15, 16
           ("CPEN", P.OUTPUT), ("DP", P.BIDIR), ("DM", P.BIDIR),    # 17-19
           ("VDD33", P.POWER_IN), ("VBAT", P.POWER_IN),             # 20, 21
           ("VBUS", P.BIDIR), ("ID", P.INPUT), ("RBIAS", P.PASSIVE),  # 22-24
           ("XO", P.OUTPUT), ("REFCLK", P.INPUT), ("RESETB", P.INPUT),  # 25-27
           ("VDD18", P.POWER_IN), ("STP", P.INPUT),                 # 28, 29
           ("VDD18", P.POWER_IN), ("DIR", P.OUTPUT),                # 30, 31
           ("VDDIO", P.POWER_IN),                                   # 32
           ("GND", P.POWER_IN)]                                     # 33 = FLAG
    return _native(
        "usb_phy_usb3320c", "USB3320C-EZK", "Microchip",
        "Hi-Speed USB 2.0 ULPI transceiver (PHY) with integrated 3.3 V LDO, "
        "QFN-32 5x5 mm",
        sig,
        footprint="Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.3x3.3mm",
        rails={
            "VBAT": dict(nominal=3.3, min=3.1, max=5.5, current_ma=11.1,
                         description=("Regulator input; tied to VDD33 when "
                                      "run from an external 3.3 V rail "
                                      "(Figure 5-7)")),
            "VDD33": dict(nominal=3.3, min=3.0, max=3.6, current_ma=0,
                          description=("3.3 V analog/USB supply; the "
                                       "integrated LDO output, fed "
                                       "externally in the Figure 5-7 "
                                       "configuration; 2.2 uF <1 ohm ESR "
                                       "bypass required")),
            "VDD18": dict(nominal=1.8, min=1.6, max=2.0, current_ma=29.4,
                          description=("1.8 V core supply, external; 0.1 uF "
                                       "at each of pins 28 and 30")),
            "VDDIO": dict(nominal=1.8, min=1.6, max=3.6, current_ma=5.9,
                          description=("ULPI I/O supply, 1.8-3.3 V; sets "
                                       "VOH of the ULPI signals; must not "
                                       "come up before VDD18")),
        },
        attributes={
            "datasheet": "references/USB3320C.pdf",
            "datasheet_document": "DS00001792F (2023)",
            "package_drawing": "32QFN-3304-5x5B Rev H, JEDEC MO-220 "
                               "(Figure 9-1, pages 64-65)",
            "interface": "ulpi",
            "rbias_ohm": 8060,
            "refclk_output_mode_hz": (52e6, 38.4e6, 12e6, 27e6, 13e6,
                                      19.2e6, 26e6, 24e6),
            "refsel_for_24mhz": "111",
            "vdd33_bypass_uf": 2.2, "vdd18_bypass_uf": 0.1,
            "vddio_bypass_uf": 0.1,
            "rvbus_ohm": {"device": 10e3, "otg": 1e3, "host": 10e3},
        },
    )


def _efuse_tps2595(key, mpn, clamp_v, desc_extra) -> Part:
    """One TPS2595 variant.  Shared because the pinout is identical.

    The family differs only in overvoltage clamp, thermal-shutdown behaviour
    and enable polarity -- see the Device Comparison Table in
    `references/TPS2595.pdf`.  Auto-retry variants are chosen for the expansion
    rails: a user-accessible connector should recover when the fault clears
    rather than needing a power cycle.

    This is **not** a regulator, and that is the point.  `VDD_3V3_EXP` is
    3.3 V from 3.3 V and `VDD_5V0_EXP` is 5 V from 5 V; both were carrying an
    ADP7118 LDO, which cannot regulate at zero dropout and was rated 200 mA
    against 1000 and 1300 mA. What the expansion connector actually needs is
    current limiting and protection.
    """
    sig = [("dVdt", P.PASSIVE), ("EN/UVLO", P.INPUT),
           ("IN", P.POWER_IN), ("IN", P.POWER_IN), ("OUT", P.POWER_OUT),
           ("FLT", P.OPEN_COLLECTOR), ("ILM", P.PASSIVE),
           ("GND", P.POWER_IN), ("GND", P.POWER_IN)]   # 9 = exposed pad
    return _native(
        key, mpn, "Texas Instruments",
        "2.7V-18V, 4A eFuse with adjustable current limit, %s. %s"
        % (clamp_v, desc_extra),
        sig,
        # Package_SON, not Package_DFN_QFN. Written from memory the first
        # time and wrong, and the resolver did not report it -- see the note
        # in `library.footprints._features`.
        footprint="Package_SON:"
                  "Texas_DSG0008A_WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm",
        attributes={
            "provisional_pins": False,
            "pin_source": "datasheet:references/TPS2595.pdf Pin Functions",
            "iout_max_a": 4.0, "topology": "efuse",
        },
    )


def efuse_tps259521() -> Part:
    return _efuse_tps2595("efuse_tps259521", "TPS259521DSG",
                          "3.8 V output clamp",
                          "auto-retry, active-high enable; for the 3.3 V "
                          "expansion rail")


def efuse_tps259531() -> Part:
    return _efuse_tps2595("efuse_tps259531", "TPS259531DSG",
                          "5.7 V output clamp",
                          "auto-retry, active-high enable; for the 5 V "
                          "expansion rail")


def pf_system_controller_spi() -> Part:
    """SPI-NOR holding the PolarFire SoC boot images (HSS + Linux payload)."""
    p = _kicad("Memory_Flash", "W25Q128JVS", key="spi_flash_w25q128")
    p.description = ("128 Mbit SPI-NOR; PolarFire SoC system controller boot "
                     "flash for the Hart Software Services payload")
    return p


# --------------------------------------------------------------------------
# Generic passives, connectors and mechanical
# --------------------------------------------------------------------------

def _passive(key, mpn, desc, pin_names, footprint="",
             passive_class="") -> Part:
    """A generic two-terminal part shared by every placement of its kind.

    ``mpn`` here is a *class* name -- "RES", "CAP" -- not an ordering code, and
    it is flagged as such.  What you order is decided per placement by the
    value and the footprint, so it is resolved on the instance
    (``bdgen.library.passives``) rather than held here where all 175 100 nF
    capacitors would have to share one answer.  ``passive_class`` is what tells
    the resolver which selector to run.
    """
    attrs = {"provisional_pins": False, "passive": True,
             "pin_source": "generic two-terminal",
             "mpn_placeholder": True,
             "mpn_source": "placeholder: generic %s, no ordering code"
                           % (passive_class or "passive")}
    if passive_class:
        attrs["passive_class"] = passive_class
    return Part(
        key=key, mpn=mpn, description=desc, footprint=footprint,
        pins=[Pin(str(i), n, P.PASSIVE) for i, n in enumerate(pin_names, 1)],
        attributes=attrs,
    )


def register(lib) -> None:
    # -- signal chain ----------------------------------------------------
    lib.add(ltc2387_18())
    lib.add(ad9747())
    lib.add(lmk04906())
    lib.add(ad5686())
    lib.add(mcp16502())
    lib.add(buck_lt8645s())
    lib.add(buck_lt8610ac())
    lib.add(inverting_lt3581())
    lib.add(schottky_ssb44())
    lib.add(usb_phy_usb3320c())
    lib.add(efuse_tps259521())
    lib.add(efuse_tps259531())
    lib.add(vsc8552())
    lib.add(dp83867())
    lib.add(ad9783())

    # -- parts with real KiCad pin data ----------------------------------
    grounded = [
        ("Memory_RAM", "MT40A512M16JY", "ddr4_mt40a512m16"),
        ("Interface_Ethernet", "KSZ9031RNXCA", "phy_ksz9031"),
        ("Sensor_Temperature", "TMP116xxDRV", "tmp116"),
        ("Sensor_Energy", "INA219AxD", "ina219"),
        ("Memory_EEPROM", "24LC64", "eeprom_24lc64"),
        ("Memory_Flash", "W25Q128JVS", "spi_flash_w25q128"),
        ("Regulator_Linear", "LT3045xDD", "ldo_lt3045"),
        ("Regulator_Linear", "ADP7118ACPZN", "ldo_adp7118"),
        ("Connector", "Micro_SD_Card_Det1", "conn_microsd"),
        # A jack with a *mounting pin*, not a switch: the CUI PJ-063AH the
        # ALPHA15 spec points at has two terminals plus a shield tab, and the
        # installed footprint has pads 1/2/MP and no pad 3.  Carrying the
        # 3-pin Barrel_Jack_Switch symbol over it leaves pin 3 with no pad.
        ("Connector", "Barrel_Jack_MountingPin", "conn_dc_jack"),
        ("Connector", "RJ45", "conn_rj45"),
        ("Connector", "Conn_Coaxial", "conn_sma"),
        ("Connector", "USB_A", "conn_usb_a"),
        ("Connector", "USB_B_Micro", "conn_usb_micro_b"),
        ("Interface_USB", "STULPI01A", "usb_phy_stulpi01a"),
        ("Interface_USB", "FT230XS", "usb_uart_ft230x"),
        ("Analog_Switch", "ADG419BR", "analog_switch_adg419"),
        ("Logic_LevelTranslator", "SN74AVC8T245PW", "xlat_8bit"),
        ("Logic_LevelTranslator", "TXS02612RTW", "xlat_sdio"),
        ("Transistor_FET", "DMG2301L", "pfet_load_switch"),
        # -- precision reference chain ------------------------------------
        ("Reference_Voltage", "ADR4540", "vref_adr4540"),
        ("Amplifier_Operational", "OPA188xxD", "opamp_opa188"),
        # -- RF analogue front end -----------------------------------------
        # The two amplifiers the ALPHA15 front-end drawings show as bare
        # triangles.  Koheron publishes the *topology* and no part numbers, so
        # these are a bdgen selection and DECISIONS D-018 says why.  They are
        # stock KiCad symbols on purpose: an amplifier whose pin numbers were
        # invented would put the feedback network on the wrong pad, and the
        # ADA4817's separate FB pin is exactly the sort of detail a
        # hand-written five-pin op-amp model loses.
        ("Amplifier_Operational", "ADA4817-1ACP", "opamp_ada4817"),
        ("Amplifier_Difference", "ADA4940-1xCP", "diffamp_ada4940"),
        # -- ESD protection ------------------------------------------------
        ("Power_Protection", "USBLC6-2SC6", "esd_usb_usblc6"),
        ("Power_Protection", "SP7538P", "esd_array_8ch"),
    ]
    #: stock symbols that ship without a footprint field
    footprint_for = {
        "conn_microsd": "Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5",
        # The ALPHA15 user guide specifies "a jack with 1.95 mm center pin and
        # 6 mm outer diameter".  No installed KiCad footprint is a 6 mm-class
        # jack at all -- every one is 3.9 mm or 5.5 mm -- so this is the
        # nearest real part: CUI/Same Sky PJ-063AH, 2.0 mm centre pin, 6.5 mm
        # insertion-port outer diameter, 24 V / 8 A, right-angle through-hole,
        # shielded.  See DECISIONS D-016; it is a substitution, not a match.
        "conn_dc_jack": "Connector_BarrelJack:BarrelJack_CUI_PJ-063AH_Horizontal",
        "conn_rj45": "Connector_RJ:RJ45_Amphenol_54602-x08_Horizontal",
        # End-launch, not vertical. The RF ports on this board mount on
        # the board edge with the signal pin landing on a top-layer trace
        # and the body clamping the edge. A vertical through-board SMA
        # puts the launch in the middle of the copper and forces a via at
        # the highest-frequency point on the board. Pad 1 of an end-launch
        # footprint sits at the footprint origin, which is where the
        # outline passes -- see EdgeGroup(flush=True).
        "conn_sma":
            "Connector_Coaxial:SMA_Samtec_SMA-J-P-H-ST-EM1_EdgeMount",
        "eeprom_24lc64": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        "pfet_load_switch": "Package_TO_SOT_SMD:SOT-23_Handsoldering",
        "conn_usb_a": "Connector_USB:USB_A_Molex_67643_Horizontal",
        "conn_usb_micro_b": "Connector_USB:USB_Micro-B_Molex-105017-0001",
    }
    #: Real ordering code and role, where the stock symbol carries a generic
    #: or family name.  A BOM line has to name a part someone can buy, and a
    #: grade suffix is not decoration -- ADR4540A is 4 ppm/degC and misses the
    #: ALPHA15's 3 ppm/degC reference specification; ADR4540B is 2 ppm/degC.
    catalogue = {
        "vref_adr4540": (
            "ADR4540BRZ",
            "4.096 V ultralow-noise precision reference, 2 ppm/degC max, "
            "+-0.02% initial accuracy, 10 mA out, 8-lead SOIC"),
        "opamp_opa188": (
            "OPA188AID",
            "Zero-drift precision op-amp, 0.03 uV/degC offset drift, "
            "used as the 2.5 V reference-divider buffer"),
        "opamp_ada4817": (
            "ADA4817-1ACPZ-R7",
            "Low noise 1 GHz FastFET op-amp, 2 pA input bias, 19 mA "
            "quiescent, 5-10 V supply; the RF DAC output buffer and the ADC "
            "front-end buffer"),
        "diffamp_ada4940": (
            "ADA4940-1ACPZ-R7",
            "Ultralow-power fully differential ADC driver, 1.25 mA "
            "quiescent, 3-7 V supply, power-down pin; single-ended to "
            "differential driver for the LTC2387-18"),
        "usb_uart_ft230x": (
            "FT230XS-R",
            "USB 2.0 full-speed to basic UART bridge; VCC 2.97-5.5 V, "
            "VCCIO 1.62-3.63 V, internal 12 MHz clock, SSOP-16"),
        "xlat_sdio": (
            "TXS02612RTWR",
            "SDIO port expander with bidirectional voltage-level translation "
            "and auto-direction sensing on CMD/DAT, WQFN-24"),
        "esd_usb_usblc6": (
            "USBLC6-2SC6",
            "Dual-line + VBUS ESD protection for USB 2.0, "
            "IEC 61000-4-2 level 4, SOT-23-6"),
        "esd_array_8ch": (
            "SP7538PUTG",
            "8-channel ultra-low-capacitance TVS diode array, 5 V standoff, "
            "IEC 61000-4-2 +-8 kV contact, UDFN-9"),
        "conn_dc_jack": (
            "PJ-063AH",
            "DC power jack, 2.0 mm centre pin / 6.5 mm outer diameter, "
            "24 V 8 A, right-angle through-hole, shielded"),
        "conn_usb_micro_b": (
            "Molex 105017-0001",
            "Micro USB 2.0 type B receptacle, right-angle SMD, "
            "debug console port"),
    }
    #: Datasheet figures a rule or a test needs to reason about.  A part number
    #: is not a specification: what makes the ADR4540B the right part here is
    #: its 2 ppm/degC, and that has to be somewhere a check can read it.
    datasheet_attrs = {
        "vref_adr4540": {
            "output_v": 4.096, "tempco_ppm_per_c": 2.0,
            "initial_accuracy_pct": 0.02, "iout_max_ma": 10.0,
            "iq_max_ua": 950.0, "dropout_mv": 300.0,
            "vin_range_v": (4.2, 15.0), "grade": "B",
            "datasheet": "https://www.analog.com/en/products/adr4540.html"},
        "opamp_opa188": {
            "offset_drift_uv_per_c": 0.03, "offset_uv": 6.0,
            "zero_drift": True, "vs_range_v": (4.0, 36.0),
            "datasheet": "https://www.ti.com/lit/ds/symlink/opa188.pdf"},
        # Every number here is load-bearing somewhere in the front-end
        # arithmetic in examples/alpha15/alpha15_polarfire.py, so it lives where a
        # check can read it rather than only in a comment.  The two that
        # decide the topology outright are `vs_total_range_v` and
        # `input_cm_headroom_v`: the ADA4817's input common mode reaches only
        # to +VS - 2.7 V, and its total supply may not exceed 10 V, so no
        # supply pair exists on which it can accept the ALPHA15's +-4 V input
        # range at unity gain.  That is why the range attenuator is in front
        # of the buffer and not in its feedback network -- see D-018.
        "opamp_ada4817": {
            "gbw_mhz": 1050.0, "iq_typ_ma": 19.0, "iq_max_ma": 22.0,
            "vs_total_range_v": (5.0, 10.0),
            "input_bias_pa": 2.0, "input_c_pf": 1.3,
            "en_nv_rt_hz": 4.0,
            # input common mode runs from -VS to (+VS - 2.7 V)
            "input_cm_headroom_v": 2.7,
            "fet_input": True, "has_feedback_pin": True,
            "epad": "floating internally; tie to GND or -VS",
            "datasheet": ("https://www.analog.com/media/en/"
                          "technical-documentation/data-sheets/"
                          "ADA4817-1_4817-2.pdf")},
        "diffamp_ada4940": {
            "bw_mhz": 260.0, "iq_typ_ma": 1.25, "iq_max_ma": 1.6,
            "vs_total_range_v": (3.0, 7.0),
            "en_nv_rt_hz": 3.9,
            # output swing, each side, referred to the supply rails
            "output_headroom_v": 0.27,
            "differential_out": True, "has_disable": True,
            "target_resolution_bits": 18,
            "datasheet": ("https://www.analog.com/media/en/"
                          "technical-documentation/data-sheets/"
                          "ADA4940-1_4940-2.pdf")},
        "usb_uart_ft230x": {
            "vcc_range_v": (2.97, 5.5), "vccio_range_v": (1.62, 3.63),
            "icc_max_ma": 8.3, "internal_clock_mhz": 12.0,
            "usb_speed": "full",
            "datasheet": "FTDI FT_000566 (DS_FT230X) rev 1.4"},
        "xlat_sdio": {
            "auto_direction": True, "card_ports": 2,
            "vcc_range_v": (1.65, 3.6),
            "datasheet": "https://www.ti.com/lit/ds/symlink/txs02612.pdf"},
        "esd_usb_usblc6": {
            "channels": 2, "vbus_channel": True, "standoff_v": 5.25,
            "iec61000_4_2_contact_kv": 8.0},
        "esd_array_8ch": {
            "channels": 8, "standoff_v": 5.0, "capacitance_pf": 0.5,
            "iec61000_4_2_contact_kv": 8.0},
        "conn_dc_jack": {
            "centre_pin_mm": 2.0, "outer_diameter_mm": 6.5,
            "rated_v": 24.0, "rated_a": 8.0, "shielded": True,
            # what the ALPHA15 user guide actually specifies, kept beside the
            # substituted part so the gap is visible in the part model too
            "specified_centre_pin_mm": 1.95,
            "specified_outer_diameter_mm": 6.0,
            "substitution_note": (
                "no installed KiCad footprint is a 6 mm-class jack; "
                "see examples/alpha15/DECISIONS.md D-016")},
    }
    for libname, sym, key in grounded:
        try:
            part = _kicad(libname, sym, key=key)
        except (FileNotFoundError, KeyError, ValueError):
            # Symbol naming drifts between KiCad releases; a missing stock
            # symbol must not take the whole library down.
            continue
        if not part.footprint and key in footprint_for:
            part.footprint = footprint_for[key]
        if key in catalogue:
            part.mpn, part.description = catalogue[key]
            part.attributes["mpn_source"] = (
                "catalogue: ordering code selected for this role, see the "
                "`catalogue` table in bdgen/library/discretes.py")
        else:
            # No override means the "MPN" is whatever the stock symbol's Value
            # field said, which is a symbol name and not an ordering code --
            # "RJ45", "USB_A", or a graded part with the grade still masked
            # out ("TMP116xxDRV", "LT3045xDD").  Leaving mpn_source unset is
            # what makes bom.orderable report them.
            part.attributes["mpn_placeholder"] = True
        part.attributes.update(datasheet_attrs.get(key, {}))
        lib.add(part)

    # -- passives and mechanical -----------------------------------------
    lib.add(_passive("R", "RES", "Chip resistor", ["1", "2"],
                     "Resistor_SMD:R_0402_1005Metric",
                     passive_class="resistor"))
    lib.add(_passive("C", "CAP", "Chip capacitor", ["1", "2"],
                     "Capacitor_SMD:C_0402_1005Metric",
                     passive_class="capacitor"))
    lib.add(_passive("L", "IND", "Chip inductor", ["1", "2"],
                     "Inductor_SMD:L_0603_1608Metric",
                     passive_class="inductor"))
    lib.add(_passive("FB", "FERRITE", "Ferrite bead", ["1", "2"],
                     "Resistor_SMD:R_0603_1608Metric",
                     passive_class="ferrite"))
    # The ABLNO-V is a *named part*, so it gets its own entry rather than
    # sharing the generic XTAL. Two separate defects on this board came from it
    # sharing one:
    #
    #   * the footprint was Fordahl DFAS3, 10.10 x 9.12 mm courtyard, against
    #     the ABLNO's real 9.2 x 14.8 mm body -- half the area, so the placer
    #     packed the clock block into space the part does not fit in;
    #   * pins 1 and 2 were GND and VC, and on the ABLNO they are VC and GND.
    #     That put the tuning voltage on the ground pad and the ground rail on
    #     the frequency-control input: a dead clock, and the DAC output shorted
    #     to ground through the oscillator.
    #
    # Neither was caught by a rule that checks provenance or existence, because
    # both the footprint and the pins existed and were sourced. Only
    # correspondence catches them, which is what layout.footprint_package now
    # checks and what this entry records.
    #
    # Pins are from the datasheet pad drawing, sheet 4: pad 1 bottom-left with
    # the mark at top-left, numbering counter-clockwise.
    lib.add(Part(
        key="XTAL_VCXO", mpn="ABLNO-V-100.000MHZ-T2",
        manufacturer="Abracon",
        description="100 MHz VCXO, LVCMOS, 9.2 x 14.8 x 5.5 mm, +-28 ppm",
        footprint="Oscillator:Oscillator_SMD_Abracon_ABLNO",
        pins=[Pin("1", "VC", P.INPUT),
              Pin("2", "GND", P.POWER_IN, supply="GND"),
              Pin("3", "OUT", P.OUTPUT),
              Pin("4", "VDD", P.POWER_IN, supply="VDD")],
        attributes={"provisional_pins": False,
                    "pin_source": "datasheet ABLNO rev, pad drawing sheet 4",
                    "mpn_source": ("datasheet: ABLNO ordering code, "
                                   "V variant, 100.000 MHz, T2 tape"),
                    "package_mm": "9.2 x 14.8 x 5.5",
                    "supply_v": "3.135/3.300/3.465",
                    "supply_ma": 35,
                    "phase_noise_dbc_10k": -162,
                    "jitter_fs_rms": 50,
                    "stability_ppm": 28,
                    "pull_range_ppm": 28,
                    "datasheet": "https://abracon.com/Precisiontiming/ABLNO.pdf"}))
    lib.add(Part(
        key="XTAL", mpn="TCXO",
        description="4-pin SMD oscillator / TCVCXO",
        footprint="Oscillator:Oscillator_SMD_Fordahl_DFAS3-4Pin_9.1x7.2mm",
        pins=[Pin("1", "GND", P.POWER_IN, supply="GND"),
              Pin("2", "VC", P.INPUT),
              Pin("3", "OUT", P.OUTPUT),
              Pin("4", "VDD", P.POWER_IN, supply="VDD")],
        attributes={"provisional_pins": False,
                    "pin_source": "datasheet: Abracon ABLNO 4-pin convention",
                    # "TCXO" is a component class, not something anyone
                    # stocks.  Y2 and Y4 are the 25 MHz PHY reference and the
                    # 24 MHz USB reference and they still need choosing.
                    "mpn_placeholder": True,
                    "datasheet": "https://abracon.com/Precisiontiming/ABLNO.pdf"}))
    # SiT9365AI-2B2-25E125.000000T decodes as: A revision, I industrial
    # (-40..85 C), 2 LVDS, B 3.2 x 2.5 mm, 2 stability +-25 ppm, 25 supply
    # 2.5 V, E output-enable feature pin, 125 MHz, T tape and reel.
    _sit = _native(
        "XTAL_LVDS", "SiT9365AI-2B2-25E125.000000T", "SiTime",
        "125 MHz ultra-low-jitter LVDS differential oscillator, 3.2 x 2.5 mm",
        [("PLACEHOLDER", P.PASSIVE)],
        footprint="Oscillator:Oscillator_SMD_SiTime_SiT9121-6Pin_3.2x2.5mm",
        rails={"VDD": dict(nominal=2.5, min=2.25, max=2.75, current_ma=40,
                           description="oscillator supply, 2.5 V +-10%")},
        attributes={"differential": True, "frequency_mhz": 125.0,
                    "signalling": "lvds",
                    "stability_ppm": 25,
                    "decoupling_note": ("0.1 uF required; an additional 10 uF "
                                        "is required for best phase jitter"),
                    "datasheet": "https://www.sitime.com/datasheet/SiT9365"})
    lib.add(_sit)
    lib.add(_passive("XTAL_UNUSED", "TCXO", "unused",
                     ["GND", "VC", "OUT", "VDD"],
                     "Oscillator:Oscillator_SMD_Abracon_ABLNO-4Pin_9.1x7.0mm"))

    # The real expansion connector is a *card edge*, not a header. The board's
    # own copper is the connector: 29 gold fingers on the component face and 29
    # on the solder face, at the board edge, with the mating socket carried on
    # the daughter card. Measured off the assembly render in
    # `references/P+R references/koheron_ALPHA15_V1_REV1.pdf`: 29 fingers,
    # 2.510 mm pitch over 28 gaps (so 2.54 mm nominal), 71.48 mm of contacts
    # against 71.12 mm ideal, each finger 0.82 x 4.80 mm and flush with the
    # outline.
    #
    # This matters beyond the part number. A vertical header consumes courtyard
    # on the top face and its pins are drills; a card edge consumes *no* board
    # area behind the fingers, has no drills, takes no paste, and constrains the
    # outline instead -- the edge must be chamfered and plated. Modelling it as
    # a header therefore got three things wrong at once: it reserved area that
    # is actually free, it put a mechanical body where the daughter card goes,
    # and it never asked for the edge plating the board cannot work without.
    lib.add(Part(
        key="conn_expansion_cardedge_2x29", mpn="ALPHA15-EXP-CARDEDGE",
        description="58-position card edge, 29 x 2 on 2.54 mm, dual sided",
        footprint="bdgen_local:Card_Edge_2x29_P2.54mm_ALPHA15",
        pins=[Pin(str(i), "P%d" % i, P.PASSIVE) for i in range(1, 59)],
        attributes={"provisional_pins": False, "positions": 58,
                    "pin_source": "connector, positions 1..58",
                    # Not a component: J10 is the board's own gold fingers,
                    # so it is kept off the BOM the same way a fiducial is.
                    # D-035 records the discrepancy this resolves -- the part
                    # appeared in the BOM and could never appear in the
                    # pick-and-place file, which reads to an assembler as a
                    # missing placement rather than as board copper.  What it
                    # actually needs is a fab-drawing note (hard gold plating,
                    # insertion bevel), not a purchase order line.
                    "no_bom": True,
                    "card_edge": True,
                    "pitch_mm": 2.54,
                    "finger_mm": "0.82 x 4.80",
                    "odd_face": "F.Cu", "even_face": "B.Cu",
                    "requires_edge_plating": True,
                    "geometry_source": "measured, koheron_ALPHA15_V1_REV1.pdf"},
    ))

    # Expansion header.  The real ALPHA15 connector is 58 pins in 2 rows of
    # 29 -- read off `references/P+R references/ALPHA15_expansion-connector.png`,
    # which gives the whole pinout position by position.  The 2x30 that used to
    # carry this contract is kept registered because it is the part any older
    # capture refers to, but nothing in this design places it any more.
    for key, mpn, rows in (("conn_expansion_2x29", "FTSH-129-01-L-DV-K", 29),
                           ("conn_expansion_2x30", "FTSH-130-01-L-DV-K", 30),
                           ("conn_header_2x10", "FTSH-110-01-L-DV-K", 10)):
        lib.add(Part(
            key=key, mpn=mpn, manufacturer="Samtec",
            description="2x%d 1.27 mm shrouded header" % rows,
            footprint=("Connector_PinSocket_1.27mm:"
                       "PinSocket_2x%02d_P1.27mm_Vertical" % rows),
            pins=[Pin(str(i), "P%d" % i, P.PASSIVE)
                  for i in range(1, rows * 2 + 1)],
            attributes={"provisional_pins": False, "positions": rows * 2,
                        "pin_source": "connector, positions 1..N",
                        "mpn_source": ("catalogue: Samtec FTSH-1xx-01-L-DV-K "
                                       "ordering code, 2 rows on 1.27 mm")},
        ))
