# bdgen — a headless AI framework for electronics board design

> **Using bdgen for a board:** each design lives in its own repo and includes bdgen as a git submodule;
> see [FRAMEWORK.md](FRAMEWORK.md) (layout, flow, what may go into the framework, skills plugin) and
> [knowledge/](knowledge/README.md) for the learnings. The ALPHA15 port below is the bundled example
> (`examples/alpha15`).

`bdgen` treats a board as a **checkable artefact** rather than a drawing. You
describe what the board must *do*, bind that description to a concrete
programmable device, and the framework tells you whether the silicon can host
it — and if not, exactly which constraint failed and what the escapes cost.
Output is KiCad, driven entirely headless through `kicad-cli`.

The design loop is closed by a rule engine that emits **structured** violations
with machine-readable `fix` hints, so a model can iterate against it without a
human reading prose.

```
BoardSpec ──bind──▶ BindResult ──synth──▶ Design ──rules──▶ Report
(device-        (bank plan,          (netlist,      (violations
 independent)    feasibility)         power tree)    + fix hints)
                                          │
                                          └──▶ KiCad .kicad_sch / .net / BOM / PDF
                                                        │
                                                  kicad-cli sch erc
```

---

## The worked example

Port the **Koheron ALPHA15** — a dual 18-bit 15 Msps acquisition board built
around a Zynq XC7Z020 — onto a **Microchip PolarFire SoC MPFS095T**.

```bash
python -m bdgen.cli report alpha15_spec xc7z020_clg400 mpfs095t_fcvg484 \
       --candidates mpfs095t_fcvg784
```

### What the framework found

The ALPHA15 needs **two fabric I/O voltages at once**: 2.5 V for the LTC2387-18
LVDS pairs, the configuration SPI and the 2.5 V expansion I/O, and 3.3 V for the
AD9747's 32-bit parallel bus and the 3.3 V expansion I/O. It fits the Zynq
exactly — 48 pins in bank 34 at 2.5 V, 48 in bank 35 at 3.3 V.

`MPFS095T-FCVG484` bonds out only **one** bank that can reach either voltage:

| Bank | Type | Permitted supply |
|-----|------|------------------|
| 0 | HSIO | 1.2 / 1.5 / 1.8 V |
| 1 | GPIO | 1.2 / 1.5 / 1.8 / 2.5 / 3.3 V |

Bank 1 takes the 2.5 V world; the 3.3 V groups then have nowhere to go. The
framework refuses to "solve" this by re-standardising the DAC bus, because the
spec marks that group `level_fixed`: the AD9747's `DVDD33` is specified at 3.3 V
and sets the parallel bus logic level, with no 2.5 V option in the datasheet.

**Verdict: MPFS095T-FCVG484 cannot host the board unchanged.**
**MPFS095T-FCVG784 — same 93K die, 784 balls — bonds out a second GPIO bank
(bank 9) and does.**

### What the port actually costs

| | Zynq XC7Z020-2CLG400I | MPFS095T-1FCVG784I |
|---|---|---|
| Processor | 2× ARM Cortex-A9 | 4× SiFive U54 RV64GC + E51 monitor |
| Toolchain | Vivado | Libero SoC |
| Fabric banks | 34, 35 (PL) | 0, 8 (HSIO), 1, 9 (GPIO) |
| Core rails | VCCINT/VCCBRAM/VCCAUX/VCCPINT/VCCPAUX/VCCPLL/VCCADC | VDD 1.05 / VDD18 / VDD25 (+ transceiver rails) |
| Configuration | SRAM — needs a bitstream ROM | **Flash — bitstream is on-die** |
| Ethernet | PS ENET0, RGMII to a PHY | MSS GEM0, **SGMII on bank 5** to a VSC8552 |
| Memory | PS DDR3 | MSS DDR4 |
| SD card | PS SD0 | MSS SDIO on bank 4 — **shares pins with eMMC** |
| Transceivers | none | 4 lanes @ 12.7 Gbps |

