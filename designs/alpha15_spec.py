"""The Koheron ALPHA15 captured as a device-independent board specification.

Sourced from the ALPHA15 user guide (koheron.com/support/user-guides/alpha15).
The original board is built around a Zynq XC7Z020-2CLG400I; nothing in this file
names that device, so the same spec can be bound to a different one.

Signal chain, as documented:
  * 2 x LTC2387-18, 18-bit 15 Msps, two-lane LVDS output, into PL bank 34
  * 1 x AD9747 dual 16-bit 250 Msps DAC, LVCMOS 3.3 V parallel bus, PL bank 35
  * 1 x LMK04906 dual-PLL clock generator, LVDS clocks to converters and fabric
  * 1 x AD5686 quad 16-bit precision DAC on the configuration SPI bus
  * expansion connector, 58 pins in 2 rows of 29: 5 differential pairs (= 10
    single-ended I/O) at 2.5 V, 8 pairs (= 16 single-ended I/O) at 3.3 V
  * two voltage references, 4.096 V and 2.5 V, low-drift and ratiometric
"""
from __future__ import annotations

from bdgen.model import IOStandard as IO
from bdgen.spec import (BoardSpec, FunctionBlock, PeripheralNeed, RailNeed,
                        SignalGroup)


def _adc_block(index: int) -> FunctionBlock:
    """One LTC2387-18 channel.

    Data leaves the ADC on two LVDS lanes (DA carries odd bits, DB even) plus a
    source-synchronous echoed clock DCO.  CNV and CLK arrive from the clock
    generator, not the fabric.
    """
    return FunctionBlock(
        name="rf_adc%d" % index,
        description="LTC2387-18 18-bit 15 Msps acquisition channel %d" % index,
        parts=["ltc2387_18", "conn_sma"],
        signal_groups=[
            SignalGroup(
                name="rf_adc%d_data" % index,
                signals=["RF_ADC%d_DA" % index, "RF_ADC%d_DB" % index,
                         "RF_ADC%d_DCO" % index],
                io_standard=IO.LVDS25, net_class="lvds", differential=True,
                direction="input", bank_affinity="same_bank",
                max_rate_mbps=270, matched_group="adc%d" % index,
                notes="two-lane LVDS output plus echoed data clock"),
            SignalGroup(
                name="rf_adc%d_clk" % index,
                signals=["RF_ADC%d_CLK" % index],
                io_standard=IO.LVDS25, net_class="lvds", differential=True,
                direction="output", bank_affinity="same_bank",
                notes="sampling clock forwarded to the ADC"),
            SignalGroup(
                name="rf_adc%d_ctrl" % index,
                signals=["RF_ADC%d_RANGE_SEL" % index,
                         "RF_ADC%d_2LANES" % index,
                         "RF_ADC%d_TESTPAT" % index,
                         "RF_ADC%d_EN" % index],
                io_standard=IO.LVCMOS25, net_class="default",
                direction="output",
                notes="input range, lane mode, test pattern, enable"),
        ],
        rails=[
            RailNeed("VDD_5V0_ADC", 5.0, 90, "LTC2387 analog supply",
                     noise_sensitive=True),
            RailNeed("VDD_2V5_ADC", 2.5, 50, "LTC2387 LVDS output supply"),
        ],
    )


