<!-- doc: title="References" status=draft date=2026-12-01 owner=futureproofbear -->
# References

Every source this design rests on, and what depends on it.

The status table below is **generated** — regenerate with
`bdgen references alpha15_polarfire --update REFERENCES.md`. A provenance list
that drifts from the design is worse than none, because it reads as a
guarantee. A test asserts the two agree.

---

## Supplied under `references/`

Documents provided directly for this project. These take precedence over
anything scraped from the web.

| File | Part | What it settled |
|---|---|---|
| `MPFS095T_FCVG784I/` | MPFS095T-1FCVG784I | **The authoritative ball map** — a vendor-generated KiCad symbol for the exact ordering part number, plus its footprints. Replaced a derivation that turned out to be wrong (see D-007). |
| `PolarFire-SoC-Datasheet-DS00004248.pdf` | PolarFire SoC | Supply rails and tolerances, the VDDAUXx rule, single-ended I/O DC characteristics. |
| `ad5686_5684.pdf` | AD5686 | Rev D Table 7 — the 16-lead TSSOP pinout. Also revealed the design wants the non-`R` variant, since the board supplies the reference externally. |
| `MCP16502-Data-Sheet-DS20006275.pdf` | MCP16502 | Table 3-1 — the 32-lead QFN pinout. Its real pin names bear little resemblance to the placeholder model. |
| `VSC8552-02.pdf` | VSC8552 | Revealed the part is a **256-ball dual-port BGA**, not the 100-pin QFN assumed — disproportionate for a single-port board, and only 27 of its balls extract cleanly. Led to the switch to the DP83867IS (D-008). |

## Reference design