Three consequences the framework surfaces on its own:

1. **The boot flash changes role.** PolarFire fabric is flash-configured, so the
   SPI-NOR no longer holds a bitstream — only the Hart Software Services payload.
2. **Ethernet must go SGMII.** RGMII would need ~14 of the 38 bonded MSS I/O; USB
   (12) + SDIO (10) + QSPI (6) + UARTs and I²C already claim 36. The rule
   `fpga.peripheral_conflict` catches the overflow.
3. **The power tree is rebuilt** for the vendor's `VDD → VDD18 → VDD25` order,
   which is why a sequencing PMIC appears in the ported design.

### The ported board

```bash
python -m bdgen.cli check  alpha15_polarfire --package FCVG784
python -m bdgen.cli export alpha15_polarfire --package FCVG784 \
       --formats netlist,schematic,project,json,erc,bom,pdf
```

431 placed parts, 374 nets, 20 rails. **0 errors from the bdgen rule engine and
0 errors from real KiCad 10 ERC.** Ask for `--package FCVG484` and it correctly
refuses:

```
ERROR  fpga.bind_plan  MPFS095T-1FCVG484I cannot host 2 signal group(s):
                       rf_dac_data, exp_iob -- the netlist is missing every
                       signal in them
```

---

## Install

```bash
pip install -e .          # needs Python 3.10+, pyyaml
winget install KiCad.KiCad     # or apt/brew; 9.x or 10.x
```

KiCad is found automatically; override with `KICAD_CLI` and `KICAD_SYMBOL_DIR`.

## CLI

```
bdgen parts [--search TERM]              list the library
bdgen describe PART                      banks, rails, pins, attributes
bdgen bind SPEC PART                     solve bank assignment
bdgen report SPEC REF TARGET             full device-swap analysis
bdgen check DESIGN [--severity ...]      run all 47 rules
bdgen export DESIGN [--formats ...]      KiCad output + headless ERC
bdgen tools | bdgen tool NAME k=v        the raw JSON tool surface
```

Exit codes: `0` clean, `2` infeasible or errors present.

## Architecture

| Module | Role |
|---|---|
| `bdgen/model.py` | Part, Pin, Bank, Net, Rail, Design. `connect()` validates every pin. |
| `bdgen/spec.py` | `BoardSpec` — what the board does, with no device named. |
| `bdgen/port.py` | Binds a spec to a device. Bank assignment as graph colouring. |
| `bdgen/synth.py` | Turns a bind plan into real pins and nets. |
| `bdgen/rules/` | 47 rules across ERC, power, FPGA I/O, decoupling, signal integrity and layout. |
| `bdgen/layout/` | Placement and routing: clustering, cost model, placers, legaliser, router, mechanical features. |
| `bdgen/library/` | Devices, KiCad symbol import, footprint resolution. |
| `bdgen/backends/kicad.py` | Netlist and schematic emitters (flat, or a paginated hierarchy when the design declares `schematic_blocks`: a contents page plus one or more capped sheets per functional block), `kicad-cli` driver. |
| `bdgen/agent.py` | The JSON tool surface a model drives. |
| `bdgen/sexpr.py` | Dependency-free S-expression reader/writer. |

### Where the data comes from

Pin data is grounded wherever possible rather than invented:

* **KiCad's own symbol libraries** supply real pin numbers, electrical types and
  footprints for the DDR4, PHY, flash, EEPROM, sensors, regulators, switches and
  connectors — 223 libraries, imported directly.
* **Vendor documentation** supplies the device structure: bank topology from
  Table 1-1 of DS60001692E, supply rails and tolerances from the PolarFire SoC
  datasheet DS00004248, MSS peripheral maps from the MSS Configurator.
* **Footprints are validated** against the 15,447 installed KiCad footprints;
  anything that does not resolve exactly is substituted and reported.