def alpha15_spec(dac: str = "ad9747", expansion: str = "native") -> BoardSpec:
    """The ALPHA15 contract.

    ``dac``       -- "ad9747" reproduces the original LVCMOS bus; "ad9783"
                     substitutes the LVDS sibling, which doubles the sample
                     rate and frees the bus from needing a 3.3 V bank.
    ``expansion`` -- "native" drives EXP_IOB straight out of a 3.3 V bank;
                     "translated" puts a level translator in the path so the
                     FPGA side can sit at 2.5 V while the connector keeps its
                     published 3.3 V contract.
    """
    blocks = [_adc_block(0), _adc_block(1)]

    # -- RF DAC ----------------------------------------------------------
    if dac == "ad9783":
        blocks.append(FunctionBlock(
            name="rf_dac",
            description=("AD9783 dual 16-bit 500 Msps DAC, LVDS interface -- "
                         "the LVDS sibling of the AD9747"),
            parts=["ad9783", "conn_sma"],
            signal_groups=[
                SignalGroup(
                    name="rf_dac_data",
                    signals=(["RF_DAC_D%d" % i for i in range(16)]
                             + ["RF_DAC_DCI", "RF_DAC_DCO"]),
                    io_standard=IO.LVDS25, net_class="lvds",
                    differential=True, direction="output",
                    bank_affinity="same_bank", max_rate_mbps=500,
                    matched_group="dac",
                    notes=("16 LVDS data pairs plus the DCI/DCO clock pair; "
                           "interleaved single-port at 500 MSPS")),
            ],
            rails=[
                RailNeed("VDD_3V3_DAC", 3.3, 80, "AD9783 AVDD33/DVDD33",
                         noise_sensitive=True),
            ],
        ))
    else:
        blocks.append(FunctionBlock(
            name="rf_dac",
            description="AD9747 dual 16-bit 250 Msps DAC, LVCMOS parallel bus",
            parts=["ad9747", "conn_sma"],
            signal_groups=[
                SignalGroup(
                    name="rf_dac_data",
                    signals=(["RF_DAC_P1D%d" % i for i in range(16)]
                             + ["RF_DAC_P2D%d" % i for i in range(16)]),
                    io_standard=IO.LVCMOS33, net_class="default",
                    direction="output", bank_affinity="same_bank",
                    max_rate_mbps=250, matched_group="dac",
                    level_fixed=True,
                    level_fixed_reason=(
                        "The AD9747 data port has fixed TTL thresholds -- VIH "
                        "2.0 V min, VIL 0.8 V max -- not levels ratiometric "
                        "to its DVDD33 supply. A PolarFire LVCMOS25 output "
                        "guarantees only VDDI - 0.4 V, which at the 2.375 V "
                        "minimum rail is 1.975 V and misses VIH by 25 mV. "
                        "LVCMOS33 clears it by 750 mV, so the bus needs a "
                        "3.3 V bank"),
                    notes=("two 16-bit LVCMOS 3.3 V words, interleaved at "
                           "250 MSPS")),
            ],
            rails=[
                RailNeed("VDD_3V3_DAC", 3.3, 115, "AD9747 AVDD/DVDD/CVDD",
                         noise_sensitive=True),
            ],
        ))

    # -- clock generation -------------------------------------------------
    blocks.append(FunctionBlock(
        name="clocking",
        description=("LMK04906 dual-PLL jitter cleaner locked to an "
                     "ABLNO-V 100 MHz TCVCXO or an external 10 MHz reference"),
        parts=["lmk04906", "XTAL", "conn_sma"],
        signal_groups=[
            SignalGroup(
                name="fpga_clk_in",
                signals=["FPGA_CLK_IN"],
                io_standard=IO.LVDS25, net_class="lvds", differential=True,
                direction="input", notes="fabric reference clock"),
            SignalGroup(
                name="fpga_clk_out",
                signals=["FPGA_CLK_OUT"],
                io_standard=IO.LVCMOS25, net_class="clock",
                direction="output",
                notes="fabric-generated reference back to the PLL"),
            SignalGroup(
                name="clkgen_status",
                signals=["CLKGEN_LD", "CLKGEN_SYNC"],
                io_standard=IO.LVCMOS25, net_class="default"),
        ],
        rails=[
            RailNeed("VDD_3V3_CLK", 3.3, 320, "LMK04906 and TCVCXO",
                     noise_sensitive=True),
        ],
    ))

    # -- configuration SPI ------------------------------------------------
    blocks.append(FunctionBlock(
        name="config_spi",
        description=("Shared SPI bus configuring the RF ADCs, RF DAC, clock "
                     "generator and precision DAC"),
        parts=["ad5686"],
        signal_groups=[
            SignalGroup(
                name="cfg_spi",
                signals=["CFG_SPI_SCK", "CFG_SPI_SDI", "CFG_SPI_SDO",
                         "CFG_SPI_CS_DAC", "CFG_SPI_CS_CLKGEN"],
                io_standard=IO.LVCMOS25, net_class="default",
                bank_affinity="same_bank",
                notes="2.5 V LVCMOS on the original board"),
            SignalGroup(
                name="precision_dac_spi",
                signals=["PDAC_CS", "PDAC_SCK", "PDAC_SDI", "PDAC_LDAC"],
                io_standard=IO.LVCMOS25, net_class="default"),
        ],
        rails=[RailNeed("VDD_2V5_REF", 2.5, 60,
                        "precision DAC and voltage reference",
                        noise_sensitive=True)],
    ))

    # -- expansion --------------------------------------------------------
    # The connector is 58 pins in 2 rows of 29 and its I/O are laid out as
    # differential pairs -- EXP_IOA0_P/EXP_IOA0_N .. EXP_IOB7_P/EXP_IOB7_N in
    # `references/P+R references/ALPHA15_expansion-connector.png`.  The user
    # guide's "10 single ended or 5 differential I/Os EXP_IOAx" is the same
    # ten pins counted two ways, so the groups are declared as 5 and 8 *pairs*
    # rather than 10 and 16 flat signals.  ``pin_count`` is unchanged (10 and
    # 16); what changes is that each pair lands on a true P/N pin pair and
    # carries ``diff_pair``, so the router can length-match it.
    blocks.append(FunctionBlock(
        name="expansion",
        description=("2x29 (58-pin) expansion connector with mixed 2.5 V and "
                     "3.3 V differential-capable I/O"),
        parts=["conn_expansion_2x29"],
        signal_groups=[
            SignalGroup(
                name="exp_ioa",
                signals=["EXP_IOA%d" % i for i in range(5)],
                io_standard=IO.LVCMOS25, net_class="lvds",
                differential=True, bank_affinity="same_bank",
                matched_group="exp_ioa",
                notes=("5 differential pairs = 10 single-ended I/O at 2.5 V; "
                       "the pins are differential-capable either way, so the "
                       "standard is the daughterboard's choice and only the "
                       "pairing is fixed by the pinout")),
            SignalGroup(
                name="exp_iob",
                signals=["EXP_IOB%d" % i for i in range(8)],
                io_standard=(IO.LVCMOS25 if expansion == "translated"
                             else IO.LVCMOS33),
                net_class="lvds",
                differential=True, bank_affinity="same_bank",
                matched_group="exp_iob",
                level_fixed=(expansion != "translated"),
                level_fixed_reason=(
                    "" if expansion == "translated" else
                    "the ALPHA15 expansion connector is a published 3.3 V "
                    "contract; lowering it silently breaks existing "
                    "daughterboards, and a 3.3 V daughterboard driving a "
                    "2.5 V PolarFire input would exceed its 2.625 V limit"),
                notes=("FPGA side of a level translator at 2.5 V; the "
                       "connector stays at 3.3 V"
                       if expansion == "translated"
                       else ("8 differential pairs = 16 single-ended I/O at "
                             "3.3 V; the user guide documents them as 16 "
                             "single-ended lines and the pinout names them "
                             "P/N, so they are paired pins driven "
                             "single-ended"))),
        ],
        rails=[
            RailNeed("VDD_3V3_EXP", 3.3, 800, "expansion connector +3.3 V"),
            RailNeed("VDD_N3V3_EXP", -3.3, 500, "expansion connector -3.3 V"),
            RailNeed("VDD_5V0_EXP", 5.0, 1000,
                     "expansion connector +5 V, shared with USB"),
        ],
    ))

    # -- housekeeping -----------------------------------------------------
    blocks.append(FunctionBlock(
        name="housekeeping",
        description="EEPROM, temperature sensors and rail current monitors",
        parts=["eeprom_24lc64", "tmp116", "ina219"],
        signal_groups=[],
        rails=[],
    ))

    peripherals = [
        PeripheralNeed(
            "eth0", "gigabit_ethernet",
            notes="10/100/1000 Mbps, RJ45 with integrated magnetics",
            providers={
                "zynq7000": "PS ENET0 over MIO, RGMII to an external PHY",
                "polarfire_soc": ("MSS GEM0; either SGMII on bank 5 to a "
                                  "SerDes PHY, or RGMII via MSSIO"),
            }),
        PeripheralNeed(
            "usb0", "usb_host",
            notes="USB 2.0 host, 5 V at up to 1 A",
            providers={
                "zynq7000": "PS USB0 with an external ULPI PHY",
                "polarfire_soc": "MSS USB OTG with an external ULPI PHY",
            }),
        PeripheralNeed(
            "sd0", "sdcard",
            notes=("micro SD on a removable, user-accessible connector, "
                   "reached through a level translator and ESD-protected"),
            providers={
                "zynq7000": "PS SD0 out of the 1.8 V MIO bank",
                "polarfire_soc": ("MSS SDIO on bank 4 -- shares pins with "
                                  "eMMC, only one may be fitted"),
            }),
        PeripheralNeed(
            "uart0", "uart",
            notes=("debug console brought out on a micro USB 2.0 receptacle "
                   "through a USB-UART bridge; power and data ESD-protected"),
            providers={
                # The user guide calls this "the UART0 PS core".  There is no
                # PS on a PolarFire SoC and no peripheral called UART0: the
                # equivalent is MMUART0, one of five multi-mode UARTs in the
                # MSS, and it lands on MSSIO bank 2 at 1.8 V -- which is what
                # sets the USB-UART bridge's VCCIO.
                "zynq7000": "PS UART0 over MIO",
                "polarfire_soc": "MSS MMUART0 on MSSIO bank 2 (1.8 V)"}),
        PeripheralNeed(
            "i2c0", "i2c", notes="internal bus: EEPROM, temp sensors, monitors",
            providers={"zynq7000": "PS I2C0",
                       "polarfire_soc": "MSS I2C0"}),
        PeripheralNeed(
            "i2c1", "i2c", notes="expansion connector bus, 3.3 V level shifted",
            providers={"zynq7000": "PS I2C1",
                       "polarfire_soc": "MSS I2C1"}),
        PeripheralNeed(
            "ddr", "ddr", notes="processor system main memory",
            providers={"zynq7000": "PS DDR3 controller, 512 MB x32",
                       "polarfire_soc": "MSS DDR4 controller, x32"}),
        PeripheralNeed(
            "boot", "boot_flash",
            notes="configuration and/or software boot image",
            providers={"zynq7000": "QSPI NOR holding the FSBL and bitstream",
                       "polarfire_soc": ("fabric is flash-configured on-die; "
                                         "SPI-NOR carries the HSS payload")}),
    ]

    return BoardSpec(
        name="alpha15",
        description=("Koheron ALPHA15: dual 18-bit 15 Msps acquisition board "
                     "with dual 16-bit 250 Msps generation"),
        blocks=blocks,
        peripherals=peripherals,
        input_rails=[RailNeed("VIN_12V", 12.0, 3000,
                              "external 12 V barrel jack, 1-3 A")],
        metadata={
            "variant_dac": dac,
            "variant_expansion": expansion,
            "vendor": "Koheron",
            "reference_device": "XC7Z020-2CLG400I",
            "source": "https://www.koheron.com/support/user-guides/alpha15/",
            "form_factor_mm": [100, 60],
        },
    )
