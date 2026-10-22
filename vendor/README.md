# Vendored pin data

## SoC_PolarFire.lib

Real ball assignments for PolarFire SoC devices, transcribed from Microchip's
Packaging Pin Assignment Tables.

* **Source:** KiCad symbol library pull request
  [KiCad/kicad-symbols#2843](https://github.com/KiCad/kicad-symbols/pull/2843)
  ("SoC PolarFire: Add library for 5 PolarFire SoC parts"), commit
  `72016e5cfa6abef04593d06c6bae425bb877e4c2`.
* **Status at time of vendoring:** the PR is **open, not merged**, so this
  library does not ship with KiCad. It is vendored here rather than depended on.
* **Licence:** KiCad Library Licence (CC-BY-SA 4.0 with the KiCad library
  exception).

### Devices it covers

| Device | Balls |
|---|---|
| MPFS095T-FCVG484 | 484 |
| MPFS160T-FCVG484 | 484 |
| MPFS250T-FCVG484 | 484 |
| MPFS250T-FCSG536 | 536 |
| MPFS250T-FCVG784 | 784 |
| MPFS250T-FCG1152 | 1152 |
| MPFS460T-FCG1152 | 1152 |

Note that **MPFS095T-FCVG784 is not among them**, so that package variant
remains on generated placeholder balls.

### Caveat on provenance

This is a third-party transcription of the PPAT, not the PPAT itself. It has
been cross-checked against the vendor documentation where that is possible:
the ball count is exactly 484, the MSS I/O count is exactly 38 as stated in
DS60001692E section 1.3.2, and the bank set matches Table 1-1 including the
documented quirk that 12 bank-9 I/O are tied to bank-1 power in the package
substrate. Those agreements are good evidence but they are not a substitute
for the official table. Before committing to fabrication, diff this against
Microchip's own PPAT from the product page's Packaging / PPAT section.

`bdgen.library.devices` therefore keeps the part tagged
`pin_source: "kicad-symbols#2843"` rather than clearing every caveat outright.