Anything *not* grounded is tagged. Ball numbers for the big BGAs and pin numbers
for the four hand-written converters are generated placeholders, and
`fpga.provisional_pins` reports every one of them — a design can never be
declared release-ready on invented balls. `devices.import_ppat()` swaps in
Microchip's real Packaging Pin Assignment Table when you have it.

## The rule engine

Every violation carries a rule id, a severity, the exact refs and nets involved,
and a `fix` dict:

```json
{
  "rule": "fpga.bank_voltage_legal",
  "severity": "error",
  "message": "U1 bank 0 set to 3.3 V; hsio bank permits 1.2, 1.5, 1.8",
  "refs": ["U1"],
  "fix": {"action": "set_bank_voltage", "ref": "U1", "bank": "0",
          "allowed": [1.2, 1.5, 1.8]}
}
```

Rules span ERC (`erc.*`), the power tree (`power.*` — sourcing, headroom,
budget, sequencing, decoupling), FPGA I/O (`fpga.*` — bank voltages, I/O
standards, differential pair integrity, hard-peripheral contention, bind-plan
realisation) and signal-integrity intent (`si.*`).

## Tests

```bash
python tests/test_bdgen.py      # 71 tests, no pytest needed
```

The load-bearing ones assert the framework **rejects** bad designs: an illegal
bank voltage, SDIO and eMMC both enabled, an LDO with no headroom, an
over-budget rail, a nonexistent pin, and a schematic whose labels would merge
two nets.

## Known limits

* **Routing exists but is not wired into the flow.** `bdgen/layout/route.py`
  is an A* router over a multi-layer grid with rip-up and reroute, via
  stitching, reference-plane awareness and net ordering by criticality, and it
  reaches 51.7% completion on the ALPHA15. It has to be called directly:
  `pipeline.run()` still ends at legalisation. There is no differential-pair
  routing and no length matching, which this board needs for 62 LVDS pairs and
  the DDR4 byte lanes — see `TODO.md`.
* **Legalisation is the weakest stage, and it is the known architectural gap.**
  It reaches zero courtyard overlap, but it optimises overlap *alone* — it
  carries none of the declared constraints in its objective, so it reliably
  destroys what the placer earned: aux-to-parent goes 2.72 → 10.82 mm and
  `between` 0.31 → 12.77 mm. Two repair passes claw some of it back; three
  attempts at repairing it properly have failed. Global HPWL is stable to 0.7%
  across seeds; legalised HPWL varies 12% and costs 25–40% over the global
  result. See `TODO.md`.
* **The board can be built two ways.** `examples/alpha15/alpha15_polarfire.py` is the
  monolithic capture. `examples/alpha15/alpha15_carrier.py` transforms it into the
  arrangement the real product uses, with the SoC on a 200-pin SO-DIMM module:
  112 parts move and 142 nets cross the boundary.
* **The split shortens the wiring by 25%** — carrier HPWL 10734 mm against
  the monolithic 14282 — but that figure moved four times before settling, and
  every move was the mezzanine connector model rather than the placer:
  26% and 16% with Hirose FX10 sockets 20–40% too small, *−3%* with the stock
  SO-DIMM footprint, and 25% once the connector was right. Only the last is
  based on a part selected by measurement, on the correct side of the interface,
  with its courtyard representing the socket instead of the module.
  .
  The lesson is not about the number. A comparison between two builds is only as
  good as the model of what differs between them, and the thing that differed
  was the part nobody had measured.
* **The module envelope is not modelled.** A SO-DIMM stands over the carrier and
  clips down a few millimetres above it, so tall parts cannot sit under it and
  low-profile ones can. Every keepout this framework has is exclusive, so there
  is nowhere to say that. See `TODO.md`.
* `MPFS095T_FABRIC_IO` splits the vendor-listed 276 fabric I/O across banks by
  estimate. Which banks *exist* is documented and exact; the split is not.