| Document | Used for |
|---|---|
| [Koheron ALPHA15 User Guide](https://www.koheron.com/support/user-guides/alpha15/) | The whole board specification: converter selection, Zynq bank assignments and voltages, expansion connector contract, clocking topology, housekeeping, power rails. Everything in `examples/alpha15/alpha15_spec.py`. |
| [ALPHA15 product page](https://www.koheron.com/fpga/alpha15-18-bit-15-msps-acquisition-board/) | Headline specifications used as the "equal or better" baseline in `bdgen/compare.py`. |

The reference bank plan this yields — 48 pins at 2.5 V in bank 34, 48 at 3.3 V
in bank 35 — reproduces the real board exactly, which is the main evidence the
capture is faithful.

## Target device

| Document | Used for |
|---|---|
| PolarFire SoC Data Sheet DS00004248 *(supplied)* | Rails, the VDDAUXx = VDDIx-or-2.5 V rule, and the VOH/VIH tables behind `bdgen/levels.py`. |
| [Packaging and Pin Descriptions DS60001692E](https://ww1.microchip.com/downloads/aemDocuments/documents/FPGA/ProductDocuments/UserGuides/microchip_polarfire_soc_fpga_packaging_and_pin_descriptions_user_guide_vb.pdf) | **Table 1-1** — which banks each package bonds out, bank kinds and voltages, and the note that 12 bank-9 I/O tie to bank-1 power on FCVG484. Decisions D-001, D-005 and D-007 all turn on it. |
| [Power-Up and Resets User Guide](https://ww1.microchip.com/downloads/en/DeviceDoc/PolarFire_FPGA_and_PolarFire_SoC_FPGA_Power_Up_and_Reset_User_Guide_60001676.pdf) | The VDD → VDD18 → VDD25 order the PMIC enforces. |
| [Product Overview DS60001656](https://ww1.microchip.com/downloads/aemDocuments/documents/FPGA/ProductDocuments/ProductBrief/PolarFire-SoC-Product-Overview-60001656.pdf) | Per-die resources in `MPFS_DICE`, and the DDR data-bus widths behind D-006. |
| [Icicle Kit User Guide](https://www.mouser.com/datasheet/2/268/Microsemi_PolarFire_SoC_FPGA_ICICLE_Kit_User_Guide-1879691.pdf) | Confirmation that GEM reaches a PHY over bank-5 SGMII (D-002). |

## Displaced device

| Document | Used for |
|---|---|
| [XC7Z020-2CLG400I datasheet](https://www.sunnywale.com/uploadfile/2022/0224/XC7Z020-2CLG400I%20datasheet_Awin.pdf) | Zynq-7020 rails and PL bank structure for the reference binding. |
| [XC7Z020 package options](https://pcbsync.com/xilinx-xc7z020-deep-dive/) | CLG400 body size and pitch for the package-area comparison. |

## Pin tables transcribed into `vendor/pinouts/`

| Part | Document |
|---|---|
| LTC2387-18 | [AD 238718fa](https://www.farnell.com/datasheets/1971546.pdf), PIN FUNCTIONS |
| AD9747 | [AD9741/43/45/46/47 Rev 0](https://www.bdtic.com/DataSheet/ADI/AD9741_AD9743_AD9745_AD9746_AD9747.pdf), Pin Function Descriptions |
| AD9783 | [AD9780/81/83 Rev A](https://docs.rs-online.com/2d2f/0900766b80e3aa41.pdf), Table 8 |
| LMK04906 | [TI SNAS589F](https://www.ti.com/lit/ds/symlink/lmk04906.pdf), Pin Functions |
| AD5686 | supplied `ad5686_5684.pdf`, Rev D Table 7 |
| MCP16502 | supplied `MCP16502-Data-Sheet-DS20006275.pdf`, Table 3-1 |
| SiT9365 | [SiTime SiT9365 Rev 1.11](https://www.sitime.com/datasheet/SiT9365), Table 7 and Figure 3 |
| DP83867IS | [TI SNLS504G](https://www.ti.com/lit/ds/symlink/dp83867is.pdf), Table 5-1 and the Power and Ground Pins table |

## Other pin data

| Source | Covers | Trust |
|---|---|---|
| KiCad 10.0.5 stock libraries | 15 parts: DDR4, flash, EEPROM, sensors, regulators, switches, connectors | verified |
| [KiCad symbol PR #2843](https://github.com/KiCad/kicad-symbols/pull/2843) (unmerged), vendored at `vendor/SoC_PolarFire.lib` | FCVG484 ball maps for MPFS095T/160T/250T; MPFS250T-FCVG784 | third-party transcription; cross-checks pass |

Microchip's own PPAT was never obtained — `microchip.com` returns HTTP 403 to
automated requests. It is no longer on the critical path for the target part,
since the vendor symbol supersedes it, but diffing the two would still be worth
doing.

## Stackup and signal integrity

| Source | Used for |
|---|---|
| IPC-2141 controlled-impedance formulae | The microstrip and stripline models in `bdgen/stackup.py`. Closed-form approximations, good to a few percent; the fabricator's field solver decides the final numbers. |
| PolarFire SoC DS00004248, single-ended I/O DC characteristics | Driver VOH/VOL and receiver VIH/VIL in `bdgen/levels.py`, behind the `si.logic_level` rule. |

## Commercial data

DigiKey, checked 2026-08-29 and already ageing: MPFS095T-1FCVG484I $189.49
(52-week lead, no stock); MPFS160T-1FCVG784I ~$322; MPFS250T-1FCVG784I $424.38
(33-week lead, 2 in stock). Informed D-006.

## Passive ordering codes

**Yageo `RC_L` series, product specification V.14, 14 November 2025**
(`yageogroup.com/content/datasheet/asset/file/PYU-RC_GROUP_51_ROHS_L`).
Source for `bdgen/library/passives.py`: the "GLOBAL PART NUMBER" field table
(size / tolerance / packaging / TCR / reel / resistance / default code), the
resistance-value coding rule where `R`/`K`/`M` stand in for the decimal point,
and the per-size electrical table giving the resistance range available at
each tolerance grade. That last table is what lets the framework refuse a
value rather than round it — 0.1% is stocked in E24/E96 only, so a 12.9 k
0.1% part (E192) does not exist in this series.

Two trailing-zero cases in the resistance field were checked against the
manufacturer's own distributor listings rather than reasoned from the
grammar, because the grammar does not settle them: **11 kΩ ±1% is
`RC0402FR-0711KL`** (DigiKey 726528), not `-0711K0L`, and **1.00 kΩ ±1% is
`RC0402FR-071KL`** (DigiKey 726513), not `-071K00L`. Trailing fractional
zeros are dropped.

**Samsung Electro-Mechanics MLCC "Part Numbering System"**
(`modelithics.com/models/Vendor/Samsung/CL02CxxxxxxA.pdf`, pages 1–2).
Consulted and deliberately *not* used to generate ordering codes. The eleven
fields are `CL | size | dielectric | capacitance | tolerance | rated voltage |
thickness | termination | product | control | packaging`, and field 7 is a
**thickness code** that varies part by part within one case size. It cannot be
derived from value, size, tolerance and voltage, so no CL code is constructed;
`bom.orderable` reports every MLCC line as specified-but-not-sourced instead.
Murata GRM has the equivalent field and the same problem. Closing this gap
means transcribing a product-lineup table into `vendor/`.

---

## Corrections these sources produced

Getting real data overturned five things that had looked settled:

1. **The FCVG784 ball map was derived and wrong.** Bank 9 has 60 I/O, not the
   84 inferred, and bank 7's supplies are bonded out. (D-007)
2. **The LTC2387-18 is a 32-lead QFN, not an MSOP-16**, with three supplies
   rather than two and a REFIN/REFBUF/REFGND network rather than a single REF.
3. **The VSC8552 is a 256-ball dual-port BGA**, not a 100-pin QFN — which is
   what prompted replacing it with a single-port part.
4. **The MCP16502's pin names** are almost entirely different from the
   placeholder model — `nRSTO` not `PG`, `LOUT1/2` not `LDO1/2`, three separate
   supply inputs, and `OUTn` sense pins needing real inductors on the switch
   nodes.
5. **`LTC2387CMS-18` was the wrong ordering code** — `CMS` is the MSOP suffix;
   the QFN is `LTC2387IUH-18`.

## What is still not backed by a reference

1. **Fabric resource utilisation is unknown.** No gateware exists, so "93 K
   logic elements and 292 math blocks suffice" is an expectation, not a
   measurement.
2. **Thermal behaviour has not been modelled at all.** ~25 W in a 100 x 60 mm
   board with a 23 mm BGA needs an airflow answer.
3. **The MSS SGMII reference-clock frequency** is taken as 125 MHz by
   convention; DS00004248 states the 1250 Mbps line rate but not the reference
   requirement, which lives in the board design guidelines.

### Resolved since the last revision

**The DDR x16 question is settled, and not the way the product overview
suggested.** DS00004248 (supplied) states plainly: "MSS DDR supports both
16-bit and 32-bit data width, but if the FCSG325 device package is selected
then only 16-bit is supported." The restriction is a *package* limit on the
FCSG325, not a die limit on the 160T/250T. That removes one of the arguments
for the 095T recorded in D-006 -- the decision still stands on the others, but
this reason does not.

---

## Pin data provenance

<!-- BEGIN GENERATED: bdgen references --markdown -->
**45 verified, 0 inferred, 0 placeholder.** Release-ready.

| Part | MPN | Trust | Source |
|---|---|---|---|
| `C` | CAP | verified | `generic two-terminal` |
| `L` | IND | verified | `generic two-terminal` |
| `R` | RES | verified | `generic two-terminal` |
| `XTAL` | TCXO | verified | `datasheet: Abracon ABLNO 4-pin convention` |
| `XTAL_LVDS` | SiT9365AI-2B2-25E125.000000T | verified | `datasheet:vendor/pinouts/XTAL_LVDS.csv` |
| `XTAL_VCXO` | ABLNO-V-100.000MHZ-T2 | verified | `datasheet ABLNO rev, pad drawing sheet 4` |
| `ad5686` | AD5686BRUZ | verified | `datasheet:vendor/pinouts/ad5686.csv` |
| `ad9747` | AD9747BCPZ | verified | `datasheet:vendor/pinouts/ad9747.csv` |
| `analog_switch_adg419` | ADG419BR | verified | `kicad:Analog_Switch/ADG419BR` |
| `buck_lt8610ac` | LT8610ACEMSE#PBF | verified | `datasheet:references/LT8610AC.pdf PIN CONFIGURATION` |
| `buck_lt8645s` | LT8645SIV#PBF | verified | `datasheet:references/LT8645S.pdf PIN FUNCTIONS` |
| `conn_dc_jack` | PJ-063AH | verified | `kicad:Connector/Barrel_Jack_MountingPin` |
| `conn_expansion_cardedge_2x29` | ALPHA15-EXP-CARDEDGE | verified | `connector, positions 1..58` |
| `conn_header_2x10` | FTSH-110-01-L-DV-K | verified | `connector, positions 1..N` |
| `conn_microsd` | Micro_SD_Card_Det1 | verified | `kicad:Connector/Micro_SD_Card_Det1` |
| `conn_rj45` | RJ45 | verified | `kicad:Connector/RJ45` |
| `conn_sma` | Conn_Coaxial | verified | `kicad:Connector/Conn_Coaxial` |
| `conn_usb_a` | USB_A | verified | `kicad:Connector/USB_A` |
| `conn_usb_micro_b` | Molex 105017-0001 | verified | `kicad:Connector/USB_B_Micro` |
| `ddr4_mt40a512m16` | MT40A512M16JY | verified | `kicad:Memory_RAM/MT40A512M16JY` |
| `diffamp_ada4940` | ADA4940-1ACPZ-R7 | verified | `kicad:Amplifier_Difference/ADA4940-1xCP` |
| `eeprom_24lc64` | 24LC64 | verified | `kicad:Memory_EEPROM/24LC64` |
| `efuse_tps259521` | TPS259521DSG | verified | `datasheet:references/TPS2595.pdf Pin Functions` |
| `efuse_tps259531` | TPS259531DSG | verified | `datasheet:references/TPS2595.pdf Pin Functions` |
| `esd_array_8ch` | SP7538PUTG | verified | `kicad:Power_Protection/SP7538P` |
| `esd_usb_usblc6` | USBLC6-2SC6 | verified | `kicad:Power_Protection/USBLC6-2SC6` |
| `fiducial_1mm` |  | verified | `footprint pad set, 1 unnamed pad` |
| `ina219` | INA219AxD | verified | `kicad:Sensor_Energy/INA219AxD` |
| `inverting_lt3581` | LT3581EMSE#PBF | verified | `datasheet:references/LT3581.pdf PIN FUNCTIONS page 7 (MSOP column); package drawing page 33` |
| `ldo_lt3045` | LT3045xDD | verified | `kicad:Regulator_Linear/LT3045xDD` |
| `lmk04906` | LMK04906BISQ | verified | `datasheet:vendor/pinouts/lmk04906.csv` |
| `ltc2387_18` | LTC2387IUH-18#PBF | verified | `datasheet:vendor/pinouts/ltc2387_18.csv` |
| `mcp16502` | MCP16502TAB-E/S8B | verified | `datasheet:vendor/pinouts/mcp16502.csv` |
| `mpfs095t_fcvg784` | MPFS095T-1FCVG784I | verified | `vendor-symbol:references/` |
| `opamp_ada4817` | ADA4817-1ACPZ-R7 | verified | `kicad:Amplifier_Operational/ADA4817-1ACP` |
| `opamp_opa188` | OPA188AID | verified | `kicad:Amplifier_Operational/OPA188xxD` |
| `phy_dp83867` | DP83867ISRGZ | verified | `datasheet:vendor/pinouts/phy_dp83867.csv` |
| `schottky_ssb44` | SSB44-E3/52T | verified | `kicad-symbol:Device.kicad_sym D_Schottky (pin 1 K, pin 2 A)` |
| `spi_flash_w25q128` | W25Q128JVS | verified | `kicad:Memory_Flash/W25Q128JVS` |
| `test_point_pad` |  | verified | `footprint pad set, 1 pad` |
| `tmp116` | TMP116xxDRV | verified | `kicad:Sensor_Temperature/TMP116xxDRV` |
| `usb_phy_usb3320c` | USB3320C-EZK | verified | `datasheet:vendor/pinouts/usb_phy_usb3320c.csv` |
| `usb_uart_ft230x` | FT230XS-R | verified | `kicad:Interface_USB/FT230XS` |
| `vref_adr4540` | ADR4540BRZ | verified | `kicad:Reference_Voltage/ADR4540` |
| `xlat_sdio` | TXS02612RTWR | verified | `kicad:Logic_LevelTranslator/TXS02612RTW` |
<!-- END GENERATED -->
