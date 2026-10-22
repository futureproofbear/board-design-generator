# Vendor pin tables

Transcribed from manufacturer datasheets. Format: `pin,name,type,supply`,
using the legacy KiCad electrical-type letters (`I O B T P W N U`).

`bdgen.library.pinouts.apply()` loads these over a part's placeholder pins and
clears its `provisional_pins` flag, so a part is only trusted once its real
table is here.

| File | Part | Package | Source document |
|---|---|---|---|
| `ltc2387_18.csv` | Analog Devices LTC2387-18 | 32-lead 5x5 QFN + EPAD | datasheet 238718fa, PIN FUNCTIONS |
| `ad9747.csv` | Analog Devices AD9747 | 72-lead LFCSP | AD9741/43/45/46/47 Rev 0, Pin Function Descriptions |
| `ad9783.csv` | Analog Devices AD9783 | 72-lead LFCSP | AD9780/81/83 Rev A, Table 8 |
| `lmk04906.csv` | Texas Instruments LMK04906 | 64-pin WQFN + DAP | SNAS589F, Pin Functions |
| `usb_phy_usb3320c.csv` | Microchip USB3320C-EZK | 32-pin QFN 5x5 + GND FLAG (pin 33) | DS00001792F (2023), Table 2-1 USB3320 Pin Description; names as printed in Figure 2-1 (`DATA0`, `REFSEL0`; `N/C` entered as `NC`) |

## Still outstanding

Nothing. `bdgen references alpha15_polarfire` reports **36 verified, 0
inferred, 0 placeholder**. `ad5686` and `mcp16502` were settled from the
datasheets supplied under `references/`, and `phy_vsc8552` left the design
entirely when the Ethernet PHY changed (D-008).

Historical note, kept because the reason still applies to any new part:
`ad5686`, `mcp16502` and `phy_vsc8552` once remained on generated pin numbers.
Microchip's document server returns 403 to automated fetches, so the MCP16502
and VSC8552 tables have to be added by hand from the PDFs. They stay flagged by
`fpga.provisional_pins` until then.

## Corrections this exercise produced

Transcribing the real tables caught model errors that had been invisible:

* **LTC2387-18 is a 32-lead QFN, not the MSOP-16 originally assumed** — a
  different footprint entirely.
* It has **three** supplies, not two: VDD 5 V, VDDL 2.5 V and OVDD 2.5 V. OVDD
  had been modelled as accepting 1.8–2.625 V; it is 2.375–2.625 V only.
* The reference network is REFIN / REFBUF / REFGND with an internal 2x buffer,
  not the single REF pin assumed. Driving it from the shared external 4.096 V
  reference requires REFIN tied low to power the internal buffer down.
* The AD9747's SPI chip select is `CSB`, its clock pins are `CLKP/CLKN`, and it
  has one `FSADJ` pin rather than two.
* The LMK04906 has **thirteen** separate Vcc pins and complementary inputs that
  must be AC-bypassed, not tied to ground.
