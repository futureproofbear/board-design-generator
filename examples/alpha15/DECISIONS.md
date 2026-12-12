<!-- doc: title="Design decisions — ALPHA15 on PolarFire SoC" status=draft date=2026-12-01 owner=futureproofbear -->
# Design decisions — ALPHA15 on PolarFire SoC

## D-001 — Target part is MPFS095T-1FCVG784I, not the FCVG484

**Status:** accepted
**Date:** 2026-08-29

### Context

The brief was to rebuild the Koheron ALPHA15 around a Microchip PolarFire SoC
MPFS095T in place of the Zynq XC7Z020. The obvious package to reach for is the
smallest one the die is offered in, `FCVG484` (484 balls, 19 × 19 mm).

`bdgen.port.bind()` rejected it. The board needs two fabric I/O voltages at the
same time:

| Voltage | Signal groups | Pins |
|---|---|---|
| 2.5 V | ADC0/1 LVDS data + clocks, ADC control, config SPI, precision-DAC SPI, expansion IOA, fabric clocks | 48 |
| 3.3 V | AD9747 32-bit parallel bus, expansion IOB | 48 |

An I/O bank carries one supply voltage. Per Table 1-1 of DS60001692E, FCVG484
bonds out exactly two fabric banks — bank 0 (HSIO, 1.2/1.5/1.8 V) and bank 1
(GPIO, 1.2–3.3 V). Only bank 1 can reach either required voltage, and it can
only be one of them. Whichever is chosen, the other 48 signals have nowhere to
land.

### Options considered

1. **FCVG784 package** — same 93K die, 784 balls, 23 × 23 mm. Bonds out banks 1
   *and* 9, both GPIO. **Chosen.**
2. **Level shifters** on the 48 3.3 V signals. Viable for the 16 slow expansion
   lines; not viable for a 32-bit bus at 250 MSPS, where translator propagation
   delay and part-to-part skew consume most of a 4 ns bit period.
3. **Replace the AD9747 with an LVDS-interface DAC** (AD9781/AD9783 class). Would
   let FCVG484 work, but changes the analogue signal chain — a partial redesign
   rather than a port, with new part qualification.
4. **Renegotiate the expansion connector to 2.5 V.** Breaks compatibility with
   existing ALPHA15 daughterboards, and does not solve the DAC on its own.

### Decision

Option 1. It is the only route that keeps both halves of the brief intact — the
part is still an MPFS095T, and the analogue signal chain is carried over
unchanged. The cost lands in packaging and PCB fabrication rather than in
timing margin or a re-spun analogue path.

### Consequences

* Package grows from 19 × 19 mm / 484 balls to 23 × 23 mm / 784 balls. Expect
  more escape-routing layers and a higher unit price.
* Bank plan: **bank 1 at 2.5 V, bank 9 at 3.3 V**. Banks 0 and 8 (HSIO) are
  unused by the signal chain and parked at 1.8 V; they remain available for
  future expansion (192 further I/O).
* Headroom gained: 492 fabric I/O bonded out against 96 required.
* A larger *die* in FCVG484 would not have helped — MPFS250T in that package has
  the same bank map. The constraint was packaging, not silicon.

### Note for anyone revisiting this

`build(package="FCVG484")` is deliberately left working. It produces a design
that the rule engine rejects with `fpga.bind_plan`, and the test suite asserts
that it does. That is the regression guard for this decision: if someone later
changes the spec such that FCVG484 becomes viable, the test will fail and
prompt a re-read of this record.

---

## D-002 — Gigabit Ethernet uses SGMII, not RGMII

**Status:** accepted

The PolarFire SoC MSS bonds out 38 MSS I/O. USB ULPI (12) + SDIO (10) + QSPI (6)
+ MMUART0 (2) + I2C0/1 (4) already claim 34. A RGMII PHY would need a further
~14; GEM MDIO over SGMII needs 2, with the data path on the bank 5 SerDes.

RGMII therefore does not fit, and `fpga.peripheral_conflict` reports the
overflow. The design uses **GEM0 over SGMII on bank 5** into a VSC8552 dual
Gigabit PHY — the same topology Microchip uses on the PolarFire SoC Icicle Kit
(a VSC8662 there, which is no longer recommended for new designs).

---

## D-003 — The configuration flash changes role

**Status:** accepted (consequence, not a choice)

The Zynq is SRAM-configured and needs external memory holding the FSBL and
bitstream. PolarFire fabric is **flash-configured on-die**, so the SPI-NOR on
this board carries only the Hart Software Services boot payload and the Linux
image. `fpga.configuration` reports this rather than demanding a boot ROM.

---

## D-004 — A compact FCVG484 variant exists, and is equal or better throughout

**Status:** accepted, offered alongside D-001
**Date:** 2026-08-29

### Context

D-001 chose the FCVG784 because the ALPHA15 needs two fabric I/O voltages and
the FCVG484 bonds out one bank able to supply either. That reasoning is sound,
but it assumed the signal chain was fixed. Relaxing that assumption was worth
testing, because the smaller package saves roughly 240 mm² under the BGA.

The framework was asked which combination of changes, if any, makes FCVG484
feasible. It found that neither change alone is sufficient:

| Configuration | FCVG484 |
|---|---|
| AD9747 + native 3.3 V expansion | infeasible: `rf_dac_data`, `exp_iob` |
| AD9783 LVDS DAC only | infeasible: `exp_iob` |
| Level translators only | infeasible: `rf_dac_data` |
| **AD9783 + level translators** | **feasible**, bank 1 at 2.5 V, 100/180 pins |

### Decision

Both variants are maintained. `build("FCVG784")` is the default and the
conservative port; `build("FCVG484")` automatically applies the compact
variant, which is:

* **AD9783** in place of the AD9747 — the LVDS sibling. Same 72-lead LFCSP,
  same output stage, same 8.6–31.7 mA full-scale range, same four supplies,
  same auxiliary offset DACs. 500 MSPS instead of 250, and about 14 dB better
  WCDMA ACLR. The bus becomes 16 LVDS pairs plus DCI/DCO, which frees it from
  needing a 3.3 V bank.
* **Two SN74AVC8T245** direction-controlled translators on EXP_IOB, keeping
  the connector's published 3.3 V levels while the FPGA side sits at 2.5 V.

### Consequences

`bdgen compare` checks every headline specification against the published
ALPHA15 and reports **equal or better on all 24 axes, 7 improved**: RF DAC
rate (250 → 500 MSPS), FPGA logic (85K → 93K), CPU cores (2 → 4), CPU width
(32 → 64-bit), memory (512 MB DDR3 → 1 GB DDR4), and 4 gigabit transceiver
lanes where the Zynq CLG400 had none. A test asserts this and will fail if any
future change regresses an axis.

**The one caveat that is not visible in the specification table:** the EXP_IOB
translators are direction-controlled per 8-bit group, driven by two fabric
signals. The original board's 16 lines are independently bidirectional. Any
daughterboard that needs mixed directions *within* an 8-bit group will not work
without a gateware convention. Direction-controlled parts were chosen over
auto-sensing ones (TXS/TXB class) deliberately: auto-sensing translators
misbehave with strong pull-ups and slow edges on a connector whose far side you
do not control.

If that constraint is unacceptable, D-001 stands and FCVG784 is the answer.

---

## D-005 — D-004 is retracted: FCVG484 cannot host this board at all

**Status:** accepted; **supersedes D-004**
**Date:** 2026-08-29

### What changed

Real ball data was obtained (see `vendor/README.md`) and it contradicts the
I/O counts D-004 was decided on.

| | assumed in D-004 | actual |
|---|---|---|
| Fabric I/O, MPFS095T-FCVG484 | 276 | **144** |
| bank 0 (HSIO) | 96 | 60 |
| bank 1 (GPIO) | 180 | 72 |
| bank 9 | not modelled | 12, **tied to bank-1 power** |

The 276 figure came from a distributor parametric listing. It is not what this
package bonds out. Bank 1 pooled with its tied bank 9 gives **84** usable pins.

### Consequence

The compact variant needs about 103 pins at 2.5 V. It does not fit. The packer
spills the ADC sampling clocks into HSIO bank 0, which has no true differential
output driver, and the expansion translator control lines find no pins at all:

```
ERROR fpga.bind_plan  ran out of I/O: 3 signal(s) across exp_iob_ctrl
                      could not be allocated in bank(s) 1
ERROR fpga.bind_plan  bank.no_diff_driver: rf_adc0_clk drives LVDS out of
                      HSIO bank 0, which has no true differential output driver
```

No arrangement of the DAC and the expansion connector rescues it, because the
shortfall is now raw pin count rather than voltage domains. **D-001 stands, and
for a second independent reason.** `MPFS095T-1FCVG784I` is the answer.

`build("FCVG484")` is kept, still applies the compact variant, and now reports
the shortfall through the rule engine instead of raising. Tests assert that.

### Two model errors this exposed

1. **VDDAUX was missing entirely.** The real ball map has VDDAUX1/2/4. Per
   DS00004248, `VDDAUXx` must connect to `VDDIx`, or to 2.5 V when the bank is
   below 2.5 V. Now modelled, wired, and checked by `fpga.bank_aux_supply`.
2. **Tied bank supplies were not modelled.** `Bank.ties_to` now expresses it,
   the packer pools tied banks so it cannot invent a second independent supply,
   and `fpga.tied_banks` checks it.

### The lesson worth keeping

Both of the framework's headline verdicts on this board — first that FCVG484
failed only on voltage, then that a compact variant rescued it — were wrong in
detail because they rested on a vendor-aggregate I/O number rather than the
package's own pin table. The structural reasoning from Table 1-1 held up
throughout; the quantities did not. Get the pin table early.

---

## D-006 — Target die is the MPFS095T

**Status:** accepted
**Date:** 2026-08-29

### Context

With FCVG784 chosen (D-001, D-005), the same package also hosts the MPFS160T
and MPFS250T. Worth asking whether the extra fabric is worth buying.

| | MPFS095T | MPFS160T | MPFS250T |
|---|---|---|---|
| Logic elements | 93 K | 161 K | 254 K |
| Math blocks | 292 | 498 | 784 |
| Fabric RAM | 6.7 Mb | 11.3 Mb | 17.6 Mb |
| SERDES bonded in FCVG784 | 4 | 8 | 8 |
| MSS | identical | identical | identical |
| Price, 1-off | ~$190 | ~$322 | $424 |

Nothing in this design is short on the 095T: 96 of 300 fabric I/O, 1 of 4
SERDES lanes, 32 of 38 MSS I/O. The MSS is the same silicon on every die, so
the upgrade buys fabric only, and the fabric workload is not yet defined.

Two further points argued for staying:

* Microchip's product overview lists the **MSS DDR data bus as 16/32 on the
  095T but 32-only on the 160T and 250T**. This board fits a single x16 DDR4
  device; moving up the family would appear to force a second one. Worth
  confirming with Microchip, but it is a cost that is not on the price list.
* The 095T is the cheapest part that clears every requirement.

### Decision

**MPFS095T-1FCVG784I.**

Against: the 250T has better availability (33-week lead, some stock) than the
095T-FCVG484 listing (52 weeks, none), and if the fabric later turns out to
need serious DSP -- a digital down-converter, decimation chains, a streaming
FFT -- then **292 math blocks is the resource that binds first**, not logic or
I/O. Revisit if the gateware scope grows; the 160T is the least disruptive step.

Note the dice are **not fully pin-compatible in FCVG784**: bank 7 exists on the
160T/250T but not the 095T. Avoiding bank 7 keeps a later upgrade open. This
design does not use it.

### Pin data

`MPFS095T-FCVG784` has no published transcription, so its ball map is
**derived** from `MPFS250T-FCVG784` in the same package, with bank 7 dropped
and those 24 balls marked `RESERVED`. The derivation rests on a measured fact:
comparing the MPFS095T, MPFS160T and MPFS250T transcriptions of FCVG484 gives
**zero structural differences across all 484 balls** -- same ball, same bank,
same polarity, same special functions, only the die-internal GPIO index
changes. That is what Table 1-1 means by listing several dice under one package
column. The part is tagged `pin_source: derived:MPFS250T-FCVG784` and the rule
engine reports it as needing verification rather than passing it silently.

### What the real ball map changed

Adopting real pins broke three things that had been quietly resting on invented
metadata, all now fixed:

1. **MSS peripheral pins were resolved by invented function tags.** Real MSSIO
   balls are just `MSSIO33B2`. Which ball a peripheral signal lands on is an
   MSS Configurator decision inside its bank, so signals are now allocated from
   the bank pool and the intent recorded in `mss_pin_intent`.
2. **DDR and SGMII wiring used synthetic names** (`DDR_DQ3`, `SGMII0_TXP`)
   against real ones (`MSS_DDR_DQ3`, `MSS_SGMII_TXP0`). Fifty-one DDR pins were
   silently unconnected. A candidate-name resolver now handles both.
3. **MSSIO is split 24/14 between banks 2 and 4, not evenly.** Bank 4 wanted 15.
   Card detect moved to a fabric pin, and `fpga.peripheral_conflict` now checks
   per-bank budgets rather than only the family total of 38.

---

## D-007 — The derived FCVG784 ball map was wrong; corrected from the vendor symbol

**Status:** accepted; **corrects D-005**
**Date:** 2026-08-30

A vendor-generated KiCad symbol for `MPFS095T-FCVG784I` was supplied under
`references/MPFS095T_FCVG784I/`. It contradicts the map D-005 derived from the
MPFS250T sibling.

| | derived in D-005 | actual |
|---|---|---|
| bank 0 | 84 | 84 |
| bank 1 | 72 | 72 |
| bank 8 | 60 | 60 |
| **bank 9** | **84** | **60** |
| **bank 7 supplies** | **dropped** | **VDDI7 x3, VDDAUX7 x2 present** |

The derivation reasoned that within a package the ball-to-role map is
die-independent. That holds for FCVG484 — all three transcriptions agree on
every one of 484 balls — but **not** for FCVG784, where Table 1-1 gives the
095T and the 250T/160T separate columns precisely because they differ. The 095T
has 48 fewer fabric I/O: bank 7's 24 and another 24 from bank 9.

The design still binds feasibly: bank 1 at 2.5 V and bank 9 at 3.3 V, 48 pins
each, against 72 and 60 available.

### Consequences

* Bank 7 has no I/O on this die but **its supplies are bonded out**, and an
  unused bank still has to be powered or its I/O ESD diodes leak.
  `synth.connect_unused_bank_supplies()` now ties off any VDDIx/VDDAUXx whose
  bank carries nothing.
* The vendor symbol marks DDR address/command and SGMII pins "unspecified",
  a symbol-generator artefact that made ERC treat every DDR net as undriven.
  `_refine_type()` corrects the directions that are not ambiguous, and records
  that it did so.
* The vendor footprint is named `MPFS250T/MPFS160T/MPFS095T-FCVG784_MCH`.
  KiCad escapes the slashes on disk but will not resolve that name through a
  library table, so the stock `Package_BGA:Microchip_FCVG784_...` footprint is
  used — the same 784-ball 23 x 23 mm 0.8 mm package.

### The lesson

This is the third time a quantity in this project was wrong while the
structural reasoning was sound. The pattern is consistent: **inference from a
sibling part is not a substitute for the part's own data, however good the
supporting evidence.** D-005 said as much and used the inference anyway.

---

## D-008 — Ethernet PHY is the TI DP83867IS, not the VSC8552

**Status:** accepted
**Date:** 2026-08-30

### Context

D-002 chose SGMII to a VSC8xxx because that is what Microchip does on the
Icicle Kit. The supplied `VSC8552-02.pdf` showed the part is a **256-ball
dual-port BGA** — the Icicle Kit uses both its ports; this board needs one.

### Verification against the requirement

| Requirement | DP83867ISRGZ | |
|---|---|---|
| SGMII host interface | "RGMII and SGMII MAC interface options"; SGMII_SIP/SIN/SOP/SON | ok |
| Line rate | 10/100/1000BASE-T; MSS SGMII is fixed at 1250 Mbps | ok |
| MDIO at MSS bank 2 (1.8 V) | VDDIO selectable 1.8 / 2.5 / 3.3 V | ok |
| Core supply | VDD1P0, 0.95–1.155 V | own LDO at 1.0 V |
| Analogue supplies | VDDA2P5 2.375–2.625; VDDA1P8 1.71–1.89 | existing rails |
| Temperature | −40 to +85 °C industrial | ok |
| Package | 48-VQFN, 7 × 7 mm | vs 256-ball BGA |
| Power | 457 mW | vs a dual-port device |
| Line-side ESD | 8 kV IEC 61000-4-2 contact | better on a connector-facing part |

### Decision

**DP83867ISRGZ.** Roughly a fifth of the board area, a fully transcribable
48-pin table, and no second port to pay for and terminate.

### Consequences

* The PHY core gets **its own 1.0 V LDO** rather than sharing the FPGA's
  `VDD_1V05`. 1.05 V is inside the PHY's range, but a 3.8 A core rail is not
  where an Ethernet PHY's analogue supply belongs.
* SGMII is **AC-coupled** both directions per the datasheet, 100 nF in series.
* `SGMII_COP/CON` — the PHY's 625 MHz clock outputs — are unused. The MSS SGMII
  is a dedicated hard PHY on bank 5 with its own reference.
* Nine RGMII-only pins are unconnected, which is correct in SGMII mode.
* Departs from Microchip's reference topology in vendor but not in interface:
  still GEM0 over bank-5 SGMII.

**With this, the design carries no placeholder or inferred pin data:
29 verified, 0 inferred, 0 placeholder.**

---

## D-009 — Support-part ownership is recorded, not reconstructed

**Status:** accepted · supersedes nothing · *raised by the place-and-route session*

### The finding

The layout graph reported 179 of 226 capacitors as isolated nodes — degree
zero. With rail and ground nets dropped from the clique model (correctly: they
touch half the board and carry no locality), a two-pin decap has no remaining
connectivity at all.

### What the finding actually was

Two separate things, and only the second one matters.

**Not a bug: the isolation.** It is measured on `graph.build()`, before
`apply_constraints()` runs. That pass calls `assign_decoupling()` and attracts
each cap to an IC; after it, isolation is zero. The pipeline was already
handling it.

**The real defect: the associations were wrong.** `assign_decoupling()`
reconstructs ownership from topology — per rail, distribute the cap pool to
ICs by demand, largest first, and treat the remainder as bulk belonging to
`Rail.source_ref`. That is a sound heuristic, but *within a rail the pairing is
arbitrary*, and 89 of its 179 associations contradicted the design. The
disagreements were exactly the consequential ones: FPGA core decoupling
assigned to the PMIC, and PMIC bulk assigned to the FPGA, because both sit on
`VDD_1V05` and the netlist cannot distinguish them. A cap attracted to the
wrong IC at weight 8.0 is worse than an isolated one — it actively drags core
decoupling toward the power corner of the board.

### Decision

**Record ownership where it is known, at creation time.**

* `BoardBuilder.owned_by(ref)` — a scope; `decouple(..., owner=)` — explicit.
  Writes `Instance.attributes["decouples"]`.
* Unstated parts fall back to `resolve_ownership(design)`: a support part whose
  *local* nets (neither a declared rail nor a net over `PLANE_NET_NODES`
  endpoints) touch exactly one active part belongs to it. This catches
  soft-start caps, feedback set-point dividers and AC-coupling networks.
* `assign_decoupling()` now honours a stated owner and spends that owner's
  demand before its round-robin distributes the rest.

Result: **278 of 311 support parts owned** (193 stated, 85 inferred), **221
associations, 0 contradicting the design, 0 isolated**. The remaining 33 have
two or more active endpoints — series termination, AC coupling — which is a
real netlist relationship the graph already carries.

### The class of error, and the guard

The bug was not a wrong value or a wrong rule. It was **a fact the call site
held and the data model discarded** — `b.decouple("VDD_3V3_DAC", [...])` sits
inside U4's block, so the owner was on screen, and the signature had nowhere to
put it. No check over the artefact can find that, because every check asks
whether what exists is correct, and this was about what does not exist. It
surfaced only when a *consumer* appeared and needed the missing datum.

`layout.support_ownership` (warning) now fires on any support part with fewer
than two active endpoints and no recorded owner. Verified to fire on the
pre-fix design and to stay silent after, per `rule-auditor` discipline.

### Consequences

* One edit inside the other session's file, `bdgen/layout/graph.py` — the
  stated-owner preference in `assign_decoupling()`. This is the merge seam.
* `resolve_ownership()` runs at the end of `build()`. Forgetting it in a new
  design is caught by the rule rather than passing silently.

---

## D-010 — Board outline is 102 × 99 mm, measured from the STEP model

**Status:** amended 2026-08-30 · *raised by the place-and-route session*
**Date:** 2026-08-30

> **Amended.** This decision originally set the outline to 113 × 108 mm from the
> datasheet. That figure is the *enclosure* envelope — the 27 mm of height in
> the same line gives it away — and it left the board 14.6% larger in area than
> the real PCB, which quietly absorbed any density problem the placer had.
> Isolating the dense slab at z = 0 in `koheron_ALPHA15_V1.step` puts the board
> at X 0..102, Y −98..0, since confirmed independently against the assembly
> render: the green bounding box measures 1016 × 991 px at 9.96 px/mm, an aspect
> of 1.025 against 102/99 = 1.030. The outline is **102 × 99 mm**. The reasoning
> below about *why* an upper bound was acceptable still stands and is why the
> error survived as long as it did.

### Context

Placement needs an outline, and the design did not have one. `BoardSpec` has no
dimension field, and nothing in `examples/alpha15/` declared a board size, so the board
emitter defaulted to a plausible-looking 100 × 60 mm.

That number turns out to decide whether the board is placeable at all. The
parts' real courtyard area — measured from the installed `.kicad_mod` files, not
estimated — is **4388 mm²**:

| Outline | Usable (2 mm margin) | Courtyard utilisation |
|---|---|---|
| 100 × 60 | 5684 mm² | **77 %** |
| 113 × 108 | 11 766 mm² | 37 % |

77 % sits at the very top of the 14-design benchmark range in Cheng, Ho & Holtz
(0.10–0.79), on a board carrying a 784-ball BGA and five large connectors. It is
not placeable single-sided, and it hands the router a congestion problem no
placer can fix.

### Decision

**102 × 99 mm**, measured from the supplied STEP model.

*Superseded value, kept because the error is instructive:* 113 × 108 mm, from
the datasheet's "outside dimensions" of 113 × 108 × 27 mm. That is the
**enclosure** envelope — the 27 mm of height gives it away — and it left the
board **14.6% larger in area than the real PCB**. Spare area does not announce
itself: it silently absorbs any density problem, so a placement that would not
fit the real form factor reports clean.

The measurement isolates the dense PCB slab at z = 0 in
`references/P+R references/koheron_ALPHA15_V1/koheron_ALPHA15_V1.step` (units
are metres) and histograms it: the board occupies X 0…102, Y −98…0. A naive
min/max gives 152 mm because the six SMA bodies protrude ~10 mm past the left
edge and other geometry sits at the same height; the connectors have to be
excluded before the outline means anything.

At 102 × 99 the design still places: **50.2% courtyard utilisation, 0 mm²
overlap, 0 outside, 0 unresolved parts, HPWL 12 976 mm** — marginally better
than on the oversized board. So the port does hold the original form factor,
which is a result the 113 × 108 run could not have established either way.

`bdgen.backends.kicad_pcb.DEFAULT_OUTLINE_MM` and
`bdgen.layout.pipeline.default_board()` both read from the same constant, so the
placer cannot optimise against a different outline than the board file declares.

### What this is not

**It is not the PCB outline.** 113 × 108 × 27 mm is the product's outside
envelope with the enclosure included, so it is an *upper bound* — the real PCB
is smaller by whatever the case walls take, and the 27 mm height says there is a
case. `Board.origin_note` carries that caveat, and it is reported in the
layout provenance rather than left in a commit message.

Koheron publishes a mechanical drawing (PDF) and a STEP model. Those would
settle the true outline, the board-edge connector positions — which become
*locked* placements, and are currently inferred from footprint names — and the
mounting holes. Until then this is a working assumption chosen to be
conservative in the direction that matters: too large fails safe, too small
fails silently by making every downstream metric look like a placer problem.

### The trap avoided

The utilisation figure is the reason this got a decision record rather than a
default. A board outline reads like a cosmetic choice, and it is the single
input that most changes whether placement results mean anything — 77 % versus
37 % is the difference between "this placer is bad" and "this board was too
small".

---

## D-011 — One continuous ground plane; planes are never split

**Status:** accepted · *raised by the place-and-route session*
**Date:** 2026-08-30

### Context

Widely repeated layout guidance says to keep analogue and digital components off
"the same ground plane", and — often within the same document — says never to
split planes. Both were in a routing guide reviewed for this project, two steps
apart. They contradict each other, and a rule engine cannot implement both.

### Decision

**One continuous ground plane. Analogue and digital are separated by placement
zone, above an unbroken plane.**

Splitting ground to isolate analogue from digital forces return current to
detour around the split, which creates exactly the loop antenna the advice was
trying to prevent. The separation that works is spatial — keep the analogue
parts away from the switching converter, which is what
`layout.graph.infer_domains()` already expresses as a graph partition, so it
takes effect during clustering rather than being checked after placement when it
is too late to act on.

### Consequence

There will be **no** `layout.split_plane_crossing` rule keyed to analogue/digital
domains, and no rule that rewards separate ground nets. What there will be:

* `layout.analog_digital_zoning` — distance between an analogue block and a
  switching converter, over a shared plane;
* `layout.return_path` — a high-speed trace crossing a *gap* in its reference
  plane, which is a real defect whatever caused the gap.

Recorded because the rejected reading is the one a future contributor will meet
first: it appears in more guides than the correct one, and implementing it would
degrade the board while looking like diligence.

---

## D-012 — REF_4V096 comes from an ADR4540B, and REF_2V5 is derived from it

**Status:** accepted
**Date:** 2026-08-30

### Context

The ALPHA15 user guide specifies, under the analogue front end: "Two voltage
references 4.096 V and 2.5 V. This references have ratiometric tracking between
them and with the data converters references", low-drift at **3 ppm/°C**.

This capture generated `REF_4V096` from **U32, an ADP7118 LDO**. An LDO is a
regulator: the ADP7118 publishes ±0.8% output accuracy and **no temperature
coefficient at all**. Nothing about it is a reference.

That is not a cosmetic mismatch. The LTC2387-18's own internal reference is
20 ppm/°C — the reason the board carries an external one is to do better than
that — and both the claimed effective-bit figure and the T0 temperature
compensation scheme (the TMP116 the layout file anchors 6 mm from U32) are
measuring against this node. A 6 mm placement constraint pointing at an LDO is
precision spent on the wrong part.

### Options considered

1. **ADR4540 (4.096 V) plus ADR4525 (2.5 V)** — two independent references.
   Each is 2 ppm/°C, so they track *each other* to about 2.8 ppm/°C RSS: worse
   than either alone, and in the one respect the guide singles out. Rejected:
   two references cannot be ratiometric, because neither knows about the other.
2. **ADR4540 plus a ratio-matched divider and a precision buffer.** The ratio
   is set by a resistor pair, so the 2.5 V output tracks the 4.096 V output by
   construction and both track the converters' references. **Chosen.**
3. **Drive the LTC2387-18's internal reference buffer** from a 2.048 V
   reference and let each ADC make its own 4.096 V. Cheapest, but there is then
   no single 4.096 V node to bring out on the expansion connector, and the two
   channels' references stop being the same reference — which is exactly the
   ratiometric property that matters for a two-channel instrument.
4. **LT6655-4.096** would have been the textbook choice (2 ppm/°C, designed for
   SAR reference duty). No KiCad symbol is installed, so it would have needed a
   hand-transcribed pin table for no measurable gain over option 2.

### Decision

* **U32 = ADR4540BRZ**, 4.096 V, **2 ppm/°C max**, ±0.02% initial accuracy,
  10 mA output, 950 µA quiescent, 300 mV dropout, 8-lead SOIC. The **B** grade
  matters: ADR4540A is 4 ppm/°C and misses the specification. Fed from
  `VDD_5V0_ADC`, the LT3045 rail (0.8 µVrms) — 904 mV of headroom against a
  300 mV dropout.
* 2.5 V: **8.25 kΩ / 12.9 kΩ, 0.1%**, off `REF_4V096`, buffered by
  **U34 = OPA188AID** (zero-drift, 0.03 µV/°C offset drift) in unity gain.
  12.9/(8.25+12.9) × 4.096 = **2.4983 V**, 0.07% below nominal — irrelevant,
  because what the guide asks for is a stable *ratio*, and the absolute value
  is calibrated out through the EEPROM like everything else on this board.

### Why the reference does not need buffering, and the 2.5 V tap does

The LTC2387-18 datasheet (238718fa) is explicit: with REFIN grounded and the
internal buffer powered down, "the external reference must have a fast
transient response and be able to drive the **0.5 mA to 1.6 mA** load at the
REFBUF pin". Two channels is at most 3.2 mA; the divider draws 0.19 mA; the
expansion pin is budgeted 2 mA. About **6 mA of the ADR4540's 10 mA**, so the
reference drives `REF_4V096` directly. The 10 µF already sitting at each
REFBUF supplies the per-conversion charge; the reference only holds the average.

The 2.5 V tap is the opposite case. A bare divider presents ~5 kΩ, and it has
to feed the AD5686's VREF pin *and* an off-board pin on the expansion
connector whose load nobody controls. Unbuffered, the divider's output
impedance becomes the dominant error term. Hence the buffer.

The buffer is **in-loop compensated** rather than plain unity gain: 10 Ω
between the amplifier output and `REF_2V5`, feedback taken from the far side
through 10 kΩ, with 100 pF from the amplifier output to the inverting input. A
precision amplifier in plain unity gain into the ~1 µF of bulk on a reference
node rings; simply moving the feedback to the amplifier output instead leaves
the 10 Ω uncorrected, which is ~10 mV of load regulation error on a node
specified to 0.02%. The network gets both: at DC the 10 kΩ carries only input
bias current so the drop is corrected, and above the crossover the 100 pF takes
feedback from before the resistor so the load pole is outside the loop.

### Consequences

* One more IC and one more op-amp on `VDD_5V0_ADC`: 95 mA of 300 mA, up from
  84 mA.
* A bug went with the old block. `synth.wire_named` put U32's VOUT on
  `ADC_REF_4V096` and the next line put the same pin on `REF_4V096`, so one pin
  sat on two nets — the expansion connector's reference pin and the ADCs'
  reference were separate nets in the netlist that happened to share a pad.
  There is now one net, `REF_4V096`.
* The layout file's `U11 -> U32` anchor ("T0 beside whatever generates
  REF_4V096") now points at a precision reference, so its caveat is spent and
  the note in `alpha15_layout.yaml` can be dropped by whoever owns that file.

---

## D-013 — The console leaves on a micro USB through an FT230X, not on the JTAG header

**Status:** accepted
**Date:** 2026-08-30

### Context

User guide: "Micro USB 2.0 — Connects to the `UART0` PS core via a FTDI device.
It is used as a debugging serial interface. The power and data pins are ESD
protected." The connector diagram shows the micro USB on the right edge between
the USB-A and the microSD.

This capture had neither the receptacle nor the bridge. `DBG_UART_TX/RX` went to
pins 14 and 16 of **J11**, the 2x10 debug header — which is also where the
layout file's own comment says the real board does *not* bring the console out.

### The naming trap

"the UART0 PS core" is Zynq language. PolarFire SoC has no PS and no peripheral
called UART0: the equivalent is **MMUART0**, one of five multi-mode UARTs in the
MSS. That is not a pedantic point, because it decides a voltage.
`MSS_PERIPHERALS` puts MMUART0 in **MSSIO bank 2**, and bank 2 is at **1.8 V**
on this board (USB ULPI, GEM MDIO, I2C). So the bridge's I/O supply is 1.8 V,
not the 3.3 V an FTDI part is usually drawn with.

### Decision

* **J13 = micro USB 2.0 type B receptacle** (Molex 105017-0001 footprint).
* **U17 = FT230XS-R**, USB 2.0 full-speed to basic UART, SSOP-16. VCCIO is
  specified **1.62–3.63 V** (FT_000566 table 5.3), so it drives MSSIO bank 2 at
  1.8 V directly — no level translator in the console path. The part has an
  internal 12 MHz oscillator, so unlike the FT232R it needs no crystal.
* **Self-powered, not bus-powered.** VCC comes from `VDD_5V0` and VBUS is
  *sensed* through a 47 k/27 k divider into CBUS3 configured as VBUS_Sense,
  which is FTDI's own arrangement for a self-powered FT-X design. A bus-powered
  bridge is live whenever a host is plugged in and would drive TXD into an
  unpowered MSSIO bank.
* **J11 becomes JTAG-only.** Pins 14 and 16 go to ground. Two headers on one
  UART is a contention waiting to happen, and the guide describes exactly one
  console path.

### Consequences

* `erc.unconnected_signal` now reports 4 unused pins on U17 — RTS# and
  CBUS0/1/2. That is correct: there is no hardware flow control on the MSS side
  (CTS# is held asserted at ground) and three CBUS pins have no job here.
* `alpha15_layout.yaml` lists the micro USB as "not modelled" and its
  `bulk_io` edge group is `[J1, J8, J12, J9]`. **J13 should be inserted between
  J12 and J9** to match the connector diagram. That file belongs to the
  place-and-route session and has deliberately not been touched here.
* Adding the receptacle exposed a counting bug in `bdgen/compare.py`:
  `usb_host` counted every instance whose library key started with `conn_usb`,
  so a micro-B *device* receptacle read as a second USB **host** port and the
  comparison table reported a capability the board does not have. `compare` is
  the one check whose job is to catch capability changes the rule engine cannot
  see, so a fabricated improvement in it is worse than none. Host receptacles
  are now an explicit list. The shipping variant is **equal or better on all 24
  axes, 6 improved** — it read 7 while the phantom USB port was being counted.

---

## D-014 — The micro SD translator is a TXS02612, not the SN74AVC8T245 in the library

**Status:** accepted
**Date:** 2026-08-30

### Context

User guide: "The micro SD card is connected to the `SD0` PS core via a
level-shifter." The capture wired J9 straight onto the MSS SDIO pins.

`bdgen/library/discretes.py` already carries `xlat_8bit` (SN74AVC8T245PW), and
in the default FCVG784 build nothing instantiates it. Reaching for it here is
the obvious move and it is the wrong part.

### Why the '245 cannot do SDIO

The SN74AVC8T245 has **one DIR pin for all eight bits**. On an SD interface:

| Signal | Direction |
|---|---|
| CLK | host to card, always |
| CMD | reverses inside every command/response |
| DAT0-3 | reverses between write and read |

So CLK and CMD need opposite directions at the same instant, and CMD/DAT
reverse several times per transaction. Worse, the **MSS SDIO controller
exposes no direction output** to drive DIR with, so there is nothing to connect
it to short of writing fabric logic to sniff the bus. D-004 already accepted a
direction-controlled translator on the expansion connector with a documented
gateware convention; a hard peripheral has no such escape.

### Decision

**U35 = TXS02612RTWR** — TI's SDIO port expander with voltage-level
translation: auto-direction sensing on CMD and DAT0-3, a buffered
unidirectional CLK, and integrated pull-ups, in a WQFN-24. It is the part class
this job exists for.

### The honest part

**On this port the translation is 3.3 V to 3.3 V.** MSSIO bank 4 is pinned at
3.3 V by the W25Q128 boot flash sharing it, and a microSD card is a 3.3 V
device, so there is no level *change* to make. The ALPHA15 needs a shifter
because the Zynq PS MIO bank hosting SD0 runs at 1.8 V; this board does not
have that problem.

What the part buys instead is real but different from what the guide implies:

* it isolates the SoC from a **removable, user-accessible connector** — the SD
  pins are the only signals on the board a user can touch and hot-swap;
* it makes the card interface **independent of the MSSIO bank voltage**, so if
  bank 4 later moves to 1.8 V (a 1.8 V boot flash, or UHS-I signalling) the
  card side does not change;
* combined with the ESD array of D-015 it means no ESD event at the card
  reaches an MSSIO ball directly.

If a reviewer decides that is not worth a WQFN-24 and 5 mA, the right move is
to delete U35 and wire J9 back to `SD_CLK`/`SD_CMD`/`SD_DATA0..3` — not to
substitute the '245, which would not work.

### Consequences

* `erc.unconnected_signal` reports 6 unconnected pins on U35: card port B1,
  which is not fitted. SEL is grounded to select port B0. Leaving an unused
  translator port open is correct; grounding its I/O would fight the
  auto-direction one-shots.
* `xlat_8bit` remains in the library and remains instantiated only by the
  FCVG484 compact variant (U50/U51 on EXP_IOB), which is where a
  direction-controlled part is defensible.

---

## D-015 — ESD protection: one array per interface group, and none on the references

**Status:** accepted
**Date:** 2026-08-30

### Context

The user guide asserts ESD protection on the USB 2.0 power and data pins, the
micro USB power and data pins, the SD card I/O, and all expansion connector
I/O. The capture had none of it.

### Decision

| Ref | Part | Protects |
|---|---|---|
| U18 | USBLC6-2SC6 | USB-A host: VBUS + D+/D- |
| U19 | USBLC6-2SC6 | micro USB console: VBUS + D+/D- |
| U36 | SP7538PUTG | microSD: CLK, CMD, DAT0-3, card detect |
| U60 | SP7538PUTG | EXP_IOA pairs 0-3 |
| U61 | SP7538PUTG | EXP_IOA pair 4, EXP_CLK, I2C1 SCL/SDA/INT |
| U62 | SP7538PUTG | EXP_IOB pairs 0-3 |
| U63 | SP7538PUTG | EXP_IOB pairs 4-7 |

**USBLC6-2SC6** because one SOT-23-6 covers a whole USB port including VBUS;
discrete diodes would be three parts per port and more capacitance on a
480 Mbps pair.

**SP7538PUTG** — 8 channels, 5 V standoff, ultra-low capacitance, ±8 kV IEC
61000-4-2 contact, uDFN-9. Eight channels is what makes "one array per group"
possible: 31 digital expansion lines fit in exactly four parts, with one spare
channel grounded. A 5 V standoff is the conventional choice for 2.5 V and
3.3 V logic; a 3.3 V standoff array (RClamp3328P, the same footprint and
symbol family) would sit at its working voltage on a 3.3 V line at the top of
tolerance.

### What is deliberately *not* protected

`EXP_DAC0..3`, `REF_4V096` and `REF_2V5` — the four precision-DAC outputs and
both reference pins. A TVS on a 4.096 V / 2 ppm-per-°C node puts leakage and
capacitance directly in the path of the accuracy the reference exists to
provide, and these are outputs of precision analogue parts rather than
bidirectional logic. Protecting them would be diligence that costs the board
its headline specification.

This is a departure from the guide's blanket claim, stated rather than quietly
taken.

### A framework bug this exposed

Every stock KiCad TVS array with a common anode — the whole RCLAMP3328P family,
which SP7538P, ESDLC5V0PB8, DT1240A-08LP3810 and WE-TVS-824014881 all extend —
puts that anode in **sub-symbol unit 0**. `bdgen.backends.kicad._symbol_units`
skipped unit 0 on the comment "unit 0 is shared graphics only", so the anode
never got a label on the emitted sheet and **KiCad ERC reported five
`pin_not_connected` errors on a pin the netlist had correctly wired**.

The netlist and the schematic disagreed, and only the independent tool could
see it — which is the argument for running KiCad's own ERC rather than trusting
`bdgen check`. `_symbol_units` now merges unit-0 pins into every unit, and
`test_schematic_can_place_every_wired_pin` asserts the whole design's wired
pins are placeable, so the class of bug cannot come back silently.

---

## D-016 — The barrel jack is a 2.0 mm / 6.5 mm part; no 6 mm jack has an installed footprint

**Status:** accepted
**Date:** 2026-08-30

### Context

User guide: "The external supply connector is a jack with **1.95 mm center pin
and 6 mm outer diameter**."

The capture used `BarrelJack_CUI_PJ-102AH_Horizontal` — a **2.1 mm centre pin /
5.5 mm outer** jack. That is not a near miss, it is a different plug family:
the 6 mm plug the ALPHA15 ships with does not engage a 5.5 mm bore at all, and
a 5.5 mm plug rattles in a 6 mm one.

### What is actually available

Every barrel-jack footprint in the installed KiCad libraries, by outer
diameter:

| Outer diameter | Footprints |
|---|---|
| 3.9 mm | Wuerth 694102107102, 694103107102 |
| 5.5 mm | CUI PJ-063AH, PJ-079BH, PJ-102AH, GCT DCJ200-10-A, Kycon KLDX-0202-xC, Wuerth 694106106102, 694108106102, 6941xx301002, Switchcraft RAPC10U |
| unstated | CLIFF FC681465S, CUI PJ-036AH-SMT, generic BarrelJack_Horizontal |

**Nothing is a 6 mm-class jack.** Searching for a 1.95 mm / 6.0 mm jack by
dimension returns nothing at CUI/Same Sky, GCT, Kycon, Switchcraft or Wuerth
either; Same Sky's own catalogue spans 0.5-4.0 mm centre pins and 2.6-7.5 mm
ports without that combination.

### Decision

**CUI / Same Sky PJ-063AH** — 2.0 mm centre pin, **6.5 mm insertion-port outer
diameter**, 24 V / 8 A, right-angle through-hole, shielded, 8.3 mm insertion
depth (datasheet rev. 09/30/2025 for the centre pin and rating; the 6.5 mm
comes from the distributor parametrics, because the datasheet only shows it in
the mechanical drawing). Footprint
`Connector_BarrelJack:BarrelJack_CUI_PJ-063AH_Horizontal`.

This is **a substitution, not a match**: 6.5 mm against 6.0 mm is a different
plug, and the board as drawn will not mate with the ALPHA15's own power supply.
It is recorded here rather than papered over. What it does fix is the class of
part — a 2.0 mm centre pin in a 6 mm-family bore, instead of the 2.1/5.5
standard, which was wrong on both dimensions.

Two things go with it:

* The symbol changes from `Barrel_Jack_Switch` (3 pins) to
  `Barrel_Jack_MountingPin` (1, 2, MP). The PJ-063AH has no switch, and the
  installed footprint has pads 1/2/MP and **no pad 3** — so the old symbol
  would have left a wired pin with nowhere to land. MP is the shield tab and
  goes to ground.
* The KiCad footprint's own `descr` says "2.0mm ID, **5.5mm OD**". That
  contradicts CUI's datasheet and every distributor listing, which say 6.5 mm.
  The library description is wrong; the pad geometry is what matters and was
  not relied on for the dimension.

### If this has to be right

Koheron does not publish the manufacturer or part number of the jack. Settling
it means measuring the connector on a real board or asking them. Until then the
gap is 0.5 mm of bore and 0.05 mm of pin, and it is written down.

---

## D-017 — The expansion connector is 2x29, and its I/O are differential pairs

**Status:** amended 2026-08-30
**Date:** 2026-08-30

> **Amended.** The pin *contract* below is unchanged and was right: 58
> positions, sixteen of them ground, with `EXP_IOA`/`EXP_IOB` as differential
> pairs. What was wrong is the physical part. This is not a 2×29 pin header; it
> is a **card edge**, and the two "rows" are the two faces of the board. Odd
> pins are the component-face fingers, even pins the solder-face ones, and pins
> 2k−1 and 2k share position k — which is why the pinout drawing pairs them
> down the page rather than listing them in sequence.
>
> Measured off the assembly render: 29 fingers, 2.510 mm pitch over 28 gaps so
> 2.54 mm nominal, 71.48 mm of contacts against 71.12 mm ideal, each finger
> 0.82 × 4.80 mm and flush with the outline. Footprint generated to those
> numbers as `bdgen_local:Card_Edge_2x29_P2.54mm_ALPHA15`.
>
> Modelling it as a header got three things wrong at once: it reserved board
> area behind the connector that is actually free, it put a component body where
> the daughter card goes, and it never asked for the edge plating and chamfer the
> board cannot work without. The finger width is the one low-confidence number —
> 0.82 mm on 2.54 mm pitch is a 32% duty cycle where a card edge is normally
> 60–70%, so the render may be simplified. Pitch, count and span are solid.

### Context

Two separate errors in one connector.

**Pin count.** The real part is **58 pins, 2 rows of 29**. The capture used a
2x30 FTSH-130-01-L-DV-K and filled 46 positions with an invented order,
grounding the spare 14.

**Signal structure.** The user guide says "10 single ended or **5
differential** I/Os EXP_IOAx" and "16 single ended I/Os EXP_IOBx". The
published pinout in `references/P+R references/ALPHA15_expansion-connector.png`
names every one of them `EXP_IOA0_P`/`EXP_IOA0_N` ... `EXP_IOB7_P`/`EXP_IOB7_N`.
The capture had 10 `EXP_IOA0..9` and 16 `EXP_IOB0..15` as **flat single-ended
nets with no `diff_pair` tag**, so the differential capability was invisible to
the router and nothing could length-match a pair.

### Decision

* **`conn_expansion_2x29`, FTSH-129-01-L-DV-K**, footprint
  `Connector_PinSocket_1.27mm:PinSocket_2x29_P1.27mm_Vertical`. 29 positions
  per row is a catalogued FTSH size (Samtec lists FTSH-129-01-L-DH), so this is
  a real ordering code and not an extrapolation.
* **The pinout is transcribed position by position** into `EXPANSION_PINOUT` in
  `examples/alpha15/alpha15_polarfire.py`, from the guide's own diagram, with the guide's
  names mapped onto this design's nets (`PRECISION_DACn` to `EXP_DACn`,
  `VREF_4V096` to `REF_4V096`, `VCCIO_2V5` to `VDD_2V5`, and so on).
* **`exp_ioa` becomes 5 differential signals and `exp_iob` 8**, both with
  `differential=True` and `net_class="lvds"`. Pin counts are unchanged — 10 and
  16 — because `SignalGroup.pin_count` doubles a differential signal. What
  changes is that `synth.realise_groups` now allocates **true P/N pin pairs**
  and tags `diff_pair`/`polarity`, and `fpga.diff_pair` checks it.

### What the transcription changed that a "same contract" approximation hid

**Sixteen of the 58 positions are ground**, interleaved between the
differential groups: 1/2, 9/10, 13/14, 21/22, 27, 29/30, 39/40, 49/50, 55. On a
1.27 mm header that ground pattern is what makes paired I/O usable at all — it
is the return path for every pair — and an approximation that preserved "the
same signals in a different order" threw away the one part of the pinout that
is load-bearing for signal integrity.

Also recovered: the connector brings out **VCCIO_2V5 (pin 28)** and **12 V
(pin 58)**, neither of which had a declared load. A rail pin with no load is
current that vanishes from the budget, so both now carry an explicitly labelled
estimate (150 mA and 100 mA) — Koheron publishes limits for the 3.3 V, -3.3 V
and 5 V pins only.

### Consequences

* `EXP_IOA`/`EXP_IOB` are on net class `lvds`, which means 100 ohm differential
  geometry and 10 ps skew from the impedance plan. For EXP_IOB at 3.3 V that is
  *routing* intent, not a signalling claim: the I/O standard stays LVCMOS33 and
  the guide documents them as 16 single-ended lines. They are paired pins that
  may be driven single-ended, and routing them as pairs is right either way.
  Expressing that distinction properly would need a non-LVDS differential net
  class, which lives in `bdgen/rules/integrity.py` and was out of scope here.
* The compact FCVG484 variant's two SN74AVC8T245 now map connector lines to
  translator bits by pair: bit *b* of translator *k* is line *8k+b*, which is
  pair *(8k+b)/2*, polarity P for even. A pair is therefore never split across
  two translators, so the two halves cannot end up with different directions.
* Bank assignment is unchanged: 10 IOA on bank 1 at 2.5 V, 16 IOB on bank 9 at
  3.3 V, 48 pins per bank, and FCVG484 is still rejected.
* `alpha15_layout.yaml`'s `expansion` group still says "58 pins in 2 rows of
  29, against our 2x30". It is no longer against anything — that note can go
  when the place-and-route session next touches the file.

---

## D-018 — The RF analogue front end: the topology is Koheron's, the parts are ours

**Status:** accepted
**Date:** 2026-08-30

### Context

Two reference drawings define the analogue front end:

* `references/P+R references/ALPHA15_rf-dac.png` — the AD9747's IOUT2 into an
  amplifier into OUT0, IOUT1 into an amplifier into OUT1.
* `references/P+R references/ALPHA15_adc-afe.png` — per channel: INn, a 1 MΩ
  resistor to ground, an amplifier whose gain `RF_ADCn_RANGE_SEL` sets, a
  single-ended-in / differential-out amplifier with an enable driven by
  `RF_ADCn_EN`, then the LTC2387-18's IN+/IN−. `RF_ADCn_EN` also reaches the
  converter's PD.

Both drawings show the amplifiers as **bare triangles**. There are no part
numbers, no supply rails and no resistor values on either, because Koheron does
not publish the front end. The capture that preceded this one reflected that by
having no front end at all, which is five defects rather than one gap:

1. `RF_DAC_OUT0` wired `J2.1` straight to `U4.69`. The AD9747's outputs are
   complementary **current** sinks. A current source into a coaxial connector
   has no defined output voltage: the level is whatever the far end happens to
   terminate into, and an open cable walks the pin past its ±1 V compliance
   window and the converter out of its own linearity specification.
2. `IOUTnN` carried a 50 Ω resistor bolted onto the end of the DAC block with
   no recorded owner, and was otherwise unconsidered. A current-steering DAC
   steers a *fixed* total current between two legs; unbalanced leg loads bring
   back exactly the even-order distortion the differential topology exists to
   cancel, so this load is not tidiness — it is what makes the specified SFDR
   real.
3. The channel mapping was inverted against the drawing: IOUT1 → OUT0 and
   IOUT2 → OUT1.
4. On the ADC side a single-ended SMA drove a differential SAR input directly,
   with IN− held at VCM through 10 kΩ. That is 6 dB lost before the first bit
   and no common-mode rejection at all.
5. `U40`/`U41`, the ADG419 range switches, hung off the ADC input node
   selecting between two nets that went nowhere useful — and two of their four
   signal pins were wrong. `RANGE_SEL` was on pin 1, which is a switch throw,
   and an analogue tap was on pin 6, which is the logic input. `V-` was tied to
   ground on a switch that has to pass a bipolar signal, so everything below
   0 V was outside the part's signal range.

### Decision

**The topology is read off the references. The devices are a bdgen selection.**
Nothing below is attributable to Koheron beyond the block structure.

| Role | Part | Why |
|---|---|---|
| DAC output buffer, x2 | `U46`, `U47` = **ADA4817-1ACPZ-R7** | 1 GHz, FET input, drives a 50 Ω back-matched line at 250 MSPS |
| ADC input buffer, x2 | `U42`, `U43` = **ADA4817-1ACPZ-R7** | the node behind it is a megohm divider; 2 pA of input bias across 187 kΩ is 0.4 µV, where a bipolar input would be millivolts with a tempco to match |
| ADC differential driver, x2 | `U44`, `U45` = **ADA4940-1ACPZ-R7** | built for driving 18-bit SARs, and it carries the enable pin the drawing shows on that stage |

Both are stock KiCad symbols, so pin numbers, electrical types and footprints
are real and `provisional_pins` is false. That is not incidental. The ADA4817
has a **separate FB pin**, internally tied to the output but brought out so the
feedback network need not share a pad with the output trace, and the ADA4940
brings each summing node out twice, as −IN/−FB and +IN/+FB, for the same
reason. A hand-written five-pin op-amp model loses both, and the loss is
silent: the netlist would still pass every rule.

#### DAC output path, per channel

IOUT2P → `RF_DAC_IOUT0_P`, 49.9 Ω to ground; IOUT2N → `RF_DAC_OUT0_N`, an
identical 49.9 Ω to ground; the buffer non-inverting at gain 2 (499 Ω / 499 Ω)
into a 49.9 Ω series back-match, then the SMA. IOUT1 mirrors it onto OUT1.

The buffer is **single-ended**, taking only IOUTnP, because that is what the
drawing shows: one input line per triangle. A differential-to-single-ended
stage across IOUTnP/IOUTnN would gain 6 dB and cancel even-order products for
free, and it is what most AD974x application circuits do — but it is not what
this board does, and a capture that invents a topology the reference does not
show stops being a capture. The balancing load on IOUTnN is what keeps the
converter balanced; the amplifier is not.

`RSET` on FSADJ went from 10 kΩ to **1.91 kΩ**. IOUTFS = 32 × 1.2 V / RSET, so
10 kΩ is 3.84 mA — 0.19 V across the 49.9 Ω load, a fifth of the level the
output stage is designed around, and 14 dB of signal-to-noise given away at the
first stage. 1.91 kΩ gives 20.1 mA, the datasheet nominal, and 0.998 V across
the load: inside the ±1 V compliance window with 2 mV to spare.

#### ADC input path, per channel

INn → a tapped 1 MΩ to ground (249 kΩ + 562 kΩ + 187 kΩ, 998 kΩ total, 0.2%
off the drawn value), compensated with 20 pF / 9.1 pF / 27 pF so all three arms
share a 5 ns time constant; the ADG419 selects a tap; the ADA4817 buffers it at
unity gain; the ADA4940 turns it into ±3.48 V differential about the
converter's own 2.048 V VCM.

Tap ratios are 0.7505 and 0.18737 — a ratio of 4.005 — so both ranges land
within 0.13% of ±0.75 V at the buffer and one stage-2 gain (4.64 kΩ / 1.00 kΩ)
serves both. Without the compensation capacitors the 187 kΩ arm and a few pF of
tap and switch capacitance roll the ÷4 range off around 100 kHz, which would
read as a beautifully linear and entirely wrong gain.

### The one place this departs from a literal reading of the drawing

The drawing puts the range selection **in the first amplifier's gain**. This
capture puts it in the attenuator ahead of the amplifier. That is arithmetic,
not preference:

* the ADA4817's input common mode runs from −VS to +VS − 2.7 V;
* its total supply may not exceed 10 V.

A ±4 V input at unity gain therefore needs +VS ≥ 6.7 V **and** −VS ≤ −4 V,
which is 10.7 V of supply — past the absolute maximum. No supply pair exists on
which the buffer can accept the ±4 V range directly, so the ±4 V range has to
be attenuated *before* the amplifier whatever the block diagram shows. Given
that, the switch belongs on the attenuator.

Two arrangements were worked through and rejected:

1. **Fixed ÷4 in front, switched gain 1 / 4 in the amplifier.** This is the
   literal reading, made legal by attenuating first. Rejected: it puts the
   divider's 751 kΩ Thévenin noise (111 nV/√Hz) ahead of a ×4 stage on the
   *sensitive* range, which is 12 dB worse than tapping the divider.
2. **Taps at ÷1 and ÷4** — the textbook 1 MΩ front end. Rejected: on the ±4 V
   range the unselected ÷1 tap sits at ±4 V, and with the ADG419 on +5 V /
   −3.3 V that is 0.7 V past its absolute maximum on an off-channel, not merely
   outside its signal range. Hence the top tap at 0.7505 rather than 1.0: on
   the ±4 V range it sits at ±3.0 V, inside the switch's rails.

### Supplies, and what they cost

| Rail | New load | Reason |
|---|---|---|
| `VDD_5V0_ADC` | 2 x 22 mA (ADA4817) + 2 x 2 mA (ADA4940) + 0.1 mA | the ADC front end belongs on the LT3045's 0.8 µVrms rail |
| `VDD_5V0` | 2 x 22 mA (ADA4817) | the **DAC** buffers deliberately do not share the ADC rail |
| `VDD_N3V3_EXP` | 4 x 22 mA + 0.1 mA | the negative rail all four ADA4817 and both range switches need |

The DAC buffers are on `VDD_5V0` rather than `VDD_5V0_ADC` on purpose. Their
supply current is large-signal and follows the output at up to 125 MHz; putting
that on the rail that carries the ADC front end and the 4.096 V reference is a
DAC-to-ADC crosstalk path *through the regulator*, on a board whose entire
purpose is 18-bit acquisition.

`VDD_N3V3_EXP`'s budget went from 650 mA to 800 mA. 650 mA was sized for the
expansion connector alone — Koheron publishes a 500 mA limit on that pin — and
the rail has a second customer now; at 650 mA it sat at 90% of budget with no
margin left for the connector's own stated draw.

The ADA4940 runs on a **single +5 V**, not on a bipolar pair. Its absolute
maximum total supply is 7 V, so +5 V / −3.3 V would destroy it. The consequence
is stated rather than hidden: on 5 V and 0 V each output reaches only 0.27 V
from a rail, and with the common mode pinned at 2.048 V by the converter that
caps the differential swing at ±3.56 V against the LTC2387-18's ±4.096 V full
scale. ±3.48 V is **85%** of full scale, so the front end gives up about 1.5 dB
of the converter's dynamic range. Recovering it needs a small negative rail for
the driver alone, which this board does not have.

### What no rule can check here

`RF_ADCn_EN` drives both the ADA4940's DISABLE and the LTC2387-18's PD, which
is what the drawing shows — both are drawn active low, PD with an overbar and
the amplifier's enable with a bubble. bdgen's `ltc2387_18` model carries pin
*names* and *directions* but no pin **polarity**, so nothing in the rule engine
can confirm that one net serving both is consistent. It is recorded here
instead. The same goes for the ADG419's truth table: which logic state selects
which tap is a firmware fact, and both taps are terminated so either state is
electrically defined.

Two further honest gaps:

* There is **no anti-alias or charge-kickback filter** between the ADA4940 and
  the converter. A series resistor and a differential capacitor is standard
  practice for a SAR driver and the LTC2387-18 datasheet shows one. The
  reference does not, so it is not captured, and the numbers above assume it is
  absent.
* The DAC output is **unipolar** — 0 to +1.0 V at the SMA into 50 Ω, with a
  +0.5 V offset at mid-code — because a current-steering DAC's output current
  only goes one way and the reference shows neither AC coupling nor a
  transformer. If the real board's outputs are DC-centred, the missing piece is
  inside the shield can and the reference does not draw it.

### Consequences for placement

The two RF-DAC shield cans had **zero members** and were unenforced, which the
`alpha15_mechanical` docstring recorded as "contents not modelled in this
capture". They have contents now — `U46`/`U47`, both 49.9 Ω loads, the gain
pair, the back-match resistor and the local decoupling — so both are enforced,
and `preplace_cans` places and locks them inside the measured boxes.

What that fixed is not what one might expect, and the measurement is worth
keeping. Courtyard gaps, seed 0, 120 iterations:

| | DAC cans empty | DAC cans populated and enforced |
|---|---|---|
| `U46` → `J2` | 29.9 mm | **2.17 mm** |
| `U47` → `J3` | 57.6 mm | **2.17 mm** |
| `U4` → `J2` | 0.4 mm | 16.4 mm |
| `U4` → `J3` | 3.1 mm | 16.6 mm |
| layout rule errors | 4 | **2** |

With the cans empty, the parts that drive the SMAs directly — through 49.9 Ω,
as controlled-impedance 50 Ω lines — ended up 30 mm and 58 mm from them, on
three separate seeds. That is the real placement failure, and it only became
visible once the output stage existed to be misplaced. The DAC moved *out* to
about 16 mm in exchange, which is the right trade: `U4` now drives a ~1 V
current node into a FET input inside a can, not a transmission line.

Three consequential edits went with it:

* `alpha15_layout.yaml`'s OUT0/OUT1 anchors now name `U46`/`U47` at 8 mm, with
  `U4` kept at 22 mm — exactly the correction the file already carries for the
  ADC side ("the range-select switch is what the connector feeds, not the
  ADC"). A 10 mm bound on `U4` is not merely hard now, it is unsatisfiable: the
  enforced cans occupy x 6.0–19.9 mm, so `U4`'s courtyard cannot start before
  x 20 and `J2`'s ends near x 4. The measured drawing agrees — it puts the
  10 x 10 mm DAC at x 31–42 mm, about 28 mm from the connector.
* A new `matched` pair on `[[U46, J2], [U47, J3]]` at 1 mm, which is where a
  millimetre buys something. It passes by construction: the can rows sit on the
  SMA pitch, so both are 2.17 mm.
* `preplace_cans` now skips slots that intrude a mounting hole or a standalone
  keepout. `can_dac_out0` starts at x 6.0, y 8.6 and MH1's 8 mm standoff
  keepout reaches x 9.0, y 8.9, so the first slot the shelf-packer handed out
  overlapped it — and these placements are *locked*, so the legaliser could not
  repair it. It surfaced as `layout.keepout: U46 courtyard intrudes keepout
  'MH1' (locked placement)`: a violation the rest of the flow is powerless to
  act on.

The two remaining layout errors are the pre-existing `matched_distance` pair on
`U4`, now failing by 2.30 mm and 1.38 mm against a 1 mm tolerance, down from
8.42 mm and 16.80 mm. They are left failing rather than tuned away: the
declaration is somebody's stated requirement, and the gap is now small enough
to be a placer problem rather than a topology one.

### Consequences elsewhere

* 431 parts and 374 nets, up from 387 and 350. The board is 58% courtyard-full;
  legalisation now sends 296 of 431 components through the nearest-free-space
  fallback, against the 131–159 of 359 the README records, and
  `test_placement_is_legal_and_inside_the_board` failed at 433 parts and passes
  at 431. That test is a coin flip on part count, not a wall, and it is worth
  knowing that the margin is now that thin. The two parts that decided it were
  the ADA4940s' second decoupling capacitors, which the ADA4940 datasheet does
  not ask for; both ADA4817 rails still carry the 0.1 µF and 10 pF theirs does.
* `bdgen/library/discretes.py` gained two entries whose `datasheet_attrs` carry
  the numbers this arithmetic rests on — `vs_total_range_v`,
  `input_cm_headroom_v`, `output_headroom_v`, `iq_typ_ma` — so a future check
  can read them instead of trusting this document.
* The README's "known limits" claim that the front end "is modelled only to the
  extent the range-select switch requires" is no longer true.

---

## D-019 — Layer count is derived and checked, not defaulted

**Status:** accepted · *raised while continuing the place-and-route session's work*

### The gap

The carrier board never declared a layer count. It inherited `Board`'s default
of four, while the mezzanine's docstring described the carrier as "four layer"
in prose, in a different file. Two statements of a number nobody had decided,
and nothing in the framework comparing either of them to the design.

That is the same shape as every other defect this project has found: a fact
held in two places with no check between them.

### Decision

`bdgen/layercount.py` derives a minimum from the design. It is not new
engineering — it applies the model already sourced in `alpha15_stackup`:

* **Escape.** At 0.8 mm pitch a 0.45 mm via pad leaves 0.35 mm, which fits one
  0.09 mm trace with 0.09 mm clearance either side — one escaped ball row per
  signal layer per side. Ball rings are measured from the **real pad
  coordinates**, not inferred from pin count; inferring made a 200-pin SO-DIMM
  edge connector look like a 14×14 grid and named it as the reason the carrier
  needed twelve layers.
* **Reference integrity.** Every signal layer needs a plane beside it.
* **Power.** Rails past `RAILS_PER_PLANE` need another plane, because a plane
  split many ways stops being a reference for anything routed over it.

`fab.layer_count` (warning) checks a declared count against the estimate and
names the term that set it.

**Validation:** run against the monolithic board the estimator returns **10
layers, 4 signal**, independently reproducing the hand-derived stackup.

### Consequences

* **Carrier: 8 layers**, declared in `alpha15_carrier.board()` with an
  `alpha15_carrier.stackup()` to match. The driver is *power distribution, not
  escape* — the SoC and DDR4 both left with the mezzanine, and what remains is
  15 rails and 29 impedance pairs.
* `agent._stackup_for` now asks the design's own module for a `stackup()`
  before falling back to `alpha15_stackup`. It previously imported the
  monolithic stack unconditionally, so an 8-layer carrier would have been
  emitted on a 10-layer stack with nothing reporting it.
* **Two open findings** are recorded below rather than silently resolved.

### Open: the monolithic board's own stackup may be two layers short

The estimator wants **14** for the monolithic board; the declared stack is 10.
The stackup's note says the used banks "sit in the outer rows" and that four
signal layers reaching eight ball rows is "enough for the banks in use". The
pin assignment disagrees: 19 signals sit at rings 8–10, among them `DDR_A10`,
`DDR_A11`, `DDR_A16`, `DDR_BA0`, `DDR_BA1`, both SGMII pairs and
`MSS_REFCLK_IN_P/N`. These are MSS balls, clustered near the die centre by the
package, not by any choice made here.

Two resolutions, and this is a call for a human:

1. **14 layers.** Honours the stackup's own "no via-in-pad" constraint.
2. **Keep 10 and accept via-in-pad** for the deep MSS balls, which is what
   Microchip's own reference boards do for this package.

Nothing is changed until that is decided. The estimator's radial ring model is
a bound rather than a routing proof — a corner ball at ring 10 has a shorter
path out than a mid-edge one — so option 2 may well be right.

### Open: the mezzanine's six layers are not enough

`alpha15_mezzanine.board()` declares 6. The estimator gives the **same answer
as the monolithic board**, and the reason is simple: escape demand is a
property of the package, and the mezzanine carries the two hardest parts on the
board — the FCVG784 and the DDR4 — on a card of 67.6 × 30 mm rather than
102 × 99. Nothing about the split reduces the escape problem; it concentrates
it. Six was never going to be enough, and the answer moves with whatever is
decided above.

---

## D-020 — `_pull_to_parents` was making the board worse, and said so

**Status:** accepted · fixes the U28 stranding the P&R session reported

### What was reported

"U28's decoupling group is still stranded ~90 mm away even with the widened
pull-back radius — the actual cause is the legalizer's overlap-eviction search
moving the parent 73 mm instead of the much-cheaper option of nudging the small
aux parts."

The diagnosis was reasonable and it was not the cause.

### What it actually was

`_pull_to_parents` returned **`improved_mm: -854.36`** — a net *loss* of 854 mm
of aux-to-parent distance, from a function whose docstring promised it "can
only reduce the distance, never break legality". The number was in the return
value on every run. Nothing read it.

The cause: a part can be both aux and parent. The pipeline feeds declared
`Proximity` constraints into the same attraction term as aux ownership, so U28
— a regulator — is aux to the load it feeds and parent to its own output bulk.
Ordered by size, its capacitors were pulled to it first and it was pulled 50 mm
away afterwards. **C50 and R6 never moved a micron and still ended up 50 mm
from the part they decouple.** The per-move acceptance test only ever asked
whether the moved part got closer to *its* parent, so nothing in the loop could
see the damage.

### Decision

* Order by **depth in the association forest**, roots first, then by size.
* Acceptance nets off `child_cost` — what the move costs the children the part
  carries — so ordering alone is not relied on.
* `_free_space_search` scores candidates by **cost rather than distance**, and
  may evict blockers strictly cheaper than the part being placed (area-weighted,
  never locked, depth-limited to one displacement).
* An evicted part re-searches **around the parent it serves**, not around the
  spot it was pushed out of. Without this the eviction path is association-blind
  in precisely the way `_pull_to_parents` exists to undo.

### Scope of what follows

**These numbers are measured at `stop_after="legal"`.** That was not stated when
they were first written, and it matters: the constraint stage runs afterwards
and was undoing most of it. See D-023, which found the same defect twice more
in stages this entry does not cover. This entry is correct about the legaliser
and says nothing about the board that actually comes out of the pipeline.

### Measured at the legalisation stage, three seeds

| | baseline | after |
|---|---|---|
| aux→parent median | 6.34 mm | **5.17–5.27 mm** |
| aux→parent mean | 14.48 mm | **6.85–7.13 mm** |
| aux→parent **p90** | 37.17 mm | **10.81–11.85 mm** |
| within 2 mm | 2% | **6–8%** |
| HPWL | 14400 mm | **11796–12642 mm** |
| free-space rescues | 171 | **115–123** |
| still overlapping | `['Y1']` | **`[]`** |
| U28 → its group | 7–13 mm | **2.6–4.8 mm** |
| `improved_mm` | **−854.36** | **+1331.15** |

### The guard

`test_aux_pull_never_makes_association_worse` asserts `improved_mm >= 0`, and
`test_aux_pull_orders_parents_before_their_children` asserts the forest
ordering. The second test builds its forest from ownership pairs **plus
declared proximity**, because against ownership pairs alone no part is both aux
and parent — it would have passed against the bug.

### The class of error

A function reported its own failure as a return value, in provenance, on every
run, for the whole life of the bug. The lesson is not "add a metric" — the
metric existed. It is that **a metric nothing asserts on is decoration**.

---

## D-021 — An LDO belongs to the domain it feeds, not to "power"

**Status:** accepted · resolves the U6/U30 finding

### The finding, as reported

"U6/U30 analog-power domain separation at 0.2 mm against a 15 mm requirement —
the one I flagged as worth a real look."

### It is not a placement failure

U30 is an **LT3045**: 500 mA, ultralow noise, ultrahigh PSRR — a *linear*
regulator whose only load in the whole design is U6, the precision reference
DAC. Two requirements apply to that pair and they contradict each other:

* `auto_load_proximity` puts every regulator beside the load it serves.
* `domain_separation(analog, power, 15 mm)` holds the power domain away from
  the analogue front end.

Nothing a placer can do satisfies both, and 0.2 mm is the first one winning —
correctly. Putting an ultralow-noise LDO 15 mm from its load is the one
arrangement that wastes the part.

### What was actually wrong

`_DOMAIN_HINTS` classified anything matching `"ldo"` or `"regulator"` as
`power`. The function's own docstring says the rule is "analogue furthest from
the **switcher**" — and a linear regulator is not a switcher. It has no
switching return current, which is the entire thing domain separation exists to
keep away from analogue. The requirement in the YAML says the same in prose:
"the analogue front end and the **switching regulators** are the two things on
this board that must not share space."

Three statements of the intent, all agreeing, and the implementation
disagreeing with all of them.

### Decision

* `power` now matches switching topologies only — `buck`, `boost`, `pmic`,
  `dc-dc`, `switching`, `load switch`, `inductor`. `"ldo"` and the bare word
  `"regulator"` are gone from the list.
* A linear regulator inherits the domain of what it feeds, looked up from
  `Rail.kind` and `Rail.source_ref` rather than guessed from a description
  string — the design already records both.

**Result:** U26, U27, U28, U30 — the four analogue LT3045s — are `analog`.
U20, the MCP16502 switching PMIC, stays `power`. The separation requirement now
means what its note says it means.

### Consequences

* Domain separation also feeds *clustering*, via `partition_domains`, so this
  changes where the analogue LDOs are placed and not merely how they are
  scored. That is the intended effect: they should cluster with the converters
  they supply.
* The requirement itself is unchanged. It was right; the classification under
  it was not.

---

## D-022 — The `layout.between` failures were a symptom; the joint-move search was removed

**Status:** accepted · closes the second reported placement bug

### What was reported

"`layout.between` still fails on 2 of 3 seeds (Y1/U5 deadlock: each needs the
other to move first). Needs a joint two-part move in `feasibility.py`, which
currently only searches one part at a time."

### What was built, and then taken out again

A joint two-part search (`enforce_pair`) was written to exactly that
specification: shortlist positions for the first part *without* requiring it to
improve, run the ordinary single-part search for the second against that
provisional board, and accept only if the pair improves together.

It was then removed, for three reasons found by measuring it:

1. **`between` no longer fails.** Across seeds 0, 1 and 2 it is satisfied on
   all three. The repair stage now *refuses* moves that would break it —
   "skipped Y1: would introduce layout.between" — which is the opposite
   problem from the one reported. The cause was D-020: with the association
   damage repaired, legalisation hands the constraint stage a much better
   starting layout.
2. **It never fired.** Zero joint moves accepted across all three seeds.
3. **It was expensive.** Run ungated it took the constraint stage from 99 s to
   **389 s** and accepted nothing. Gating it to a violated `between` brought
   that back to 86.5 s — by never invoking it.

An attempt to build a synthetic deadlock to prove the function worked failed:
`enforce_part` already displaces intruders itself, so both single-part searches
solved the case independently. That is worth recording, because it suggests the
"each needs the other to move first" deadlock is harder to reach than the
report assumed.

### Decision

Removed — 158 lines, returning `feasibility.py` to its original 900. The
project's own `rule-auditor` discipline says a check that never fires is
equivalent to not existing; the same holds for a repair. Shipping a fix that
has never executed, for a bug that something else fixed, would misreport both.

### What remains

The surviving constraint errors are all `layout.proximity` and
`layout.matched_distance`, not `between`:

| seed | errors | total |
|---|---|---|
| 0 | Y1–J7 63.3 mm (bound 6), U5–J6 42.0 mm (bound 25), 2 × matched | 134.3 s |
| 1 | Y1–J7 18.4 mm (bound 6) | 107.2 s |
| 2 | Y1–U5 30.1 mm (bound 10), U5–J6 42.1 mm (bound 25), U11–U32 13.2 mm (bound 6) | 127.3 s |

All three are faster than the 170.5 s baseline. **Y1 is in the failing pair on
every seed**, which points at the requirement or the anchoring rather than at
the search, and is the next thing worth looking at.

---

## D-023 — The same defect, in three stages: a moved part orphans what it carries

**Status:** accepted · supersedes nothing · **corrects the scope of D-020**

### What D-020 missed

D-020 fixed `_pull_to_parents` and measured the result at `stop_after="legal"`.
The pipeline does not stop there. Measured across the stage boundary:

| | after legalise | after constraints |
|---|---|---|
| aux→parent median | 4.99 mm | **9.76 mm** |
| aux→parent p90 | 11.93 mm | **51.81 mm** |
| aux→parent mean | 7.54 mm | **18.76 mm** |
| L1 → U20 | 11.6 mm | **50.0 mm** |

The constraint stage was undoing nearly all of it. D-020's numbers were true and
the board they described was not the board being emitted.

### The mechanism, and why three hypotheses were wrong first

The constraint repair relocates parts. Every part it relocates may be a parent,
and the aux group stays where it was. Three stages do this independently:

| stage | what it optimises | what it silently costs |
|---|---|---|
| `_pull_to_parents` | the moved part's own distance to its parent | that part's children — D-020 |
| `enforce` / `enforce_part` | one constraint's penalty | the mover's children |
| the same, displacing intruders | making room | **the victims' children** |

The third is the one that mattered and the last to be found. **U20 is named by
no constraint in the entire requirements file**, so it can only ever move as
collateral — shoved aside for someone else's repair, 38.6 mm, leaving all 26 of
its aux behind. Rehoming the *mover's* children could never reach it.

Recorded because the route there was three wrong turns:

1. *Victims land association-blind* — plausible, `_free_spot` even has an
   unused `near=` argument. Measured: 9.86 → 9.76. Nothing.
2. *L1 loses a race for space among U20's 26 aux* — added loop-critical
   ordering. Measured: 6.21 → 6.20. Nothing; L1 was never in the race.
3. *The mover orphans its group* — correct, and worth 9.76 → 6.21, but only
   part of it.

Both wrong turns came from reading the call graph and reasoning about what
should happen. Both right ones came from tracing every call to `_place`. The
diagnostic signature was already written down in D-020 in as many words --
"C50 and R6 never moved a micron and still ended up 50 mm from their parent" --
and when L1 showed the identical signature, two more rounds went by before
anyone traced it. **A part's distance to its parent changing while the part
does not move means the parent moved.** There is no other explanation, and it
should be the first check every time.

### Decision

`_rehome_children(ctx, layout, ref)` — after *any* part is placed by the
constraint stage, mover or victim, its aux group is offered the closest legal
position to it and takes it only if that is an improvement. Runs before the
caller's accept test, so a rejected repair reverts the children too. Moving the
block rather than the chip is what a person does, and unlike charging the move
for orphaning, it does not block legitimate repairs.

Children are served loop-critical first, because the order *is* the allocation
when 26 parts compete for the few positions beside one PMIC. The distinction is
read from the netlist, not a table: **a child joined to its parent only by a
declared rail is bypass; a child joined by anything else — a switching node, a
feedback divider, a sense line — is in a loop whose area matters.** What that
picks out is the check on the rule: U20's four switching inductors, U4's
`DAC_FSADJ1`, and the whole of U5's PLL loop filter.

### Measured

| | legalise | before | after |
|---|---|---|---|
| median | 4.99 mm | 9.76 mm | **5.07 mm** |
| p90 | 11.93 mm | 51.81 mm | **11.64 mm** |
| mean | 7.54 mm | 18.76 mm | **7.03 mm** |
| L1 → U20 | 11.6 mm | 50.0 mm | **6.8 mm** |

The constraint stage no longer costs association anything; on p90 and mean it
now marginally improves it, and L1 ends closer to its regulator than
legalisation left it.

### Ablation, and a methodology correction

| config | median | p90 | mean | L1 |
|---|---|---|---|---|
| both | 5.07 | 11.63 | 6.94 | **6.8** |
| no victim-rehoming | **4.84** | 11.62 | **6.47** | 11.6 |
| no loop ordering | 5.12 | **12.20** | 7.18 | 11.6 |

These differences were first dismissed as run-to-run noise, on the strength of
two earlier numbers that disagreed. **That was wrong: three identical runs are
byte-identical, and the pipeline is deterministic at fixed seed.** The two
disagreeing numbers came from different scripts at different points in a
sequence of edits and were never a controlled comparison. Calling that
nondeterminism would have justified ignoring real signal, which is a worse
error than the sloppiness that produced it.

So the trade is real and is taken deliberately: victim-rehoming costs 0.23 mm
of median and 0.47 mm of mean across 356 mostly-decoupling associations, and
buys 4.8 mm on the output inductor of a 6 A buck. Loop area on `SW_1V05` is
where millimetres become radiated emission; spread across bypass capacitors is
not. Both stay.

### Still open

`R46` sits 19.3 mm from U4 **at both stages**, so it is upstream of everything
here. It is correctly associated and correctly flagged loop-critical -- it is
the AD9747's full-scale-adjust resistor, which sets the DAC's output current --
and legalisation is not bringing it home. The R46/L1 domain-separation finding
is therefore only half closed.

---

## D-024 — Ten layers with via-in-pad, not fourteen

**Status:** accepted · resolves the question left open in D-019

### The question

D-019's estimator put the monolithic board's minimum at 14 layers against a
declared 10. The stackup claims four signal layers reach eight ball rows,
"enough for the banks in use"; the pin assignment disagrees, with 19 signals at
ball rings 8-10 — `DDR_A10`, `DDR_A11`, `DDR_A16`, `DDR_BA0`, `DDR_BA1`, both
SGMII pairs and `MSS_REFCLK_IN_P/N`. Those are MSS balls, placed near the die
centre by the package, not by anything this design chose.

### What decides it is not the layer count

It is the via aspect ratio the layer count forces, at the 0.20 mm escape via
the BGA geometry already requires:

| stack | finished thickness | aspect ratio |
|---|---|---|
| 10 (declared) | 1.60 mm | **8.0 : 1** |
| 12 | ~1.97 mm | 9.8 : 1 |
| 14 | ~2.34 mm | **11.7 : 1** |

8:1 is ordinary. 11.7:1 is an advanced plating process. So the 14-layer route
avoids one non-standard process (via-in-pad) by requiring another (deep-barrel
plating), and the three ways out of that each cost more than the problem: a
larger drill closes the 0.35 mm escape channel that fits exactly one 0.09 mm
trace; thinner dielectrics invalidate every solve in `impedance_plan()`;
buried vias add cost and lead time.

### Decision

**Ten layers, with filled-and-capped via-in-pad under the FCVG784.** Declared
as `via_in_pad: true` on the board, not in the stackup, because it is a process
choice and the thing it changes is what the layer count has to be.

### What this does to the escape model, and what it does not

With the via inside the pad there is no dogbone and no channel at the ball, so
every ball reaches every layer directly and **ring depth stops gating
anything**. The "one escaped row per signal layer per side" figure was
arithmetic about dogbone geometry and does not survive the change.

`bdgen.layercount` therefore **withdraws the escape term rather than satisfying
it**, and says so in the driver string. What actually gates escape under
via-in-pad is how many routes fit radially between via antipads at the package
perimeter, per layer — a real constraint that is **not modelled here**. Doing
it properly needs antipad geometry and a per-layer channel count; inventing a
number would be worse than reporting the gap. With the escape term withdrawn
the minimum falls to 8, set by power distribution, and 10 is declared.

`alpha15_stackup`'s docstring, which explicitly ruled via-in-pad out, is
corrected in place rather than left to contradict this.

### Not confirmed with the fabricator

Deliberately, and it should not be forgotten. The only vendor capability data
in the project is PCBWay's downloadable KiCad-7 DRC template, whose own header
says it **tops out at 4 layers** and that its numbers are "the closest
available floor, not a confirmed 6/10-layer capability". Every rule in
`bdgen/rules/fabrication.py` runs against that 4-layer floor as a proxy.

So this decision is taken on engineering grounds and is **quote-dependent**.
Before fabrication, one question covering all three together, because they
interact: 10 layers, 0.20 mm via at 8:1 with 0.09 mm trace and space, and
filled-and-capped via-in-pad under a 784-ball 0.8 mm-pitch BGA.

---

## D-025 — Routing: what the first end-to-end run found

**Status:** accepted · first routed board · **routing is 56% complete, not done**

### The loop is closed for the first time

`kicad_pcb` emitted no tracks and no vias. The router's entire output went
nowhere, so every routing result before this was self-reported and no copper
had ever been checked by anything outside bdgen. `build_pcb`/`write_pcb` now
take a `RouteResult` and emit `segment` and `via` records under the same
`BOARD_ORIGIN_MM` transform the footprints get — an origin slip there would put
every track exactly 25 mm from its pads and read as hundreds of unconnected
items rather than as an offset.

### Three rules-file mismatches, found one at a time, all avoidable

DRC on the first routed board reported **1324 violations**. Almost none were
routing:

| fix | violations |
|---|---|
| first run | 1324 |
| write the `.kicad_pro` so the real rules load | 732 |
| align the Default net class to the escape clearance | 227 |
| route inner layers at 0.10 mm | **281 against the vendor's own rules** |

1. **No project file.** Design rules live in the `.kicad_pro`; only the
   `.kicad_pcb` was written, so KiCad judged 0.09 mm tracks against its stock
   0.2 mm default. ~600 violations, entirely an artefact of the harness.
2. **A 10 µm disagreement.** `net_classes` floored Default at 0.1 mm via an
   unexplained `max(clear, 0.1)`; the router routes at 0.09. 501 via-to-via
   violations over 10 µm, on copper built to the declared geometry throughout.
   The intent behind the floor was sound — 0.09 mm is *exactly* PCBWay's
   tightest published trace/space, so the escape has no margin — but a uniform
   grid has one board-wide clearance and cannot honour a per-class value. What
   the margin actually wants is **region-aware clearance**, tight only under
   the BGA, which needs a non-uniform grid the router does not have.
3. **Inner-layer track width.** PCBWay allow 0.09 mm on *outer* layers and
   require **0.10 mm on inner**. The router used 0.09 everywhere, so 199
   inner-layer traces were 10 µm under minimum — and `write_project` can only
   express a single global `min_track_width`, so DRC structurally could not
   report it. Found only by running the vendor's own `.kicad_dru`.
   `DEFAULT_TRACE_MM` is now 0.10, which satisfies both layers and still clears
   the escape: 0.10 + 2 × 0.09 = 0.28 mm inside a 0.35 mm channel. Cost: 1.7 pp
   of completion. Worth it for copper that is buildable.

**The lesson is the count.** Three vendor numbers re-typed into
`write_project`, each drifting, each found separately, when the vendor's own
rule file was in `references/` the whole time. Copying it next to the board is
now the check — it carries per-layer rules the project file cannot express, and
it would have caught all three on the first run.

### What the vendor's rules say now

| finding | n | owner |
|---|---|---|
| `hole_clearance` — via spacing 0.54 mm, needs 0.579 mm | 206 | router |
| `annular_width` + `drill` — the `Pad Size` rule | 53 | **footprints**, pre-existing (J11 et al.) |
| `copper_edge_clearance` | 18 | router |
| `shorting_items` | 2 | router |
| `solder_mask_bridge` | 2 | footprints/router |

`Pad Size` is conditioned `A.Type == 'Pad' && A.isPlated()`, so those 53 are
component through-holes, not vias — the J11 annular-ring call, now properly
surfaced rather than hidden by a looser transcription.

The via figure is exact: at 0.54 mm centres, pad radius 0.225 + drill radius
0.100 leaves 0.215 mm hole-to-copper against a required 0.254 mm. Different-net
vias need **0.579 mm**.

### The BGA is the bottleneck, and it is not placement

Asked whether components should move to help routing, the measurement says no:

```
failed nets touching U1:  126 of 168  (75%)
U1 signal nets: 193 routed 68, failed 125 (65%)
```

Component positions cannot change what happens inside a 784-ball footprint.
The docstring attributes this to the 0.08 mm escape channel being
unrepresentable on a 0.19 mm grid. **That is not what is happening.** A via at
a ball centre is legal — tested, 120 of 120 signal balls — and the router
places **zero**. A* prefers lateral travel on L1 until the channels fill and the
inner balls are walled in, which produces the same symptom from a different
cause.

Nor is it via price. The sweep above peaks at via=6.0 (adopted, +3.1 pp, +16
BGA nets) and at via=1.0, where a layer change is nearly free, U1 still routes
only 70 of 193.

**So the remedy the docstring asks for is right and its reasoning is not.** What
is needed is a fanout pass that reserves escape sites on the package's own
lattice *before* general routing consumes them. Greedy per-net placement fills
the ball field in arrival order however cheap vias are. Via-in-pad — now
declared on the board, D-024 — makes such a pass simple, because the via sits
at the ball with no dogbone offset to fit.

### Not done

Routing is **56% complete**. This is a first light, not a result. In order of
value: the fanout pass (75% of failures), via spacing 0.579 mm (206
violations), the board-edge keepout (18), the 2 shorts. Placement is not on
that list.

---

## D-026 — Routing is algorithm-limited at ~56%, and every cheap lever is spent

**Status:** accepted · **confirms D-024** · closes the first routing investigation

### Four hypotheses, four measurements, one survivor

The BGA carries 75% of routing failures (126 of 168 failed nets touch U1; 125
of 193 U1 signal nets fail). Each plausible cause was tested rather than
argued:

| hypothesis | test | result |
|---|---|---|
| a via cannot be placed at a ball | `via_legal` at each signal ball | **legal, 120 of 120** |
| the router will not pay for a via | sweep 12 / 6 / 3 / 1 | peak 56.3% at 6; **52.9% at 1** |
| via-in-pad is missing | count in-pad vias | **already 172 of 451 (38%)** |
| too few signal layers | route the same placement on 14 layers (6 signal) | **55.7% vs 56.3% — no gain** |

None of them is the constraint. Escape *works*: balls leave the top layer, 38%
of them straight through their own pad. Adding layers, cheapening vias and
reserving sites all fail to move the number.

### What that leaves

The algorithm. This is a greedy Lee/A* router with capped rip-up, and its own
docstring says why the cap exists: *"the greedy scheme has no congestion
history, so a second round evicts nets it has already re-routed once."* More
rip-up measured **worse**, not merely slower. A router with no congestion
history cannot negotiate for a contested resource; it can only take it or fail.
At ~56% on a board this dense, that ceiling is what is being measured.

Getting substantially past it needs **negotiated congestion** (PathFinder;
McMurchie & Ebeling, FPGA'95) — the option the docstring records as rejected
because its intermediate states are illegal and a run stopped early reports
nothing usable. That trade now looks different: a graceful-degradation router
that degrades to 56% is worth less than a negotiating one that must run to
completion.

### The corrected via-in-pad picture

An earlier measurement here reported "0 vias land on a U1 pad" and was wrong:
it used a 0.05 mm threshold against a 0.19 mm grid cell, tighter than the
router's own resolution. The router has always counted in-pad vias correctly
(`base_occ[la, gy, gx] != -1`) and 38% of signal vias are in-pad.

Its note on them is now **stale in the opposite direction** — it says "the
stackup notes say ten layers were chosen to avoid via-in-pad", which D-024
reversed. Those vias are no longer deviations to be warned about; they are the
declared escape mechanism.

### Two real faults this surfaced, neither about completion

* **84 layer changes crossed a reference-plane boundary with no stitch via.**
  The return current has no path at those transitions. That is a
  signal-integrity fault, not a routing statistic, and it is independent of
  whether the net completed.
* **206 hole-clearance violations**: different-net vias at 0.54 mm centres
  leave 0.215 mm hole-to-copper against PCBWay's 0.254 mm. They need
  **0.579 mm**. One constant, exactly computed.

### D-024 is confirmed, not undermined

10 layers with via-in-pad was the right call and the 14-layer experiment says
so: two more signal layers buy nothing measurable. The aspect-ratio argument
against 14 layers (11.7:1 against 8.0:1) therefore never has to be weighed
again on routing grounds.

---

## D-027 — The router had no hole-clearance term, and the completion figure was fiction

**Status:** accepted · **corrects the headline number in D-025 and D-026**

### One missing rule, in two places

A fabricator checks a drilled hole against *unassociated copper*, not only
copper against copper. PCBWay's own file states it:
`(constraint hole_clearance (min 0.254mm))`. The router had no term for it, in
either of the two places it applies:

| derivation | had | needed | short by |
|---|---|---|---|
| `via_pitch_cells` — via to via | `via_pad + clearance` = 0.54 mm | `pad/2 + drill/2 + 0.254` = 0.579 mm | 39 µm |
| `pad_radius` — via to pad | `(via_pad − trace)/2` = 0.16 mm | `drill/2 + 0.254 − pad_grow` = 0.214 mm | one cell |

`via_drill_mm` was not even a `RouteGrid` parameter, so the term could not have
been written. Both are fixed and the vendor's 0.254 mm is sourced from the file
in `references/`, not assumed.

### Via pad 0.45 → 0.42 mm

Fixing the pitch at a 0.45 mm pad forces 0.579 mm, which rounds up to 4 grid
cells (0.76 mm) and coarsens the via lattice by a third. At 0.42 mm the
requirement is 0.564 mm and still fits 3 cells. Measured, same placement:

| via pad | completion | BGA nets | hole_clearance |
|---|---|---|---|
| 0.45 | 53.2% | 71/193 | 47 |
| **0.42** | **56.3%** | **84/193** | 48 |

The smaller pad is better on every axis, and it widens the BGA escape channel
from 0.35 to 0.38 mm at the same 0.8 mm ball pitch. The cost is annular ring,
0.125 → 0.110 mm — inside PCBWay's stated via minimums (pad ≥ 0.35 mm,
hole ≥ 0.2 mm), less tolerant of drill wander. **Part of the same quote
conversation as via-in-pad and the 8:1 aspect ratio (D-024); revert to 0.45 mm
and 4-cell pitch if the fabricator objects, at a cost of ~3 pp completion.**

`ESCAPE` and `DEFAULT_VIA_PAD_MM` are both set, so the design and the router
cannot drift — which is the failure mode that produced three false DRC readings
earlier in this session.

### The honest completion figure is 44.6%, not 56.3%

| | completion | BGA nets | DRC total | hole_clearance |
|---|---|---|---|---|
| as first reported | 56.3% | 84/193 | 281 | 206 |
| **with both terms enforced** | **44.6%** | **46/193** | **80** | **1** |

Every earlier number was measured against copper that violated the
fabricator's hole-clearance rule in 206 places. Correcting it costs 11.7 pp,
and that is not a regression — it is the first figure that means anything.
Enforcing the inner-layer track width cost another 1.7 pp for the same reason.

**Routing completion is 44.6%.** Anything quoted above that was measured
against rules the board does not have to obey.

### What the remaining 80 are

| finding | n | owner |
|---|---|---|
| `annular_width` + `drill_out_of_range` (`Pad Size`) | 53 | **component footprints** — J11 et al., a human call |
| `copper_edge_clearance` | 18 | router — no board-edge keepout |
| `shorting_items` | 4 | router |
| `solder_mask_bridge` | 4 | footprints/router |
| `hole_clearance` | 1 | router |

Router-attributable: **27**, down from a nominal 1324. Two thirds of what
remains is footprint geometry that was always there and was hidden by a looser
transcription of the vendor's rules.

### Still open, unchanged by this

**84 layer changes cross a reference-plane boundary with no stitch via** — the
return current has no path at those transitions. Independent of completion, and
a signal-integrity fault rather than a statistic. Untouched.


---

## D-028 -- The mezzanine gets eight layers at 1.0 mm, not the monolith's stackup

**Status:** accepted -- resolves a gap cited in code before it existed here

### The constraint that decided it

A 200-pin SO-DIMM card is 1.0 mm thick -- JEDEC, the socket's contact gap, not
a design choice. Ten layers at 1.0 mm leaves 0.072 mm dielectrics, at which
50 ohm microstrip needs a **0.093 mm** trace -- under PCBWay's 0.10 mm
inner-layer floor found in D-027. Ten layers is not manufacturable on this
card at the impedance the netlist declares.

Eight layers at 1.0 mm gives 0.103 mm dielectrics and 0.151 mm traces,
comfortably clear. The thinner card also *helps* where the monolith
struggled: via aspect ratio is **5.0:1** against the monolith's 8.0:1, so the
0.20 mm escape via has real margin here it never had at 1.6 mm.

### Decision

`alpha15_mezzanine.board()` declares 8 layers; `alpha15_mezzanine.stackup()`
and `impedance_plan()` are the module's own, not the monolith's -- before this,
`agent._stackup_for` had no `stackup()` to find on this module and would have
emitted the mezzanine on the monolith's 1.6 mm / 10-layer stack. `via_in_pad`
carries over from D-024: same package, same escape mechanism.

### Consequence

The two split boards now have three different stackups between them
(monolith 1.6 mm/10L, carrier 1.6 mm/8L, mezzanine 1.0 mm/8L), each forced by
its own physical constraint rather than copied from whichever board was built
first. `test_declared_layer_counts_are_checked_against_the_design` verifies
the rule fires against a synthetic under-declared board rather than the
current mezzanine, so it keeps testing the failure mode even after the design
that originally triggered it was fixed.

---

## D-029 -- JTAG: kept the real part, found two router bugs looking for a fix, ruled out the wrong lever

**Status:** accepted -- J11 stays FTSH-110-01-L-DV-K -- all five TAP nets route

### The question, and the answer that didn't stick

Whether J11 belongs on the board at all was raised, since PCBWay's 0.25 mm
annular-width minimum has no stock 1.27 mm through-hole footprint that clears
it -- the arithmetic: a 1.15 mm pad at 0.65 mm drill hits 0.25 mm annular but
leaves only 0.12 mm pad-to-pad clearance at 1.27 mm pitch, against a 0.09 mm
floor -- roughly 30 um of margin either way and none to share. A 2.54 mm swap
was built and verified (0.35 mm annular, 0.84 mm clearance, real margin on
both) with an explicit placeholder MPN rather than an invented one.

**Decision, reversed the swap:** keep **Samtec FTSH-110-01-L-DV-K** at
1.27 mm. J11's 20 `annular_width` violations are accepted as open and
quote-dependent -- the same status as the via-in-pad and aspect-ratio
questions in D-024 -- rather than solved by changing the part. Checking the
official connector diagram (`ALPHA15_connectors.png`) found no JTAG header
documented among the real board's external connectors at all; that question
is unresolved and is not what this entry settles.

### The requirement that mattered: routed, not just wired

"JTAG must be routed to the MPFS" is different from "JTAG is in the
netlist" -- the five TAP nets were already connected, and two of them failed
to route on the carrier. Chasing that surfaced two real router bugs, both
pre-existing, neither related to J11:

**1. A pad's own local rotation was never read.** Only the *footprint
instance's* placement rotation decided whether to swap a pad's width and
height for its obstacle box. An edge-launch SMA's signal pad, authored
rotated 90 degrees in its own frame, got its obstacle box built with the
wrong dimensions -- narrower than the real copper along its true long axis.
That let `RF_DAC_OUT1` route directly across J7's live pad. Fixed by
combining the pad's own rotation with the instance's
(`(pad.rotation + p.rotation) % 360`) at both call sites; six combinations
unit-tested before touching the design.

**2. A non-through pad's own declared layer was never read.** `_layers_for`
picked a layer from the footprint's placement side alone, which is correct
for every ordinary single-sided part and wrong for the handful with real
copper on both faces without a drilled hole -- the SMA's back ground tab, the
card-edge fingers. The true back-side copper was never marked in the
occupancy grid at all, so the router routed straight through metal it did not
know existed. Fixed by reading the pad's own layer set and mirroring it
through the placement flip; `PadRef` gained `layers` and `rotation` fields so
the fix reaches both the obstacle-marking and the terminal-reachability code
paths, not just one.

**Measured effect of both together, carrier board:** shorting_items 9 -> 3,
hole_clearance 3 -> 0, solder_mask_bridge 13 -> 3. All the improvement lands
on J3/J4/J7, the confirmed-real SMA connectors; none of it touches J11 or the
thermal-via footprints, which are separate, already-attributed findings.

### JTAG_TCK, and the lever that does not work

Even with both bugs fixed, `JTAG_TCK` and `JTAG_TRST_N` still failed --
`net_class="default"` routes second-to-last of seven tiers, behind every
high-speed class, so by the time JTAG was attempted the corridor into the
mezzanine interface connector had already congested. Added a `"ctrl"` tier
ahead of `"default"`; got 4 of 5 (`TRST_N` joined `TMS`/`TDI`/`TDO`).

`TCK` alone kept failing. Traced exactly why: it routed successfully once,
was legitimately evicted -- "equal criticality counts as a victim" is the
correct general rule -- to make room for `TMS`, and lost the fight for the
same corridor on retry. **Tested rip-up tuning rather than assumed it would
help, and it made things worse**: attempts=2/victims=2 took the whole board
from 61.1% to 58.3% and JTAG from 4/5 to 2/5, because more rounds let the
eviction cascade run further, not resolve it. This confirms `route()`'s own
docstring finding (48.6/50.8/49.5% across three rip-up settings) generalises
beyond the case it was measured on.

**Fix: `"ctrl_clk"`, one tier above `"ctrl"`, for TCK alone.** A TAP with no
clock does not function regardless of what its other four signals do, which
is a real reason to rank it above its own siblings, not an arbitrary
tie-break. "Never evict something more critical" then protects it without
touching any rip-up parameter. Result: all five TAP nets route, board
completion unchanged at 61.1%, DRC unchanged at 59 -- the fix cost nothing
measurable anywhere else, unlike the rip-up tuning it replaces.

### A third bug, found in passing, deliberately not fixed here

Verifying the `net_class="ctrl"` split was clean (no rail should pick up a
routing-priority class meant for five programming pins) surfaced a real,
pre-existing defect: **`GND` and `VDD_3V3_CLK` are both mislabelled
`net_class="lvds"`.** Two `wire_named()` calls elsewhere bundle a differential
pair's classification into a dict that also carries GND/EPAD/REFGND pins (the
ADC wiring) or the clock IC's `Vcc` power pins -- `Design.net()` applies a
class by `setattr` on the shared `Net` object, last call wins, so GND -- the
single most-connected net on the board, 621 connections -- and a power rail
both ended up sized as 0.181 mm 100 ohm differential traces.

**Not fixed in this pass.** GND's width and routing priority touch nearly
everything on the board; correcting it deserves its own measured pass, not a
drive-by inside a JTAG fix. Recorded here so it is not lost.

### Guard

`test_jtag_clock_outranks_its_own_tap_signals` checks the ranking
relationship and the clean net-class split without paying for a full
place-and-route in the suite; the end-to-end claim (all five TAP nets
actually route) was verified manually, per the numbers above.


---

## D-030 -- "Work on all the routing issues": what was fixed, what was reclassified, what is still open

**Status:** accepted -- follow-on to D-029, closes the routing-cleanup pass

### Fixed: GND and VDD_3V3_CLK's net-class mislabel (flagged, not yet fixed, in D-029)

Two more `wire_named()` calls had the same shape as the bug D-029 found: a
differential-pair classification (`net_class="lvds"`) bundled into a dict that
*also* carried unrelated pins -- GND/EPAD/REFGND in the ADC wiring, the clock
IC's thirteen `Vcc` power pins in the clock generator wiring. Split each call
so the class lands only on the genuinely differential lines (the ADC's
CLK/DA/DB/DCO lanes; the clock generator's OSCin/CLKin/CLKout pairs).

**Measured effect, carrier board:** completion 61.1% -> **64.6%**, DRC 59 ->
57. GND being sized as a 0.181 mm 100-ohm-differential trace instead of its
correct 0.1456 mm default width was costing real routing capacity, not just
carrying a cosmetic label.

### Fixed: JTAG signals evicting each other -- but not the whole problem

D-029 gave TCK its own priority tier (`ctrl_clk`) after it lost a rip-up fight
to TMS. That fixed TCK specifically. It did not fix the general case: the GND
fix above reshuffled routing order enough that **TDI** then failed the
identical way, because TMS/TDI/TDO still shared one "ctrl" tier and were still
free to evict each other.

**Fix:** four of the five TAP signals now get four distinct tiers
(`ctrl_clk` > `ctrl_tms` > `ctrl_tdi` > `ctrl_tdo`). Only `TRST_N` stays on
the shared `ctrl` tier, deliberately -- it is the one TAP signal with a
hardware fallback, a 10 k pull-up to VDD_2V5 holding it inactive by default
even with no drive from the header, so it is the one signal this board can
most defensibly lose a corridor fight it cannot always win.
`test_jtag_tap_signals_cannot_evict_each_other` checks the ranking and the
clean net-class split.

### Found while verifying the ranking fix: it does not guarantee full routing

Tracing why `JTAG_TDI` failed on seed 0 gave: *"ripped up ETH_REFCLK_OE,
FTDI_VBUS_SENSE... ripped up FTDI_3V3OUT, FTDI_RESET_N... FAILED JTAG_TDI:
no path to J14.123."* None of those are TAP signals. TDI's blocker was nets
with no JTAG relationship at all, contesting the same physical corridor into
the mezzanine connector. **No amount of ranking among JTAG's own five signals
touches that** -- it is D-026's routing ceiling restated at a smaller scale:
this router has no congestion history, so it cannot negotiate a resource
contested by unrelated net groups, only take a slot or fail.

This means the earlier report that "all five TAP nets route" was true for the
specific board state it was measured against and not robust -- exactly the
same lesson D-029 drew from the TCK case, learned a second time before it was
generalised properly.

### The real fix: retry placement until the requirement holds, verified every build

Hand-picking a seed that happens to work (seed 2 routes all five) was
rejected on the same grounds as D-029's rip-up tuning: it treats a symptom.
Worse, it is *silently* fragile -- seed 0 itself flipped from 5/5 to 4/5
between two runs in this same session, because of an unrelated, good fix
(the GND net-class correction above). A hand-picked seed is one more
unrelated change away from failing again with nobody noticing.

`pipeline.place_and_route_requiring(design, board, required_nets=(...),
seeds=(...), stack=...)` tries placements in order and returns the first
whose routed nets are a superset of `required_nets`. If none succeed, it
returns the attempt with the fewest missing required nets (completion only
as a tie-break -- a placement with higher overall completion but *more*
missing required nets is a worse answer to the question this function
exists to answer) and reports `satisfied=False` plainly rather than picking
silently.

**Verified on the real carrier board:** seed 0 tried first, `JTAG_TDI`
missing, correctly recorded; seed 1 tried next, all five present, returned.
Two fast unit tests (`test_place_and_route_requiring_retries_until_satisfied`,
`test_place_and_route_requiring_falls_back_to_best_completion`) check the
retry and fallback mechanics against faked `run`/`route` calls, so the logic
is covered without paying for a real multi-minute place-and-route on every
test run.

### Reclassified: the thermal-via violations are not a defect

U35 (TXS02612, WQFN-24-1EP) and U44/U45 (ADA4940, LFCSP-16-1EP) contribute 33
of the carrier's DRC violations -- `annular_width` and `drill_out_of_range`
on the stock footprint's exposed-pad thermal vias. Checking the raw
`.kicad_mod` confirmed these are genuinely `thru_hole` pads (0.5 mm land,
0.2 mm drill), so KiCad's "PTH pad" classification is correct, not a bdgen
parsing error as first suspected.

**But the violation is a DRC-engine limitation, not a design defect.**
PCBWay's `Pad Size` rule (min hole 0.5 mm, min annular 0.25 mm, condition
`A.Type=='Pad' && A.isPlated()`) is written for component leads that need
their own solderability margin. A thermal via under a shared land pad is
functionally a via -- its real copper isolation comes from the 2.45 x 2.45 mm
land it shares a pad number with, not from an annular ring around itself --
and PCBWay's own `via`-classed rule (min hole 0.2 mm, min diameter 0.35 mm)
is comfortably satisfied by this exact geometry. The rule file has no way to
express "except when a plated pad shares a land with a `pad_prop_heatsink`
marker."

bdgen's own `fabrication.py` rule already reasons through this correctly and
excludes heatsink pads with exactly this justification -- running it against
the carrier confirms zero findings on U35/U44/U45. This is independent,
pre-existing evidence the design is fine and the generic DRC engine is
over-applying a rule not written with this case in mind.

**Not fixed, and deliberately not swapped.** A bare-EP footprint variant
exists (`WQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm`, no thermal vias, a solid
`smd` heatsink pad) that would eliminate these 33 violations outright. It was
not adopted: doing so trades a standard, almost-certainly-fine thermal/ground
path for a worse one, to satisfy a DRC rule that is very likely a false
positive against the fabricator's real capability -- the same mistake the
JTAG connector swap made, reversed once already this session. Recommendation:
confirm with the fab that a shared-land thermal-via array is acceptable
(near-certain) rather than change the footprint.

### Investigated, not resolved: Y1's remaining four violations

Y1 (the TCXO_100M oscillator) still reports `shorting_items` and
`solder_mask_bridge` against nearby tracks (`TCXO_100M`, `EXP_IOB4_N`) on
every seed and stackup checked. This was chased further than any other
finding in this pass and did not resolve:

* The real emitted geometry was extracted directly from the board file and
  cross-checked three independent ways (the footprint's own combined
  rotation math, a rendered visual overlay, and exact matching of DRC's
  reported pad positions) -- all agree the true gap between the pad and the
  named track is **0.168 mm**, comfortably clear of the declared 0.09 mm
  clearance floor.
* An isolated reproduction (same pad shape, same track width, the exact real
  net classes carried by TCXO_VC/TCXO_100M, the same declared project rules
  and vendor `.kicad_dru`) does **not** reproduce the violation at that gap --
  it reports clean from 0.10 mm upward.
* `_rotate_pad`'s combined-rotation logic, suspected first, checks out: this
  pad's own 270-degree local rotation and the footprint's 90-degree
  placement rotation cancel exactly (360 mod 360 = 0), and the emitted,
  unrotated geometry matches what the router's internal model already
  assumes.

The mechanism is genuinely unknown. Reported as such rather than closed with
a fix that has not been found -- consistent with this project's own
discipline that an unexplained pass is worth less than a stated gap.


---

## D-031 -- The mezzanine's courtyard overlap was a missing test-harness argument, not a bug

**Status:** accepted -- corrects a finding produced during D-030's follow-on work

### What was reported

Re-verifying the mezzanine with today's fixes applied showed one DRC
violation: `courtyards_overlap` between U1 (the BGA) and J20 (the module
edge fingers), 33.75 mm^2 of overlap that bdgen's own legalizer had already
found and honestly reported (`still_overlapping: ['J20']`) rather than hidden.

### What it actually was

The verification script never passed `constraints=alpha15_mezzanine.
constraints()` to `pipeline.run()`. Without it, `anchor_connectors` cannot
see J20's declared `EdgeGroup(..., flush=True)` and falls back to guessing
its edge from a keyword match on the footprint name -- and worse, J20 never
gets *locked* at all in that path. `anchor_central` then centres U1 (the
largest part, per its own docstring: "the biggest package has the most pins,
the most escape routing and the least freedom") against whatever is already
locked at that moment -- and with J20 not yet locked, U1 has no way to know
a 200-pin connector is about to claim the same board-edge strip.

This is not a new failure mode. `anchor_central`'s own docstring already
describes fixing the identical shape of bug for a different pair of parts
(the mezzanine connector overlapping shield cans on the carrier), and the
fix it describes -- check against everything already locked, search outward
if the centre collides -- is exactly what ran correctly once J20's
constraint was actually visible.

**With `constraints=` passed:** `overlap_mm2` drops to exactly 0.0, J20 is
correctly locked, and `anchor_central` places U1 one millimetre off dead-centre
to clear it -- the "N mm off centre to clear locked parts" case its own
docstring names, working exactly as designed.

### Corrected numbers

| | with the bug (no constraints) | corrected |
|---|---|---|
| courtyard overlap | 33.75 mm^2 | **0.0 mm^2** |
| DRC violations | 1 (`courtyards_overlap`) | **0** |
| completion | 25.1% | 22.6% |
| U1 signal nets failed | 76% | 78% |

The 2.5-point completion drop between the buggy and corrected runs is the
honest cost of a legal placement: U1 shifting 1 mm to clear J20 reshuffles
routing slightly. It is not a regression to explain away -- the buggy 25.1%
was measured against a board with real, unresolved courtyard overlap.

### What is not fixed, and is not this bug

**151 of 193 BGA signal nets (78%) still fail to route.** This is the same
finding D-026 already named on the carrier, worse here because it is worse
here: the mezzanine puts a 784-ball BGA on 67.6 x 30 mm, a fifth of the
carrier's area, and this router has no congestion negotiation to allocate a
contested corridor across unrelated net groups. Nothing in this entry
touches that; it is a placement-legality fix, not a routing-capacity one.

### The lesson

The same mistake as the net-class bugs this session keeps finding, in a
different shape: a fact the framework already knew how to use (the declared
edge-group constraint) had no path into the specific call that needed it,
because the caller -- this time, my own verification script -- did not pass
it. `anchor_central`'s design was correct throughout; the gap was entirely in
how it was invoked.


---

## D-032 -- The carrier's analogue RF chain was mirrored to the wrong edge all session; corrected numbers are worse, not better

**Status:** accepted -- corrects every carrier number reported in D-029 and D-030

### What was wrong

Every carrier place-and-route this session -- D-029, D-030, the published DRC
map artifact -- used `pipeline.run(design, board, seed=N)` with no
`constraints=` argument. `alpha15_carrier.py` declares no `constraints()` of
its own, so `anchor_connectors` had no declared edge to place J2-J7 (the six
SMA connectors carrying the whole analogue signal chain) against, and fell
back to the keyword-guessing path -- the same path `anchor_connectors`'s own
docstring already warns puts the SMAs "on the right... a mirror image of the
real product."

It did exactly that. Without constraints, all six SMAs land at **x = 88.9 mm**
on a 102 mm board -- the right edge. `alpha15_layout.alpha15_constraints()`,
written for the monolithic board, declares `rf_ports` at the **left** edge,
13.9 mm pitch (measured off `ALPHA15_connectors.png` and cross-checked
against mounting-hole clearance -- see the YAML's own note), flush, 180
degrees rotated for true end-launch. Every ref it names -- `rf_ports`
(J2-J7), `bulk_io` (J1/J8/J9/J12/J13), `expansion` (J10) -- still exists on
the carrier with **zero missing refs**, because the split only removed the
SoC/DDR4/PMIC cluster, not the connector shell. The constraints were always
directly reusable; nothing was ever passing them.

### Corrected placement

With `constraints=alpha15_constraints()` applied: J2-J7 land at **x = 1.38
mm**, 13.9 mm pitch exactly, left edge, matching the real product.

### The numbers get worse, and that is the honest result, not a regression

| | wrong (mirrored) placement | corrected placement |
|---|---|---|
| DRC violations | 57-59 | **71-78** |
| new: `copper_edge_clearance` | 0 | **18** |
| JTAG (best seed found) | 5/5 (seeds 1, 2) | **4/5**, no seed among 0-9 fully satisfies |
| Y1 mystery (D-030) | present, 4-7 violations, unresolved mechanism | **absent** on the best seed |

The mirrored placement was not a worse board that happened to measure
better -- it was a **different, wrong board**, and it looked cleaner because
moving the entire analogue section out of its real position incidentally
moved it out of several other things' way too. That is not a property to
keep. D-029 and D-030's specific violation counts, JTAG routing claims, and
Y1 investigation were all conducted against this wrong board; this entry
supersedes those numbers without retracting the mechanisms they found
(the rotation and layer-assignment router bugs, the net-class fixes, the
`ctrl`/`ctrl_clk`/`ctrl_tms`/`ctrl_tdi`/`ctrl_tdo` priority tiers) -- those
are real, general fixes that apply regardless of which placement they were
verified against.

### The new `copper_edge_clearance` findings are the same class as J11 and the thermal vias

All 18 are `Pad ... of J2..J7` at **actual 0.0000 mm** against a declared
0.3 mm minimum -- not a near-miss, the copper genuinely touches the outline.
This is what a flush end-launch SMA *is*: the requirements file's own note
says the connector is placed "against the outline rather than fitted inside
the margin," specifically so "the launch pads" sit at the edge -- a vertical,
inset SMA would put the RF launch in the middle of the copper and force a via
at the highest-frequency point on the board. PCBWay's generic edge-clearance
rule has no exemption for a mounting style where touching the edge is the
point, the same gap as the `Pad Size` rule having no exemption for a
heatsink-shared thermal via. bdgen's own rule set reports zero findings on
J2-J7 for the same reason it is silent on U35/U44/U45: it does not implement
an edge-clearance check to begin with, so there is nothing to false-positive
on the bdgen side, but the KiCad/PCBWay-side finding is real and belongs in
the same "confirm with the fab, do not redesign the mount" bucket as D-024's
via-in-pad question and D-030's thermal-via finding.

### Y1's mystery, resolved by elimination

D-030 chased Y1's `shorting_items`/`solder_mask_bridge` violations to a real,
measured 0.168 mm copper gap that would not reproduce in any isolated,
matched synthetic test -- reported as genuinely unresolved. On the corrected
placement's best seed, **Y1 reports no violations of any kind.** The
mechanism was never found because there was nothing wrong with Y1's geometry
to find: whatever was routing too close to it was a placement-and-congestion
artifact of the wrong (mirrored) board, not a persistent defect. The
extensive verification work in D-030 (confirming the pad's true rotation,
position, and shape against three independent methods) was not wasted -- it
correctly ruled out a real geometric bug, which was the right thing to check
first, and this entry explains why the search then came up empty.

### The real, remaining finding: J14's corridor is congested across net classes, not just JTAG

Tracing `JTAG_TCK`'s failure on the best seed (4) found it failing alongside,
immediately before it in the router's own log: `EXP_IOB7_N`/`EXP_IOB7_P`
(`lvds`), `ETH_REFCLK_P`/`ETH_MDI3_N`/`ETH_MDI1_N`/`ETH_MDI0_P` (`sgmii`) --
all failing to reach J14 or J8 (the mezzanine connector and the Ethernet
jack). LVDS and SGMII rank *above* `ctrl_clk` in `CRITICALITY`, so this is
not TCK losing a priority fight to anything -- nets more critical than TCK
are failing at the same connector for the same reason TCK is. No further
JTAG-tier tuning touches this, because the problem was never JTAG's ranking.

This is D-026's routing ceiling ("this router has no congestion history, so
it cannot negotiate a resource contested by unrelated net groups") showing up
at the connector that carries the entire 143-net carrier/mezzanine boundary,
now visible for what it is because the placement it is being measured against
is finally the real one. `pipeline.place_and_route_requiring()` (built in
D-030 for the JTAG case specifically) still does its job correctly here: it
tried seeds 0-4, found none satisfying, and honestly reported the
fewest-missing attempt (seed 4, `JTAG_TCK` alone) rather than a false
success. Widening the search to seeds 5-9 confirms it is a ceiling rather
than an unlucky draw:

```
seed=5  completion=61.5%  missing=[TMS, TRST_N]
seed=6  completion=63.9%  missing=[TCK, TMS, TRST_N]
seed=7  completion=58.7%  missing=[TCK, TMS, TDI]
seed=8  completion=60.1%  missing=[TMS, TDI]
seed=9  completion=66.0%  missing=[TCK, TMS, TDI]
```

Every one of seeds 5-9 misses **two or more** of the five JTAG nets. Seed 4
(one net missing) remains the best result across all ten seeds tried, and no
seed anywhere in 0-9 clears J14 for all five. Ten independent placements
agreeing that JTAG cannot fully complete there is what a genuine capacity
ceiling looks like, as distinct from a router having a bad day: this is not
resolved by trying more seeds, only by giving the router congestion history
(D-026) or by accepting partial JTAG routing on this carrier as a documented,
open limitation the way J11's annular ring and the SMA edge clearance already
are.

### Consequence for the published artifact

The DRC map artifact published earlier this session was built from the same
`constraints=None` carrier run. It is showing the wrong board. Republishing
with the corrected data is the direct follow-on to this entry.


---

## D-033 -- J14's routing failures are the same fine-pitch escape limitation already documented for the BGA and 0.5 mm parts, not a placement-seed problem

**Status:** accepted -- closes the J14/JTAG open question from D-032

### What was checked

D-032 left an open question: is the J14 (mezzanine SO-DIMM socket) corridor a
hard capacity ceiling, or would a wider seed search find one that clears all
five JTAG nets? Seeds 5-9 were run (`/tmp/jtag_wider.py`) on top of the
already-tried 0-4:

```
seed=5  completion=61.5%  missing=[TMS, TRST_N]
seed=6  completion=63.9%  missing=[TCK, TMS, TRST_N]
seed=7  completion=58.7%  missing=[TCK, TMS, TDI]
seed=8  completion=60.1%  missing=[TMS, TDI]
seed=9  completion=66.0%  missing=[TCK, TMS, TDI]
```

None of the ten seeds tried (0-9) routes all five. Seed 4 remains the best,
missing only `JTAG_TCK`. The TCK failure trace on that seed
(`/tmp/tck_trace2.py`) shows what is actually contesting the connector:

```
FAILED EXP_IOB7_N (lvds):     no path to J14.63
FAILED EXP_IOB7_P (lvds):     no path to U63.8
FAILED ETH_REFCLK_P (sgmii):  no path to J14.25
FAILED ETH_MDI3_N (sgmii):    no path to J8.8
FAILED ETH_MDI1_N (sgmii):    no path to J8.4
FAILED ETH_MDI0_P (sgmii):    no path to J8.1
FAILED JTAG_TCK (ctrl_clk):   no path to J14.121
FAILED VDD_3V3_EXP_SS (default): no path to C8.1
```

`lvds` and `sgmii` outrank `ctrl_clk` in `CRITICALITY` and still fail at the
same connector, immediately ahead of TCK in the router's own attempt order.
Whatever is failing here is failing across every priority tier that touches
J14, which is what sent this investigation to the connector's own geometry
instead of another round of `place_and_route_requiring`.

### What the geometry actually is

`alpha15_carrier.MEZZ_SOCKET` is a 200-position, 0.6 mm-pitch SO-DIMM socket.
Its own comment already recorded that the two physical rows interleave by
half a pitch. Measuring the installed footprint confirms it rather than
assuming it: `SODIMM_200_P0.6mm_Socket_ALPHA15.kicad_mod` has **200 distinct
pad X positions stepping 0.3 mm apart**, spanning 63.3 mm.

`RouteGrid`'s own constants, computed from the same defaults every board in
this project routes with (`trace_mm=0.10`, `clearance_mm=0.09`,
`via_pad_mm=0.42`, `via_drill_mm=0.20`, PCBWay's `hole_clearance_mm=0.254`):

* grid cell = `trace_mm + clearance_mm` = **0.19 mm**
* `via_pitch_cells` = `ceil(max(via_pad+clearance, via_pad/2+drill/2+hole_clearance) / cell)`
  = `ceil(0.564 / 0.19)` = **3 cells = 0.57 mm** minimum centre-to-centre
  spacing between two different-net escape vias (the hole-to-copper rule
  binds here, same as the D-027 finding that first surfaced this constant).

**0.57 mm of required via spacing against a 0.3 mm pad step is a ratio of
1.9.** Two adjacent J14 contacts on different nets cannot both be given an
independent escape via -- there is not room for two via holes between pins
that are 0.3 mm apart no matter which layer, which window size, or which
placement seed is tried. Roughly every other contact can get its own via at
best; the rest have to reach their destination without one (same layer,
routed flat) or lose the fight entirely once a neighbour's via keepout
claims the space -- and *which* contact loses is exactly the kind of
order-dependent outcome that changes from seed to seed, which is why the
specific missing net keeps changing (TCK here, TMS/TDI there, an unrelated
`VDD_3V3_EXP_SS` net there) while the general pattern -- something at J14 or
J8 fails -- does not.

### This is not a new class of problem

`route.py`'s own module docstring already names this mechanism for three
other parts on this board: the DDR4 FBGA-96 (0.8 mm balls), the 0.5 mm-pitch
LFCSP-72 DAC, and the 0.5 mm-pitch uTFBGA-36 PHY -- "the channel between two
escape vias is simply absent, and once a ball has a via the balls behind it
are walled in," calling for "a dedicated fanout generator that places
dogbone vias on the package's own lattice," which does not exist yet. J14's
0.3 mm effective pad step is *finer* than any of those three -- this is the
same limitation, worse, on a connector rather than a chip package.

### Decision

**Stop the seed search.** Ten independent placements already agree, and the
geometry explains why agreement was never going to break: this is a fixed
via-density ceiling set by `via_pad_mm`/`via_drill_mm`/`hole_clearance_mm`
against a 0.3 mm pad pitch, not a search-order or congestion-history problem
the way the earlier JTAG tap-signal eviction bug was. The two levers already
measured and rejected for that bug -- wider search windows (D-026's own
docstring: a 20x window "changed the routed count by exactly zero") and more
rip-up rounds (D-030: made the board *worse*, 61.1% -> 58.0%) -- were never
going to touch this, because neither one changes how many vias physically
fit between two pads 0.3 mm apart.

The real fix is the fanout generator `route.py` already asks for and does
not have. That is a new capability, not a parameter, and is out of scope
here. Until it exists, **J14 (and by the same mechanism, J8's finer RJ45
contacts) join the DRC-engine-limitation bucket from D-032 and D-030**:
a small number of specific nets at these connectors -- most often one JTAG
tap signal, sometimes an LVDS or SGMII pair -- will not route on any given
seed, the identity of which one varies, and re-running with a different seed
trades which signal is missing rather than reducing how many are.

### Consequence

`pipeline.place_and_route_requiring()` remains the correct tool for cases
like this: run several seeds, keep the one with fewest missing required
nets, and report honestly if none fully satisfies -- which is exactly what
it did (seed 4, `JTAG_TCK` alone missing, out of ten tried). No code change
follows from this entry; it is a diagnosis, not a defect. If full JTAG
routing through J14 is a hard requirement, the options are: build the
fanout generator, hand-route TCK's specific escape via after the general
router runs (a one-off, since only one contact needs it), or accept a
`JTAG_TCK` fly-wire/rework note the way a real prototype board would.


---

## D-034 -- D-033 measured the wrong thing: J14 is not a hard via-density ceiling, it routes at the legal minimum with zero slack

**Status:** accepted -- retracts D-033's central claim
**Date:** 2026-09-03

### What was wrong with D-033

D-033 measured J14's pad pitch by collecting every pad's X coordinate from
the footprint file, sorting the unique values, and reporting the 0.3 mm gap
between consecutive entries as "the pad step" -- then compared that against
the router's 0.57 mm minimum via-to-via spacing and concluded J14 could not
give every contact its own escape via, on any seed, ever.

That measurement merged two different rows. `SODIMM_200_P0.6mm_Socket_ALPHA15`
has 200 pads in two rows of 100, at **y = -1.0 mm and y = +1.0 mm**, each row
internally at **0.6 mm pitch**; sorting only by X and reading consecutive
gaps reports the *interleave* between rows (0.3 mm), which is a real
footprint fact -- the same one D-032's Y1 investigation had already
correctly identified in a different part -- but it is not the pitch between
two pads on the same escape corridor. Two pads 0.3 mm apart in this merged
view sit 2.0 mm apart in the axis that actually matters for a via placed at
either one. Checking one coordinate and not the other is exactly the
"measure, don't assume" failure this project has hit before (the Y1 false
match in D-030 was the same shape of error, on the same part family, and was
caught the same way: checking the axis that had been left out).

### What the real geometry says

Loaded the actual `RouteGrid` for the corrected carrier placement (seed 4)
and read its own constants rather than recomputing them by hand:
`via_pitch_cells = 3` (0.57 mm). J14 sits at 90 degrees on this board, so its
100-pad rows land with consecutive same-row pads **exactly 3 grid cells
apart** -- verified against real board coordinates (cells 158, 155, 152 for
pins 119/121/123), not inferred from the footprint alone.

**Three cells is the minimum legal spacing and three cells is what J14 has.**
Every same-row contact can be given its own escape via -- the geometry is
legal -- but with **zero cells of margin**. Confirmed that shrinking the via
does not buy slack: `via_pitch_cells` is dominated by
`0.5*via_drill_mm + hole_clearance_mm` (PCBWay's fixed 0.254 mm hole-clearance
floor and the drill, already at its 0.20 mm minimum), not by `via_pad_mm`.
Recomputing at `via_pad_mm=0.35` (near the pad-size floor) still gives 3
cells. There is no via-geometry change available that gives this connector
room to spare.

### Via-in-pad was never a lever to pull

`Board.via_in_pad` (set `True` on the mezzanine per D-028, unset on the
carrier) is declared metadata only -- grepped for `board.via_in_pad` and
`.via_in_pad` across `bdgen/`: **zero reads**, anywhere. `route.py`'s own
`via_window()` already permits a via centred on a net's own pad whenever nothing
else is free (`pads = (base != -1) & (base != nid)` excludes only *other*
nets' pad copper from the keepout), and the `via_in_pad` count in
`RouteResult.notes` measures exactly this happening as an emergent fallback,
not a feature gated by the board flag. There was nothing to "turn on" for
J14; the router was already trying it, at the connector's actual geometric
minimum.

### Corrected understanding

J14 is not D-033's "same class of problem as the 0.5 mm-pitch DAC/PHY,
worse." Its per-row pitch (0.6 mm) is coarser than either of those parts
(0.5 mm) and sits right at, not below, this via stack's legal floor. The
right frame is the one D-032 already used before D-033 overrode it: a
corridor operating at its capacity limit, where **which** net gets the one
available cell is order-dependent -- consistent with every seed producing a
*different* missing net rather than the *same* one failing every time, which
is the signature of a margin-of-one contention, not a hard block.

### Consequence

This reopens the levers D-033 closed off. A negotiated-congestion router
(one that can back off and retry instead of committing greedily) has a real
shot at fully resolving J14, because the geometry underneath it is legal --
it is a search-quality problem again, not a geometry problem. This is the
concrete case for the Freerouting/Specctra bridge discussed alongside this
entry: bdgen's own router commits vias greedily in criticality order with no
history, so on a margin-of-zero corridor whichever net is attempted while a
neighbour's via is already committed loses, and there is no mechanism to
revisit that decision once made. A router built to negotiate exactly this
kind of contention is the correctly-scoped fix, not a parameter on this one.

No code changes follow from this entry directly. It corrects the record so
anyone reading D-032/D-033 next does not carry the wrong mental model of J14
into further work.


---

## D-035 -- First end-to-end run of every stage, and the four things only a full pass could find

**Status:** accepted
**Date:** 2026-09-03

### What was done

Every stage of the framework was run against the monolithic board in one pass,
and each stage's output written up as a manufacturing document in `out/fab/`:
spec and binding, synthesis, ERC, part provenance, stackup and impedance,
placement, routing, DRC against the fabricator's own rule file, and a complete
Gerber/drill/assembly package with an acceptance assessment.

The point was not to produce a board to order -- it will not be ordered, see
below -- but to find out what breaks when the whole chain is exercised for real
instead of one stage at a time. Four things did, and none of them was visible
from any single stage.

### 1. The monolithic board had never actually been placed and routed

`out/alpha15-polarfire-fcvg784/*.kicad_pcb` existed, was 1.6 MB, and reported
**0 DRC violations**. It contained **zero copper**: no segments, no vias, 499
unconnected pins. The zero was true and meaningless -- an unrouted board
trivially passes DRC.

This is precisely the failure `RETROSPECTIVE.md` records one level up (the agent
tool surface never calling the placer, so `check()` reported clean against an
empty context). The same shape had survived in the *artefact* even after the
call path was fixed, because nothing compares a board file's age against the
design it claims to represent. Every carrier and mezzanine number this project
has produced came from real place-and-route runs; the monolithic board's did
not, and nobody noticed because its DRC output looked like the best result on
the project.

### 2. Routing on the monolithic board is far worse than on the carrier

Five seeds: **51.0, 51.0, 49.9, 49.9, 49.6%%** -- a 1.4-point band. Best is 183
of 359 nets. By class on the winning seed:

| class | routed | | class | routed |
|---|---|---|---|---|
| `ddr4_clk` | 5/6 | | `lvds` | 40/60 |
| `ddr4_addr` | **2/27** | | `sgmii` | 3/18 |
| `ddr4_data` | **2/18** | | `default` | 127/217 |
| all 5 JTAG tiers | **0/5** | | `power` | 4/8 |

The carrier variant reaches 61-66%% because the split removes the SoC island --
the DDR4 FBGA and its buses -- which is exactly where the monolithic board
fails. `ddr4_addr` at 2/27 and `ddr4_data` at 2/18 are the fine-pitch escape
ceiling `route.py`'s own docstring has described since it was written, now
measured on the board that actually contains those parts.

The 1.4-point spread across five seeds is the same signature D-034 found on the
carrier: contention at a capacity limit, not an unlucky arrangement. More seeds
will not close it.

### 3. The Gerber package was internally broken by its own tidy-up

The stackup names its layers `L1  TOP`, `L2  GND1` -- double-spaced for column
alignment in the Python source. Those names reach Gerber filenames verbatim
(`alpha15-L1  TOP.gtl`), and whitespace in filenames is a known irritant at fab
intake. So the package generator renamed them.

That **broke the package**: the `.gbrjob` job file's internal `Path` entries
still named the old files, so all 25 declared layers pointed at names that no
longer existed. A fab reading the job file -- which is what a modern fab reads,
in preference to parsing filenames -- would have found nothing. The tidy-up was
strictly worse than the problem it fixed, and it looked fine in a directory
listing.

Fixed by rewriting the job file's paths and asserting every declared path
resolves on disk. **The real fix is upstream**: the double spaces are
presentation formatting inside a data field, and they should not be in the
layer names at all.

### 4. Two gaps that only appear when you assemble the actual package

* **The BOM is not orderable.** 366 of 431 placements carry `CAP`, `RES` or
  `IND` as their MPN, and 98 of 108 lines have no manufacturer. This does *not*
  contradict `bdgen references` reporting "39 verified, 0 inferred, 0
  placeholder" -- that measures whether the 39 library parts have real *pin
  tables*, which they do. Nothing ever asked whether a 0402 capacitor had an
  ordering code, so nothing recorded one. Irrelevant to bare-board fab, a hard
  blocker for assembly.
* **The card edge has no fab instructions.** `J10` is the board's own 2x29 gold
  fingers, not a component -- correctly absent from pick-and-place, which will
  read as a BOM/CPL discrepancy to an assembler. More seriously, nothing in the
  package specifies **hard gold plating** or an **insertion bevel**. Built as
  submitted, the fingers would arrive as soft ENIG with a square edge.

### Verdict recorded in the package

Three gates, three different answers, and conflating them is what makes
"is it ready?" unanswerable:

| Gate | Verdict |
|---|---|
| Fab file intake (readable, complete, self-consistent) | **PASS** |
| DFM review (can it be built) | **PASS with 3 waivers** -- J11 annular ring, thermal vias, flush SMA edge clearance |
| Design completeness (will it work) | **FAIL** -- 51%% routed |

The three waivers are all deliberate engineering already documented in D-024,
D-030 and D-032; none is an accident, and each needs a fabricator conversation
rather than a design change.

### What this changes

Nothing in `bdgen/` was modified for this entry -- it is a measurement pass, and
the documents in `out/fab/` are its output. The findings it generates are:

1. A board artefact should carry, and a check should compare, the design version
   it was generated from. Item 1 above was undetectable by inspection.
2. Layer names are data, not presentation. Strip the alignment spaces.
3. Passive ordering codes are a real gap in the part model, not an oversight in
   one design.
4. Card-edge plating and bevel need to be expressible as fab notes.

### 5. A fifth finding, from proof-reading the generated documents

The document generator wrote, from its own DRC data, that all 73 violations
fell into three deliberate categories and that "unexplained / accidental" was
**0**. That was false. Two of the 73 are a **real net-to-net short**: `Y1`
pad 4 (`VDD_3V3_CLK`) against a `CLKI_EXT` track on L1, reported twice
(`shorting_items` and `solder_mask_bridge`).

The error came from generating prose around a count rather than around the
data: three categories had been analysed on an earlier run, the text asserting
"none is an accident" was written to match, and when a fourth category appeared
the sentence did not know. Every DRC violation KiCad emits here is severity
`error`; the "deliberate versus defect" split is engineering judgement layered
on top, and layering it by hand is exactly where a real short can be filed
under "known and intended".

The documents now separate the two explicitly and the short is the first item
in the acceptance verdict. **The generator should derive that split from an
allow-list of (type, ref) pairs rather than from a prose claim** -- then a new
violation type cannot be silently absorbed into a waiver paragraph.

The short itself is the `Y1` neighbourhood from D-030 and D-032, which was
investigated at length, found to have no geometric defect, and observed clean
on other seeds. It is a router defect that appears under routing pressure, and
it is present in the board file this package was built from.


---

## D-036 -- The Y1 "short" is a phantom hole: an SMD pad carrying a drill offset

**Status:** accepted -- closes the defect opened in D-035
**Date:** 2026-09-03

### The finding

D-035 reported a real net-to-net short on the monolithic board: `Y1` pad 4
(`VDD_3V3_CLK`) against a `CLKI_EXT` track, reported twice by KiCad
(`shorting_items` and `solder_mask_bridge`), both severity `error`.

**There is no copper short.** Measured against the board file, the nearest
`CLKI_EXT` copper of any kind -- segment or via -- is **2.315 mm** from that
pad's centre, and nothing of any net comes within 1.0 mm of it. The pad is
1.5 x 2.5 mm, so no orientation of it can reach.

What collides is a **hole that should not exist**. The stock KiCad footprint
`Oscillator:Oscillator_SMD_Abracon_ABLNO` declares its four pads like this:

```
(pad "4" smd rect
    (at 2.9 -2.54 270)
    (size 1.5 2.5)
    (drill (offset 0 -1.25))     <-- an offset with no diameter, on an SMD pad
    (layers "F.Cu" "F.Mask" "F.Paste"))
```

An SMD pad has no hole, and a `drill` node carrying only an `offset` and no
diameter is meaningless. bdgen copied it through to the board, and KiCad's DRC
evaluates it as real geometry offset 1.25 mm from the pad centre -- which on
this placement lands in the `CLKI_EXT` track and is reported as a short.

### Proof, by patching the board and asking KiCad

Three variants of the emitted board, each re-run through `kicad-cli pcb drc`:

| variant | violations | shorting / mask |
|---|---:|---:|
| control, as emitted | 73 | **2** |
| A -- pad's own rotation forced back to 270 | 71 | **0** |
| B -- the `drill` node removed | 71 | **0** |
| C -- both | 71 | **0** |

Both A and B clear it, and **only B is the correct fix.** The drill offset is
expressed in the pad's own rotated frame, so changing the pad's angle
(variant A) merely swings the phantom hole somewhere harmless -- it moves the
symptom without removing the meaningless geometry, and it does so by writing a
pad orientation that is wrong (see below).

### A wrong turn worth recording

Two hypotheses were tested and disproved before this one, both by measurement:

1. **"The pad lies outside the router's grid and was never marked as an
   obstacle."** The pad's board-file coordinate (34.96, 97.05) does sit outside
   the router grid's y range of 2.0..97.0 -- but only because those are two
   different frames. Board-file coordinates carry the +25 mm `BOARD_ORIGIN_MM`
   offset; in the router's frame the pad is at (9.96, 72.05), comfortably
   inside. Instrumenting `_mark_obstacles` confirmed **0 pads skipped
   board-wide**. This is the same frame-mixing error that produced D-030's Y1
   false match and D-032's mirrored analogue chain -- on the same part, for the
   third time.

2. **"Pad rotations are double-applied, so 742 pads render 90 degrees off."**
   A survey found that every emitted pad's angle equals
   `source_pad_angle + footprint_angle` (2629 of 2630), and concluded KiCad
   must add the footprint angle a second time. It does not: in the board format
   a pad's `(at x y angle)` is its **absolute** orientation, which is exactly
   what `_rotate_pad` documents and what its own measurement established --
   a 40 mm-spaced test grid where no cross-component interaction is possible
   went from 0 violations at 0/180 degrees to 611 and 612 at 90/270 when the
   folding was omitted. The folding is correct; the "742 mis-rendered pads"
   figure was an artefact of assuming the wrong semantics, and is retracted
   here rather than left in a scratch file to be rediscovered as a bug.

The lesson is the same one in both cases and it is not new: **state which frame
or convention a number is in before comparing it against anything**, and when a
survey disagrees with a measurement that was taken deliberately, suspect the
survey.

### The fix

Strip `drill` from pads emitted as `smd`. An SMD pad has no hole; there is
nothing a drill node on one can legitimately mean, so this cannot discard real
geometry. On this design it affects exactly **4 pads, all on `Y1`**, all
offset-only with no diameter.

Board-wide effect, measured: **73 -> 71 violations**, both `shorting_items` and
`solder_mask_bridge` gone, nothing else changed.

### Consequence for D-035

D-035's acceptance verdict listed "1 real short" as the hard blocker ahead of
everything else. That line is now wrong in an important way: the board never
had a short. The remaining 71 violations are the three deliberate,
waiver-able categories D-035 already described, and the honest blocker list is
back to routing completeness and BOM orderability.


---

## D-037 -- Closing D-035's manufacturing gaps: artwork, fab notes, and layer names

**Status:** accepted
**Date:** 2026-09-03

D-035 listed what stood between the first manufacturing package and one a fab
and an assembler could actually work from. This records the ones now closed and
how each was made *checkable* rather than merely done, because a gap that is
fixed once and unguarded comes back on the next design.

### 1. Fiducials and rail test points -- they were never modelled at all

`layout.fiducial_coverage` and `power.test_points` had both been reporting for
some time, and nothing satisfied them because the library had no part that
could: a fiducial and a test point are copper and mask, not devices.

New module `bdgen/library/board_features.py`, kept out of `discretes`
deliberately -- a discrete is something you buy, and these have no supplier,
ordering code or reel, so the BOM rules can tell the difference instead of
reporting a fiducial as an unorderable line item.

Two things were measured rather than assumed, and both mattered:

* **The fiducial footprint's pad is unnamed** (`(pad "" smd ...)`). Pad binding
  here is a direct lookup by name, so a part declaring `Pin("1")` would have
  left it silently unbound. The part therefore declares **no pins**, which is
  also correct electrically: a fiducial must stay unconnected or a plane pour
  reaches it and destroys the optical contrast the placement camera needs.
* **`TestPoint:TestPoint_THHole_*` does not exist.** The first attempt named a
  footprint that was never in the library. The installed set has SMD pads,
  bridges, loops and Keystone parts; `TestPoint_Pad_1.0x1.0mm` was chosen over
  the nicer-to-probe through-hole loop because this router blocks every layer
  under a through-hole courtyard and carves a one-cell fanout corridor to it,
  which is the wrong trade on a board already at 58% courtyard utilisation.

`FID1..3` and `TP1/TP2` are now placed; both rules are silent.

One follow-on: `TP1` immediately tripped `layout.support_ownership`, which asks
every two-terminal support part to name the device it serves. A test point
serves a *rail* and a fiducial serves nothing, so that is a warning nobody
could ever clear. Parts carrying `board_feature` are now skipped by that rule.

### 2. Card-edge plating and bevel -- the requirement Gerbers cannot carry

`J10` is the board's own gold-finger card edge. Gold fingers are the one place
where the board's default finish is actively wrong: ENIG is soft and wears
through a sliding contact in tens of insertions, where an edge wants hard
electroplated gold -- a separately-quoted, selectively-applied process that
never happens unless the order asks. The insertion edge also needs a 20-30
degree bevel or it peels the socket's contacts.

Neither is visible in Gerbers, so neither can be checked from the artwork. New
rule **`fab.card_edge_finish`** fires when a design places a card-edge part
without declaring both, and `examples/alpha15/alpha15_polarfire.py` now carries a
`fab_notes` list covering plating, bevel, board finish, via-in-pad and the
impedance targets.

The rule's matcher is worth a note. Matching one fixed substring (`"hard
gold"`) rejected the note that said exactly the right thing in slightly
different words (`"hard electroplated gold"`). It now takes alternatives, each
a set of words that must all appear, so it checks that the requirement was
*stated* without dictating the phrasing. Verified in both directions: silent
with the real notes, silent with a terse `"hard gold fingers, 30 degree
chamfer"`, and firing with the notes removed.

### 3. Layer names are data, not a source-code column

Every stackup padded its layer names for alignment in the Python source --
`"L1  TOP"` with two spaces on the ten-layer stack, one space on the carrier
and mezzanine. Those names are written to the board as KiCad user-layer names
and from there **into Gerber filenames verbatim**, so every board this project
has ever exported produced files with spaces in their names. `stackup.report()`
already pads to the longest name at print time, so the embedded padding was not
needed even for the thing it was there for.

26 layer names across all three stackups are now underscore-separated. Nothing
consumed them by literal value -- `route.py` was already calling `.strip()` on
them, which is its own evidence that the padding had been noticed and worked
around rather than fixed.

### What is deliberately still open

* **Routing completeness** (51.0%) -- needs a BGA fanout generator or a
  negotiated-congestion router, per D-035.
* **Passive ordering codes** -- being addressed separately; the new
  `bom.orderable` rule already reports which values cannot be bought, and has
  turned up a real one: D-012 specifies a **12.9 k 0.1%** divider resistor,
  which is not a stocked E96 value. That decision needs revisiting on its own
  terms rather than being quietly rounded here.


---

## D-038 -- The tool surface could place but not route, so it could only ever emit an empty board

**Status:** accepted -- closes the last live half of D-035 finding 1
**Date:** 2026-09-03

### The gap

`RETROSPECTIVE.md` recorded that `bdgen/agent.py` -- the tool surface a model
drives this framework through -- never called the layout pipeline at all, so
`check()` ran every `layout.*` rule against an empty context and `export()`
wrote footprints with no placement. A `place` tool was added to close it.

**Only half of it closed.** `place` places; nothing routed, and `export`
passed `placement=` to `write_pcb` but never `routes=`. So the documented loop
-- `open_design -> place -> check -> export` -- could not produce a board with
copper on it *by construction*, no matter how it was driven.

That is the mechanism behind D-035 finding 1, still live. It is why
`out/alpha15-polarfire-fcvg784.kicad_pcb` sat at 1.6 MB reporting **0 DRC
violations** with zero segments and zero vias: not a stale artefact anyone
forgot to regenerate, but the only board this surface was capable of writing.
The provenance stamping added alongside this made it visible -- every board
`agent.export` wrote began stamping itself `not attempted`, truthfully -- and
visible is not the same as fixed.

### The fix

A `route` tool, and `export` passing the copper it produces:

* `route(...)` runs `bdgen.layout.route.route` over the session's placement and
  stores the result on `session.routes`. Geometry defaults come from the
  router, which takes them from the escape plan, so the copper matches the
  stackup the impedance was solved against; each parameter is overridable but
  none has to be supplied.
* It reports `completion` first and a truncated `failed_nets` list, because on
  this board the honest answer is that routing does not finish, and a tool that
  returned only "ok" would be the same class of lie as the empty board.
* `place` now clears `session.routes`. Copper routed against a placement that
  has since moved is worse than no copper: it still looks like a routed board.
* `export(formats=["pcb"])` passes `routes=session.routes`.

### Verified end to end

On a deliberately tiny design, driving only the public tools:

```
place   -> utilisation 0.0015, session.routes is None
route   -> completion 100.0%, 1/1 nets, 3 segments
export  -> board contains 3 segments
           stamp stage  = placed+routed
           stamp copper = segments=3 vias=0
```

Two tests pin it: one asserts the exported `.kicad_pcb` contains exactly the
segments `route` reported and that the board's own stamp says
`placed+routed`; the other asserts re-placing discards the old copper.

Full suite: **94 passed** before these, and the new tests pass.

### The shape of this bug, for next time

Both halves were invisible for the same reason: **every check in the path
returned a true statement about nothing.** An unrouted board really does have
zero DRC violations. A ruleset with no layout really does report no layout
violations. Nothing was wrong with any individual answer -- what was missing
was any check that the *question* had been asked of real input.

The guard against it is not another rule over the artefact. It is the pairing
that now exists: the artefact states what it is (`stage`, `copper`, `routing`
in the stamp), and a rule compares that claim against independently counted
evidence. `prov.board_copper` would have caught the empty board on day one.


---

## D-039 -- Adding fiducials broke the board, and the missing primitive is a copper keepout

**Status:** accepted
**Date:** 2026-09-03

### What happened

D-037 added three fiducials to satisfy `layout.fiducial_coverage`. The next
full place-and-route came back with **79 DRC violations, up from 73**, in three
types the board had never produced before:

```
clearance           4    (worst: 0.1679 mm against a 0.6 mm requirement)
solder_mask_bridge  3
hole_clearance      1
```

**Every one of them involved FID2 or FID3.** `DDR_A0`'s escape via sat 0.47 mm
from FID2; two `EXP_IOB` tracks ran 0.17 mm from FID3.

### Why

A fiducial carries **no nets at all**. The placement graph is built from
connectivity, so the placer had no signal whatsoever about where these three
parts belonged and put them wherever there was room -- which on a board at 58%
courtyard utilisation meant the middle, among the DDR4 escape and the
expansion fan-out.

A fiducial with copper 0.17 mm away is not a fiducial. The whole part is an
optical contrast target; the mask opening exists so the camera sees bare
copper against bare laminate, and a trace crossing that opening defeats it.

### The fix, and precisely what it does not fix

Three `regions` entries in `alpha15_layout.yaml` pin FID1/2/3 to bands chosen
against the **measured** mounting-hole positions -- MH1..MH4 at (5, 4.9),
(97, 4.9), (5, 94.1), (97, 94.1) with 8 mm standoff keepouts, which own the
corners outright, so the fiducials sit inboard of them along the short edges.
Three corners rather than four adjacent ones, because non-collinear is what
makes board *rotation* solvable rather than only offset.

Result: **71 violations, and all three remaining categories are the known
deliberate ones** (`annular_width` on J11, `copper_edge_clearance` on the
flush SMAs, `drill_out_of_range` on the thermal vias). Zero accidental
violations -- the cleanest this board has measured.

**But the mechanism is luck, not enforcement.** The router models pads and
through-hole courtyards and nothing else. `Keepout` -- the thing that holds
parts out of a standoff or a shield can -- is a *courtyard* keepout consumed
by the placer and the legaliser, and `bdgen.layout.route` never reads it. So
moving the fiducials somewhere uncongested lowers the probability that a trace
runs past one. It does not forbid it, and a different seed may put copper
there again.

**The missing primitive is a copper keepout**: a region the router treats as
blocked on named layers, independent of any pad. The framework has no such
concept. It would also be the right home for several things currently handled
by not having the problem -- antipad clearance around a mounting hole, a
keep-clear under an antenna or a crystal, and the analogue island the stackup
describes but nothing enforces.

This is recorded rather than built because it changes the router's obstacle
model, and that model is currently the one thing on this board whose output is
trusted to be design-rule-correct by construction.

### The general shape

This is the third finding in this sequence with the same structure: a part
class the framework had never carried before (artwork, with no nets and no
owner) walked straight through assumptions that were true of every part it had
carried until then -- that a part has pins, that a part has an owner, that a
part's position is discoverable from its connectivity. Each assumption was
reasonable and none was written down.

The cost was small only because the pipeline was run end to end immediately
afterwards. Adding the fiducials and *not* re-routing would have left three
optical targets buried in copper, in a package that reported itself clean.


---

## D-040 -- The schematic PDF in the manufacturing package showed 16% of the design

**Status:** accepted
**Date:** 2026-09-03

### The defect

`write_schematic` laid symbols out in 8 columns, each column flowing downward
with its own cursor, and then hardcoded the sheet as **A0**.

Nothing connected those two facts. On the ALPHA15 the layout grows to
**1543 x 3954 mm**; A0 is **1189 x 841 mm**. So **359 of 443 symbols -- 81% --
sat outside the page**, and `kicad-cli sch export pdf` plotted only what fell
inside it. The `schematic.pdf` shipped in `out/fab/package/docs/` showed
roughly a sixth of the board.

Every export returned success. ERC ran clean over the whole schematic, because
ERC reads the file and does not care where the page edge is. The netlist was
complete, the parity check passed, and the PDF was wrong -- and no check
anywhere compares content extent against paper size.

**It was found by looking at the plot**, which had not happened before: the
document set was assembled, the export return codes were checked, and the PDF
was copied into the package unopened.

### The fix

Two changes in `bdgen/backends/kicad.py`:

* The column flow is now a function of column count, and the emitter widens
  the grid -- 8, 10, 12, 16, 20, 24, 32 -- until the drawing fits a page KiCad
  will actually plot. The ALPHA15 settles at 12 columns.
* The paper is emitted as `(paper "User" w h)` sized to the placed content
  rather than a fixed name.

`MAX_PAGE_MM = 3048.0` is KiCad's hard ceiling, and it is measured rather than
looked up: a sheet asking for `(paper "User" 1620 4030)` comes back plotted at
1620 x 3048. That limit is why widening the grid is necessary at all -- at 8
columns this design needs 3954 mm of height, which no single KiCad page can
hold however the paper is declared.

Result: paper `User 2659.38 x 3035.3`, content 2396 x 3011 mm, **0 symbols off
the page**, ERC unchanged at 0 errors and the same 2 explained warnings.

### What the schematic actually is, stated plainly

Worth recording, because "the schematic exports and ERC passes" has been said
several times in this project and it invites a reading the artefact does not
support. The emitted schematic is:

* **one flat sheet** -- 0 hierarchical sheets, 0 sub-sheets;
* **a grid in reference-designator order** -- C1, C2, C3 ... left to right,
  top to bottom, 12 columns, uniform 58.4 mm row pitch;
* **2068 global labels and 0 junctions** -- every pin gets a short stub to a
  global label carrying its net name, and nets connect by label identity
  rather than by drawn wires between pins.

That is a correct, complete, machine-readable rendering of the netlist, and it
is what makes real KiCad ERC possible over a generated design. It is **not a
human-readable schematic**: there is no functional grouping, no left-to-right
signal flow, no page-per-block, and no drawn connection between a driver and
its load. A reviewer cannot read this to understand the circuit; they can only
audit it pin by pin against the netlist.

Producing a reviewable schematic -- hierarchical sheets per functional block,
symbols arranged by signal flow, wires between related pins -- is a separate
capability this framework does not have. Sizing the page correctly makes the
existing artefact honest; it does not make it a drawing anyone would sign off.

> **Since:** D-041 added the first of those three -- hierarchical sheets, one
> page per functional block. The other two, signal-flow arrangement and drawn
> wires, are still absent.


---

## D-041 -- A page per functional block, with the grouping declared by the design

**Status:** accepted, extends D-040; **page sizing and the root-sheet choice
corrected by D-042**
**Date:** 2026-09-03

> **Since.** The grouping below stands unchanged and is what D-042 builds on.
> Two things in it did not survive contact with a reader. The **page** was left
> to grow to whatever a block needed, which put the SoC root at 2019 x 1405 mm
> and 1:1590 text-to-page-width -- correct, complete, and unreadable; a block
> now spills across `power (1 of 9)`-style continuation sheets capped at
> 508 mm. And the argument below for drawing the first block **on the root**
> rests on "page count equals block count" being a checkable fact, which
> pagination ends; the root is now a contents page. D-042 has both, with the
> measurements.

### Context

D-040 ends by stating what the emitted schematic is: one flat sheet, 12
columns of symbols in reference-designator order, connectivity carried
entirely by global labels, "not a human-readable schematic". Sizing the page
correctly made the artefact honest; it did not make it reviewable.

The measured starting point on the ALPHA15 (FCVG784): 436 instances, one
`.kicad_sch`, one PDF page of 2659 x 3035 mm, 0 hierarchical sheets. A
reviewer cannot read that; they can only audit it pin by pin against the
netlist.

Three facts made the fix cheap, and they are the reason for the shape it took:

* **Global labels are global across a KiCad hierarchy.** Every connection in
  this schematic is already a `global_label`. Split the symbols across child
  sheets and they stay connected by label identity, with no sheet pins, no
  hierarchical labels, and no second connectivity mechanism to keep in
  agreement with the first.
* **Support-part ownership is already recorded** (D-009): 329 of the 436
  instances carry `attributes["decouples"]` naming the part they serve. A
  decoupling cap can therefore be routed to its IC's page automatically, so
  the design only has to declare **74 anchors**, not 436 assignments.
* **KiCad's own format could be read off a hierarchy KiCad wrote** -- the
  stock `complex_hierarchy` demo -- rather than guessed.

### Options considered

* **Sheet pins and hierarchical labels per block.** Rejected. It is the
  textbook way to build a KiCad hierarchy, and here it would duplicate
  connectivity that global labels already express completely. Two mechanisms
  describing the same nets is two things that can disagree, and only one of
  them is what ERC would then be checking.
* **Derive the grouping in the emitter, from net names or part classes.**
  Rejected. Which parts a reviewer wants to see together is a fact about the
  circuit, and it belongs next to the wiring. An emitter guessing it would be
  re-guessing on every run and would be wrong silently.
* **Declare all 436 assignments in the design.** Rejected: 329 of them are
  already stated as ownership, and duplicating a fact is how the copy rots.
* **A root sheet holding only the index, blocks all in children.**
  Rejected on measurement. `kicad-cli sch export pdf` always plots the root:
  the `complex_hierarchy` demo has two sheet instances and exports **three**
  pages. An index-only root costs a page that is not a block, and "page count
  equals block count" stops being a fact anyone can check. The first declared
  block is therefore drawn *on* the root, which also makes page 1 the SoC page
  plus the map of the other twelve -- which is how a hand-drawn schematic is
  organised anyway.

### Decision

`design.metadata["schematic_blocks"]` is an ordered mapping of block name to
**anchor refs**. `kicad.build_hierarchical_schematic` consumes it:

* anchors go to their declared page;
* anything with `attributes["decouples"]` follows its owner, transitively;
* anything left goes to a final `unassigned` page, which also carries the
  board-wide PWR_FLAGs;
* the first block is emitted on the root sheet, the rest as child files named
  `<design>-<block>.kicad_sch`, one `(sheet ...)` node each.

The emitter **asserts** that the pages together hold every instance exactly
once, rather than trusting that they do.

Flat emission is unchanged and stays the default. A design that declares no
`schematic_blocks` gets exactly what it got before.

### Format conventions, measured not assumed

Read off `share/kicad/demos/complex_hierarchy` (written by KiCad, format
version 20250114) and confirmed against kicad-cli 10.0.5:

| Convention | What it actually is |
|---|---|
| symbol instance path in a child | `/<root uuid>/<sheet node uuid>` |
| where a child's **page number** lives | on the `(sheet ...)` node in the root, as `(instances (project N (path "/<root uuid>" (page "2"))))` -- keyed by the *parent* path |
| child `sheet_instances` | **absent**; only the root has one, `(path "/" (page "1"))` |
| root plotted? | **yes, always** -- 2 sheet instances export 3 pages |

### Consequences

Measured on the ALPHA15 FCVG784, this run:

* **13 pages** for 13 blocks. Per page, symbols and paper:
  soc/root 84 (2019 x 1405 mm), adc_ch0 31, adc_ch1 31, rf_dac 33,
  clocking 29, reference 16, power 110 (1593 x 1120 mm), ethernet 25,
  usb_console 23, storage_config 8, expansion_debug 8, board_features 5
  (526 x 343 mm), unassigned 37. Ten of the thirteen are between A2 and A0.
* **ERC unmoved**: 0 errors, the same 2 warnings (a DDR VREF
  Unspecified/Passive pair and a USB VBUS Bidirectional/Power-output pair).
* **Connectivity provably unchanged**: `kicad-cli sch export netlist` run on
  the flat sheet and on the hierarchy returns 759 nets each, with **identical
  membership on every one of them**. That comparison, not the ERC count, is
  the real proof the split did not move a connection.
* The root is 2019 x 1405 mm and the power page 1593 x 1120, so this is still
  not A3. The SoC is a 994-ball BGA drawn as one rectangle: 497 pins down each
  side at 2.54 mm is 1.26 m of symbol before anything else is placed. Splitting
  large parts into per-bank units is the next thing that would help, and it is
  not in this change.
* The pages are still grids of symbols joined by labels, not signal-flow
  drawings with wires between drivers and loads. This makes the schematic
  *navigable*; it does not make it drawn.

### Two defects this uncovered

Both are the D-040 class -- wrong output, every return code 0.

**Three fiducials were never in any schematic.** The placer iterates symbol
*units*, and `_symbol_units` only registered a unit when the part had at least
one pin. `fiducial_1mm` has zero pins, so FID1-FID3 were placed nowhere: 436
instances in, **433 drawn**, on every schematic this project has ever emitted,
including the one in the shipped manufacturing package. Nothing compared the
two counts. Fixed, and `test_schematic_draws_every_instance` now compares them.

**The flat sheet was 13 mm from having no legal page at all.** Column width is
quantised -- widest symbol plus two 76.2 mm gutters, 213 mm on this design --
and the old search tried 8, 10, 12, 16, ... The ALPHA15 fitted at 12 columns
with 13 mm of the 3048 mm ceiling to spare, and overflowed it by 464 mm at 16.
Adding the three missing fiducials was enough to push 12 columns over, and the
coarse ladder had nothing between. The search now tries every column count
(13 fits, with room), scores the ones that fit by how close the page is to a
sqrt(2) landscape sheet, and **raises** rather than emitting a page KiCad will
clip. Also folded into the fit test: the PWR_FLAG band below the last symbol,
which the old page-height formula did not account for and which happened to
fit only because there was exactly one row of it.

### Regression guards

`test_hierarchical_schematic_puts_every_instance_on_exactly_one_page`,
`test_hierarchical_sheets_use_the_instance_path_kicad_expects`,
`test_hierarchical_export_is_one_pdf_page_per_block` (page count, ERC errors
and warning set, through real kicad-cli), `test_schematic_content_fits_the_page`
(paper within `MAX_PAGE_MM`, every item within the paper, flat *and* every
child), `test_schematic_draws_every_instance`, and
`test_a_design_without_blocks_stays_flat`.

> **Since.** D-042 renamed the first to
> `test_hierarchical_schematic_draws_every_unit_exactly_once` -- it now counts
> `(ref, unit)` pairs, because four parts on this board are two-unit symbols
> and a ref count of 436 is the same whether or not a unit went missing -- and
> the third to `test_hierarchical_export_is_one_pdf_page_per_sheet`, which also
> carries the net-by-net netlist comparison that used to live outside the
> suite. `test_schematic_draws_every_instance` still guards the flat sheet.

---

## D-042 -- The page is capped and a block spills across continuation sheets

**Status:** accepted; extends D-041 and **corrects its page sizing and its
root-sheet choice**
**Date:** 2026-09-03

### Context

D-041 gave the schematic one page per functional block and left the *page* to
grow to whatever the block needed. That is the right grouping and the wrong
unit of paper.

Text on these sheets is a fixed 1.27 mm everywhere, so how readable a page is
at fit-to-page zoom is decided by one number: the ratio of text height to page
width. A4 with 1.27 mm text is 1:234 and A3 is 1:331, both comfortable.
Measured on the D-041 output:

| sheet | W x H mm | symbols | ratio |
|---|---|---|---|
| root (soc) | 2019 x 1405 | 84 | **1:1590** |
| power | 1593 x 1120 | 110 | **1:1254** |
| unassigned, rf_dac, adc_ch0/1, clocking, ethernet, usb_console | 952 x 546-735 | 23-43 | 1:750 |
| reference | 739 x 513 | 16 | 1:582 |
| expansion_debug, storage_config, board_features | 526 x 343-480 | 5-8 | 1:414 |

Ten of thirteen pages were between A2 and A0, and the two worst were
unreadable. Nothing was wrong with them that any check could see: ERC was
clean, the netlist was complete, the PDF had thirteen pages. It is the D-040
failure mode one level up -- the artefact is correct and nobody can use it.

### Options considered

* **Enlarge the font instead.** Rejected, and it is worth writing down why,
  because it is the first thing anyone tries. Label text lives inside `GUTTER`
  (76.2 mm) beside its symbol; the column pitch is `widest + 2 * GUTTER`, and
  the stub router will not let a label reach more than half a gutter from its
  pin, precisely so that one column's labels cannot touch the next column's.
  Enlarge the font and a 20-character net name overflows the gutter, merging
  two nets' stubs in the drawing. To enlarge the font you must enlarge the
  gutter, which widens the column, which widens the page -- and restores the
  ratio you set out to fix. The ratio is invariant under scaling; only
  *paginating* changes it.
* **Split large symbols into per-bank units**, which D-041 named as the next
  thing that would help. It would help, and it is a change to the part library
  and to every consumer of `_symbol_units`, not to the emitter. It also does
  nothing for `power`, which is 110 small symbols rather than one big one.
* **Cap the page and paginate.** Chosen.

### Decision

**A block is what a reviewer reads as a unit; a page is however much of it
fits on paper small enough to read.** `kicad.PAGE_CAP_MM = 508.0`, because
1.27 x 400 = 508, so a page no larger than that in either direction is 1:400
or better. That is smaller than the A2 (594 x 420) that would have been
acceptable.

A block that does not fit becomes `power (1 of 9)` ... `power (9 of 9)`, kept
adjacent in page order. The split falls on an instance boundary, never inside
a multi-unit part, so both halves of U44 stay on one page.

Three geometry corrections were needed to make 508 mm reachable at all, and
each is a real defect on its own:

1. **The right margin charged for a column that was never placed.** The page
   was `50 + used * col_w + 50` wide, which puts its right edge a full 213.4 mm
   column plus 50 mm past the last column's centre, where 106.7 mm is the
   clearance every other column gets. **157 mm of blank paper on every sheet
   ever emitted.** Invisible at two metres wide; at a 508 mm cap it is exactly
   the difference between fitting two columns and fitting one.
2. **The left margin was too small, in the other direction.** The first column
   sat 50 mm from the edge, so a 61 mm symbol was 19.5 mm from the paper edge
   and its left-hand labels -- right-justified, growing *away* from the symbol
   -- needed most of a gutter. Any net name over about eleven characters ran
   off the page. Nobody had noticed, because at 1:1590 nobody was reading the
   labels. The first column now sits at `widest / 2 + GUTTER` = 106.7 mm.
   Measured after the change: the worst left-hand label's text ends at
   x = 43.8 mm and the worst right-hand one at 385.4 mm on a 426.7 mm page.
3. **The PWR_FLAG band was 12 wide**, which needs 660 mm of paper. It is 6.

**Two columns is the maximum and no lever makes it three.** Two need
`2 * (30.5 + 76.2) + 213.4 = 426.7 mm`; three need 640.1 mm. The only term
that could shrink is the gutter, and shrinking the gutter is the rejected
font-scaling option wearing a different hat.

### The root sheet stops being a block

D-041 drew the first block *on the root* and argued for it explicitly: KiCad
always plots the root -- its own `complex_hierarchy` demo has two sheet
instances and exports three pages -- so a contents-only root would cost a page
that is not a block, and "page count equals block count" would stop being a
fact anyone could check.

**That argument is spent, and it is spent by this change rather than having
been wrong at the time.** Once a block can span continuation sheets, page
count does not equal block count under any arrangement; the checkable fact
became *page count equals sheet count*, which a contents page does not
disturb. What the change buys is worth having at forty-three pages: an index
that is a page rather than a band squeezed above the first block's symbols,
and a root that is not forced into whatever shape the first block needs --
which, since `soc` begins with U1, would have been 420 x 1126.5 mm with a
42-entry index band on it.

### The one exception, stated rather than hidden

U1 is a 994-ball BGA drawn as one rectangle: 497 pins down each side at
2.54 mm is **1025.7 mm** of symbol before anything else is placed. No
pagination makes that fit a 508 mm page, because it is one indivisible symbol.
It gets a sheet of its own, sized to it. Three arrangements of the `soc` block
were measured:

| | arrangement | pages | the page holding U1 |
|---|---|---|---|
| A | U1 alone, its 83 caps paginated after it | 8 | 420.4 x 1126.5, 1 symbol |
| B | U1 plus whatever fills the column beside it | 6 | 426.7 x 1126.5, 17 symbols |
| C | D-041: the whole block on one page | 1 | 1493.5 x 1126.5, 84 symbols |

**A is kept.** C is the thing being replaced -- 1:1176 here rather than the
1:1590 D-041 measured, because the wasted right margin is gone, and still
unreadable. B is the interesting rejection: two fewer pages at the same page
*width*, which looks free until you remember that a PDF viewer fits the whole
page, so on a sheet 1126.5 mm tall it is the height that sets the zoom and
those sixteen capacitors would render at 1:887 -- exactly the pages this
change exists to remove. A confines that to the single symbol that forces it,
and U1's pin labels are something a reader zooms into anyway.

`test_every_hierarchical_page_is_readable` asserts not merely that over-cap
pages are rare but that **an over-cap page holds exactly one symbol**, and
that there is exactly one such page. A page over the cap with several symbols
on it would mean the paginator gave up instead of splitting, and that is a
defect however plausible the page looks.

### Consequences

Measured on the ALPHA15 FCVG784, this run:

* **43 pages**: a contents sheet plus 42 block sheets, against D-041's 13.
  Blocks that spill: soc 8, power 9, unassigned 4, adc_ch0 / adc_ch1 /
  rf_dac / clocking 3 each, reference / ethernet / usb_console 2 each;
  storage_config, expansion_debug and board_features are one page each and
  keep their bare names.
* **Every page is 420.4, 426.7 or 443.2 mm wide -- 1:331, 1:336, 1:349.**
  The worst page in the document is the contents sheet at 1:349, a shade
  wider than A3 (1:331) and well inside the 1:400 target; the worst before was
  1:1590. Heights run 297.2 to 483.9 mm, all inside the cap, with
  the single stated exception of `soc (1 of 8)` at 1126.5 mm.
* **440 symbol placements for 436 instances**, which is right: U40, U41, U44
  and U45 are two-unit symbols. The emitter asserts the `(ref, unit)` multiset
  against the design, not the ref set -- counting refs would give 436 either
  way and would hide a lost unit.
* **Connectivity provably unchanged.** `kicad-cli sch export netlist` on the
  flat sheet and on the hierarchy returns 759 nets each with **identical
  membership on every one**, compared pin by pin. Net *counts* matching proves
  nothing; two different partitions of the same pins can agree on the count.
* **ERC unmoved**: 0 errors and the same 2 `pin_to_pin` warnings (a DDR VREF
  Unspecified/Passive pair, a USB VBUS Bidirectional/Power-output pair), read
  out of `sheets[].violations` where kicad-cli nests them, across all 43
  sheets.
* **The cost is 43 pages instead of 13**, and that is the real price. A
  reviewer now leafs rather than scrolls, and the FPGA's decoupling is spread
  over seven sheets instead of one. That is what a hand-drawn schematic of a
  board this size looks like, and it is preferable to one page nobody can
  read -- but it is a trade, not a free win.
* Pages are still grids of symbols joined by global labels. This makes the
  schematic *legible*; D-041's two remaining gaps -- signal-flow arrangement
  and drawn wires between drivers and loads -- are still open.

### A defect the cap exposed

Greedy first fit fills every page to the cap and leaves the remainder on the
last one, so `soc` came out 1/12/14/14/14/14/14/**1** -- a final sheet holding
a single capacitor. The page count is already minimal (first fit cannot be
beaten on count), so the height limit is now binary-searched down to the
smallest value that still needs the same number of pages. `soc` becomes
1/11/12/12/12/12/12/12. `power` does not move, because at 9 pages it is
genuinely tight.

### And one the *filenames* exposed

Under D-041 the set of child files was fixed by the design: one per block,
named after it. It is now decided by pagination, so deleting a single
capacitor can take `power` from nine pages to eight and rename eight files.
`write_schematic` therefore sweeps any `<design>-*.kicad_sch` in the output
directory it did not just write. Left behind, those are orphans no root
references, that KiCad opens perfectly happily on their own, and that a
manufacturing package would collect -- a stale drawing indistinguishable from
a current one, which is the D-040 family of defect arriving by a new route.
The 12 D-041-era sheets already sitting in `out/alpha15-polarfire-fcvg784/`
are exactly this case and go on the next build.

### Regression guards

* `test_every_hierarchical_page_is_readable` -- every page within
  `PAGE_CAP_MM` on width, and any over-cap page holds exactly one symbol.
* `test_hierarchical_schematic_draws_every_unit_exactly_once` -- the
  `(ref, unit)` multiset against the design, an instance's units on one page,
  decoupling on its owner's block.
* `test_continuation_sheets_are_named_and_kept_together` -- `(n of N)` naming,
  adjacency in page order, filenames free of spaces and brackets, and
  agreement with `schematic_sheet_rows`.
* `test_hierarchical_export_is_one_pdf_page_per_sheet` -- through real
  kicad-cli: PDF page count, ERC errors and the exact warning set, and
  **net-by-net membership equality against the flat sheet**.
* `test_schematic_content_fits_the_page` -- paper within `MAX_PAGE_MM` and
  every symbol, label, no-connect, sheet box *and wire endpoint* inside the
  paper, on the flat sheet and on all 43 hierarchical ones.
* `test_a_design_without_blocks_stays_flat` -- unchanged, and still the guard
  that a design declaring nothing gets exactly the single sheet it got before.


---

## D-043 -- Chasing overlapping schematic text found a pin on two nets, and a shunt that measures nothing

**Status:** accepted
**Date:** 2026-09-03

Reported as "some text overlaps other text" on the paginated schematic. The
text problem is real and partly fixed; the two defects it uncovered on the way
are worse than the thing being investigated.

### 1. The text overlap, measured

367 overlapping text pairs across 11 of 43 sheets. Three distinct mechanisms,
each measured rather than guessed, with the geometry constants read off a
rendered probe: at a 1.27 mm font a character advances **1.160 mm** and a
global label's flag box is **2.54 mm tall**.

| mechanism | before | after |
|---|---:|---:|
| labels stacked on one coordinate | up to 10 per point | 0 |
| labels 1.27 mm apart (box is 2.54 mm) | 36 on the SoC sheet | 20 |
| labels landing on symbol captions | 131 | 125 |
| **total pairs** | **367** | **273** |

* **Stacking.** `_route_stub` accepted a label position already carrying a
  label *of the same net*. Electrically correct -- two labels on one net
  cannot short anything, which is exactly why ERC and the netlist never
  complained -- and visually it overprints ten copies of `VDD_1V2_DDR` on one
  point. The endpoint test now rejects any label, own net included. The same
  tolerance on *path* cells is right and stays: a stub crossing a cell
  carrying its own net is the same node.
* **Half-height displacement.** The search steps by `GRID`, 1.27 mm, which is
  half a label box, so a label displaced perpendicular half-overlapped its
  neighbour. It now reserves the box footprint, not the anchor cell.
* **Captions.** `Value` here is the instance's display value -- on this design
  a phrase like "expansion ESD: EXP_IOA pairs 0-3", ~37 mm wide, centred above
  the symbol and therefore reaching ~18 mm into the gutters on both sides
  where labels live. Nothing knew captions existed; they are now reserved in a
  pre-pass over the whole sheet, before any stub routes.

**273 pairs remain and this is not solved.** The residue is mostly
label-on-caption and label-on-label at the edges of the estimate, and the
overlap model itself (text width from a per-character advance, flag box as a
rectangle) is approximate, so some of the residue may not be real ink. Further
progress needs either a real text-extent model or a change of approach --
shorter `Value` strings on the sheet would remove most of it at a stroke, but
`Value` is what `kicad-cli sch export bom` reads, so that is a BOM change and
not a presentation one.

### 2. A pin on two nets -- **third occurrence of this shape**

Comparing the schematic's own exported netlist against bdgen's found two nets
whose membership disagreed. Cause:

```python
"IN+": rail + "_SENSE_P",                        # wire_named
b.resistor("10m 1%", rail + "_SENSE_P", rail + "_SENSE_N")
b.wire(rail, (ref, _pn(lib, "ina219", "IN+")))   # ...and again, same pin
```

`U13`/`U14` pin `IN+` sat on both `<rail>` and `<rail>_SENSE_P`. One node,
two names. `bdgen`'s netlist listed the pin under both; the **schematic cannot
represent it at all**, because a pin carries one label, so one net silently
lost the connection; the router saw two nets where the board has one node.

This is the same shape as D-012's `U32` VOUT on both `ADC_REF_4V096` and
`REF_4V096` -- two lines of capture, the second not knowing about the first.
D-012 fixed the instance and added no guard, so it recurred.

Fixed by putting `IN+` on the rail and the shunt between `<rail>` and
`<rail>_SENSE_N`, and **new rule `erc.pin_one_net` (ERROR)** now catches the
class. Verified it fires on the defect (2 errors) and goes silent after.

### 3. The shunt measures nothing

Falling out of the above, and **not fixed**, because it is a power-tree change
rather than a naming one:

```
VIN_12V          11 connections: J1, three bulk caps, U21/U22/U24/U31, J10, R78, U13.8
VIN_12V_SENSE_N   2 connections: R78.2, U13.7
```

Every 12 V load hangs off `VIN_12V`. The 10 mohm shunt runs from `VIN_12V` to
`VIN_12V_SENSE_N`, and nothing else is on the far side, so **no load current
flows through it and the INA219 reads zero**. For high-side sensing the loads
belong downstream of the shunt: `J1 -> shunt -> everything else`, with `IN+`
on the source side and `IN-` on the load side.

Both rail monitors are wired this way, so neither measures anything. This
predates today's work; the pin-on-two-nets fix did not cause it and does not
address it. Recorded rather than fixed because moving four regulators, three
bulk capacitors and the expansion connector's 12 V pin to the far side of a
shunt is a deliberate power-tree decision, not a tidy-up -- and `10m 1%` is
already flagged by `bom.orderable` as needing a metal-element sense series
with a stated power rating, which is the same conversation.


---

## D-044 -- The BGA fanout generator `route.py` has been asking for since it was written

**Status:** accepted · **acts on D-026, D-033, D-035** · **partially retracts D-026's "algorithm-limited" verdict**
**Date:** 2026-09-03

`route.py`'s module docstring has named the same fix for its biggest limitation
since the module was written: *"a dedicated fanout generator that places dogbone
vias on the package's own 0.8 mm lattice, offset half a pitch diagonally, and
hands the grid router a set of via sites outside the ball field."* D-033 quoted
it, D-034 re-quoted it, and both closed with "that is a new capability, not a
parameter, and is out of scope here." It is now `bdgen/layout/fanout.py`, opt-in
per design, and this entry is what it measured.

### Why the grid could never find this escape itself

The router's cell is `trace + clearance` = 0.19 mm. A 0.8 mm ball pitch is
**4.21 cells**. The two lattices are incommensurate, so the gap between two
balls falls at a different fraction of a cell at every ball in the array: some
balls have a grid staircase out to a legal via site and some do not, for no
reason a designer would recognise. That is the mechanism behind "the channel
between two escape vias is simply absent".

The fanout does not search. A ball's first hop off the package is fixed geometry
with exactly one answer, so it is computed in millimetres on the package's own
lattice, checked against the fabricator's rules exactly, emitted as copper, and
only then handed to the grid as a start point. The grid is a handoff medium
here, not a search space.

### The number that decides whether the scheme is legal at all

At pitch *p* the diagonal gap site is `p/sqrt(2)` from each of the four balls
around it, and no point in the ball field is further from a ball than that. A
0.42/0.20 mm via needs `max(via_pad/2 + clearance, drill/2 + hole_clearance)` =
**0.354 mm** of room — and, exactly as in D-027, the **hole** rule binds, not
the copper one (0.300 mm).

| part | pitch | ball | room at the gap site | verdict |
|---|---|---|---|---|
| U1 MPFS095T FCVG784 | 0.80 | 0.40 round | 0.5657 − 0.20 = **0.3657** | legal, **by 12 µm** |
| U7 MT40A512M16 FBGA-96 | 0.80 | 0.52 round | 0.5657 − 0.26 = **0.3057** | **48 µm short** |
| U15 STULPI01A uTFBGA-36 | 0.50 | 0.25 round | 0.3536 − 0.125 = **0.2286** | **125 µm short** |
| a hypothetical 0.40 mm *square* ball | 0.80 | 0.40 square | 0.5657 − 0.283 = **0.283** | 71 µm short |

Four consequences, each load-bearing:

* **A round ball has to be measured as round.** A bounding box reaches 0.283 mm
  along the diagonal and would reject every site in the array. The router's cell
  model effectively *is* a bounding box — a second reason this cannot live in
  `route.py`.
* **U7 cannot be dogboned at PCBWay's floor**, and the drill is already at the
  0.20 mm minimum, so no via geometry fixes it. All 52 of its connected balls
  get via-in-pad instead, and the module says so rather than skipping silently.
* **At 0.5 mm pitch not even via-in-pad reaches every ball.** Two different-net
  vias must be 0.564 mm apart and 0.5 mm is *less than that*, so adjacent balls
  cannot both hold a via: about a checkerboard of a 0.5 mm array can be escaped
  at all. On U15 that is 10 of 24 connected balls, 14 reported as having no
  escape. Not a defect — the reason a 0.5 mm part on this via stack wants
  microvias or a tighter hole-clearance class.
* **A full gap lattice would be worse than nothing.** Two adjacent gap vias are
  0.8 mm apart, so a 0.10 mm trace threaded between them sits 0.4 mm from each
  hole against the 0.404 mm the hole-to-track rule needs — **4 µm short**. A
  densely filled lattice admits no routing between it at all. The fanout fills
  195 of U1's 841 gap sites (23%), and that sparseness is why the second hop
  works.

What it produced on U1: **194 dogbone vias and 1 via-in-pad — every one of the
195 connected balls escaped**, against 127-143 U1 nets failing before.

### Completion: five seeds, identical placements, `fanout` the only variable

| | seed 0 | 1 | 2 | 3 | 4 | mean | best |
|---|---|---|---|---|---|---|---|
| **before** (unmodified) | 50.1% | 46.5% | 51.3% | 52.1% | 52.9% | **50.6%** | 52.9% |
| after, `max_dogbone_ring=0` | 57.7% | 52.1% | 57.4% | 56.9% | 55.2% | **55.9%** | **57.7%** |
| after, `max_dogbone_ring=4` | 56.6% | 54.1% | 54.1% | 58.0% | 55.7% | 55.7% | 58.0% |

**+5.3 points of mean completion, and every seed improves.** The two ring
limits are indistinguishable in the mean (55.9 vs 55.7), so no limit is the
default: it needs no arbitrary cut and it escapes every ball.

By net class, summed over all five seeds so the comparison is not one lucky
placement:

| class | before | after | |
|---|---|---|---|
| `ddr4_data` | 19/90 | 56/90 | **+41.1 pp** |
| `ddr4_addr` | 25/135 | 49/135 | **+17.8 pp** |
| `sgmii` | 27/90 | 42/90 | +16.7 pp |
| `lvds` | 187/300 | 216/300 | +9.7 pp |
| `default` | 585/1075 | 592/1075 | +0.7 pp |
| 4 of 5 JTAG tiers | 3/25 | 10/25 | +28 pp |
| **`ddr4_clk`** | **25/30** | **15/30** | **−33.3 pp** |
| **`power`** (non-plane) | **32/40** | **17/40** | **−37.5 pp** |
| **total** | **903/1785** | **997/1785** | **+5.3 pp** |

`ddr4_addr` at 2-7/27 was the worst class on the board and is the one D-035
called "the fine-pitch escape ceiling ... now measured on the board that
actually contains those parts". It roughly doubles. `ddr4_data` triples.

### The two classes that got worse, and the three levers that do not fix it

`ddr4_clk` is rank 0 in `CRITICALITY` *precisely because* a DDR4 clock/strobe
must not fail, so a stage that costs it 10 net-seeds is not a rounding error.
Traced on seed 0, all three failures are the same shape and all three are at the
DDR4 part, not the FPGA:

```
FAILED DDR_CK_N   (ddr4_clk): no path to U7.K8
FAILED DDR_DQS0_P (ddr4_clk): no path to U7.G3
FAILED DDR_CK_P   (ddr4_clk): no path to U7.K7
```

`power` fails somewhere else entirely — `VDD_2V5_REF` at `U30.6`,
`VDD_0V6_VTT` at `C42.1`, `VDD_5V0_EXP` at `U16.2` — nets with **no ball-grid
part on them at all**. That is not an escape problem; it is board-wide area
loss from 257 extra vias and their keepouts, landing on the class the
criticality order puts last, which is what putting it last means.

Three levers were measured against the `ddr4_clk` loss, and none recovers it:

| lever | mean, 5 seeds | seed 0 | `ddr4_clk` (all seeds) |
|---|---|---|---|
| as shipped (`escape_only`, no ring limit, all parts) | **55.9%** | 57.7% | **15/30** |
| `escape_only=False` — offer the ball's own cells too | 56.0% | 56.6% | 15/30, and `power` 17/40 → **13/40** |
| `max_dogbone_ring=4` | 55.7% | 56.6% | 10/30 |
| `refs=("U1",)` — don't fan out U7 or U15 at all | *(seed 0 only)* | 55.5% | 3/6 on that seed |
| no fanout | 50.6% | 50.1% | 25/30 |

Each tests a different hypothesis — that the terminal replacement
was to blame, that deep dogbones were, that U7's via-in-pad field was — and all
three leave `ddr4_clk` where it was, and two of them cost overall completion as
well. `escape_only=False` is the sharpest of the three: it matches the shipped
mean to within 0.1 points and still does not recover a single DDR4 clock, while
taking four more non-plane power nets. So the cause is none of those: it is that the fanout commits its via field **before the
first search runs**, and `ddr4_clk` used to route across an empty board. The
stage takes capacity from whoever was first in the queue and gives it to
everyone who was later: 94 net-seeds gained against 25 lost.

The honest fix is not a knob on this stage. Either the escape-*channel*
assignment this module deliberately does not do (pick a layer and a lane per
ring so the outward runs are planned rather than searched), or the
negotiated-congestion router D-026 and D-034 both point at. Recorded, not fixed
— and `ddr4_clk` at 15/30 is the reason this stage is opt-in rather than the
router's default.

### DRC: 71 before, 71 after, same three categories

| finding | before | after |
|---|---|---|
| `annular_width` | 36 | 36 |
| `copper_edge_clearance` | 18 | 18 |
| `drill_out_of_range` | 17 | 17 |
| **total** | **71** | **71** |

Against `references/PCBWay_ALPHA15.kicad_dru`, the vendor's own file. No new
category, and in particular no `clearance`, `hole_clearance`, `shorting_items`
or `solder_mask_bridge`: **the fanout holds the router's guarantee that it never
emits rule-violating copper**, with 257 extra vias and 194 extra tracks in the
tightest part of the board. The three that remain are the deliberate waivers of
D-035 (J11 annular ring, thermal vias on U35/U44/U45, flush SMA edge clearance
on J2-J7) and none of them is copper either stage placed.

### Two defects in existing code that only the fanout surfaced

The first fanout run produced **86** DRC findings, not 71, and every one of the
15 extra traced to code that was already there:

1. **`viak` recorded only the first claimant of a via keepout.**
   `place_via_copper` wrote `view[view == -1] = nid`, and a cell holding a net's
   own id is passable *to that net* — which is how a trace reaches its own via.
   Where two different nets' keepouts overlapped, the cell stayed marked with
   whichever via went down first, and **that net's traces were free to run
   through the other net's keepout**. Two vias may legally sit
   `via_pitch_cells` = 3 cells apart against a keepout radius of 2, so the
   overlap is the normal case anywhere the board is dense — the pre-existing
   board simply never happened to route into one. It produced `DDR_A3` 0.0856 mm
   from `DDR_A2`'s via against a 0.09 mm rule and `EXP_IOB7_N` 0.2358 mm from
   `EXP_IOB7_P`'s hole against PCBWay's 0.254 mm — both pairs adjacent balls
   with overlapping keepouts. A cell claimed by two nets now belongs to neither.
2. **A pad's own `(clearance ...)` and `(solder_mask_margin ...)` were never
   read.** All three fiducials declare `(clearance 0.6)` and a
   `(solder_mask_margin 0.5)` that opens a 2 mm mask window around a 1 mm dot.
   `geometry.Pad` had no field for either, so the router grew every pad by one
   global `pad_grow` = 0.14 mm and put tracks 0.25 mm from a pad that had asked
   for 0.6 — and inside a mask opening, which is a `solder_mask_bridge` that no
   copper rule catches. This is **the missing copper-keepout primitive D-039
   named**, and for a fiducial the installed footprint was already carrying it.

3. **Not fixed, but recorded: the router emits its through vias as buried
   ones.** `RouteGrid` models every via as a through via -- that is why a via
   consumes its cell on *every* layer and why the region under the BGA congests
   -- but `route()` writes `Via(from_layer=layer_name[la], to_layer=...)`, the
   two layers the *path* transitioned between. So a via the grid reserved on all
   ten layers reaches the board file as `(layers "In8.Cu" "In1.Cu")`. On the
   fanout board 147 vias span F.Cu-B.Cu (the fanout's own, which are written as
   through vias) and ~380 do not. Nothing catches it: PCBWay's file has a
   `disallow buried_via` line and it is commented out, so DRC is silent, and the
   clearance model is *conservative* for a buried via rather than optimistic --
   the board is manufacturable as drawn, it is just drawn as a much more
   expensive board than the design intends. Found while attributing this stage's
   DRC output; out of scope to change here, because whether these should be
   through vias or the stackup should declare real blind/buried spans is a
   fabrication-cost decision, not a bug fix.

Both keepout defects are fixed, and the fix is free: re-running all five seeds with the fixes
and **no** fanout reproduces the before column exactly — 50.1 / 46.5 / 51.3 /
52.1 / 52.9%, DRC 71 in the same three categories. So none of the +5.3 points is
attributable to them, and none of the DRC parity is luck.

### Why opt-in

`route(..., fanout=...)` defaults to `None` and the design supplies its own
options through `alpha15_polarfire.alpha15_fanout()`. Two reasons. Every
measured number in D-025 through D-035 was taken without this stage, and a
silent default would invalidate all of them at once. And whether the stage is
worth its keepouts is a property of the *design* — of the packages it actually
contains — not of the router: a board of 1.0 mm-pitch BGAs should not pay for
it. `alpha15_fanout()` also reads `via_in_pad` off the board rather than
restating it, which makes this the **first reader of that flag anywhere in
`bdgen`** — D-034 found it had none. Turning it off is now measurable: seed 0
loses 2.2 points.

### What this does and does not change about D-026

D-026 concluded routing was "algorithm-limited at ~56%, and every cheap lever is
spent", after testing four hypotheses and rejecting all four. That conclusion
stands for the *levers it tested* — via cost, layer count, via-in-pad, reserved
sites — and its own list included "the fix is to reserve escape sites on the
package lattice before general routing, not to make them cheaper". That is what
this is, and it was not a cheap lever: it is 700 lines of exact geometry that
the grid could not express. The ceiling moved 5.3 points. It did not move to the
point where the negotiated-congestion argument goes away — 44% of nets still
fail, `ddr4_clk` went backwards, and the escape *channel* out of the ball field
is still found by search rather than planned.

---

## D-045 -- The six plane layers were bare, and everything downstream assumed they were not

**Status:** accepted
**Date:** 2026-09-03

### The finding

The ALPHA15 declared a ten-layer stack with six plane layers -- `L2_GND1`,
`L4_PWR1`, `L5_GND2`, `L6_GND3`, `L7_PWR2`, `L9_GND4` -- and **every one of
them was empty copper**. Four of ten layers carried anything at all (F.Cu 1021
segments, In2 283, In7 197, B.Cu 153). Each plane Gerber in the shipped
manufacturing package was 24 363 bytes, held **zero `G36` region fills**, and
contained nothing but via-pad flashes.

Nothing reported it, and three separate modules had already been written as
though it were solved: `route.py` states plane nets "are not routed at all,
which is correct -- they are poured"; `library/board_features` warns that a
fiducial must stay unconnected in case "a plane pour reaches it"; and the
stackup module's own second design driver -- *every signal layer needs a plane
on both sides, or return current has nowhere to go* -- is the reason the board
is ten layers rather than eight. With no pours there was no return path for any
signal, every impedance target (50 ohm SE, 100 ohm diff, 40/80 ohm DDR4) was
solved over a reference plane that did not exist, the 3.8 A core rail had no
copper, and the router's return-path stitch vias stitched nothing to nothing.

The class of defect is D-035's, exactly: **a fact stated in two places with
nothing comparing them.** `Stackup.check()` had opinions about layer parity,
adjacency and reference integrity, and no opinion about whether a layer called
a plane was ever poured. It now reports one, and fires on a deliberately bare
stack.

### How a layer says what it pours

`Layer.pour`, a tuple of net names, declared beside the prose `purpose`.
Parsing the net out of the purpose string was the alternative and it is the
same defect again: "VDD_1V05 core flood" survives until someone renames the
rail in the netlist, at which point the layer pours nothing and the only
symptom is a bare Gerber. One name floods the layer; several make it a split.
All three designs' stackups now declare theirs.

Two are honest gaps rather than geometry:

* **`L6_GND3`, "analog ground island under the converters", is poured as a
  full ground plane.** An island is a *second ground net* -- copper the
  analogue section references and switching return current cannot enter -- and
  the capture gives the whole board one `GND` with 621 connections. Splitting
  one net into two regions changes no circuit. The fix is an `AGND` net and a
  single-point tie in `alpha15_polarfire.py`, not geometry invented in the
  stackup.
* **`VDD_3V3` reaches 47 of its 91 pads on the split layer.** See below.

### KiCad computes the fill, and the fill goes into the board file

Four approaches, one full-board ground zone on `In1.Cu`, measured:

| approach | Gerber | `G36` | DRC |
|---|---|---|---|
| zone declared, unfilled | 20 441 B | 0 | 71 |
| unfilled + `kicad-cli ... --check-zones` | 439 685 B | 1 | 71 |
| `ZONE_FILLER`, fill written into the board | 439 685 B | 1 | **71** |
| hand-written `filled_polygon`, no subtraction | 20 660 B | 1 | **660** |

Row one is the shipped defect, reproduced. Row two works and was **rejected**:
the fill exists only inside that one exporter run, so the board file still says
the zone is empty and pcbnew, DRC, a second exporter and anyone opening the
file all see bare copper. A flag on one command is not a property of the
artefact.

Row four is why the geometry is not computed in `bdgen`. A hand-written
`filled_polygon` *is* plotted -- the format works -- but a polygon with no
clearance subtraction produced **660 DRC errors against 71**: 390 `clearance`
and 199 `hole_clearance`. Doing it correctly means reimplementing KiCad's
clearance resolution and polygon booleans, and any disagreement lands either as
a DRC finding or, worse, as plotted copper DRC never checked.

So `fill_zones()` runs KiCad's own `ZONE_FILLER` through KiCad's Python
(`bdgen/backends/kicad_zonefill.py`, executed, never imported) and splices the
resulting `filled_polygon` nodes back into *bdgen's* file. Not pcbnew's
re-save: KiCad 10 rewrites boards in a format with no net table at all, and
handing that back as "the emitter's output" would silently change the artefact
every reader downstream parses.

### A split layer is a nearest-pad partition, not a strip

`L7_PWR2` carries `VDD_3V3 / VDD_2V5 / VDD_1V8`. The contiguous-strip split
tried first orphaned more than half of each rail, because the three rails' pad
centroids sit within 5 mm of each other and all three span the whole board. A
nearest-pad partition has the property that matters: a pad is at distance zero
from its own net's pad set, so every pad falls inside its own net's region. The
rail with the most pads becomes the base plane; the others get their cells,
cut into rectangles, as islands at higher zone priority, and KiCad's filler
clips the base around them.

Three things had to be learned by measurement:

1. **Islands must stand back from the base plane's own pads.** An island
   outranks the base, so the base fill is clipped `split_gap` away from it, and
   without a setback of `pad radius + thermal gap + split gap + min thickness`
   that ate the base plane out from under its own pads -- 42 of 91 `VDD_3V3`
   pads reached, against 65 and 70 of 71 for the two islands.
2. **Every zone on a layer needs a distinct priority**, including two zones of
   the same net. KiCad's `zones_intersect` -- "intersecting zones must have
   distinct priorities" -- fires on any two touching outlines, and adjacent
   island rectangles at one priority produced **275** errors.
3. **One zone per rectangle, not one zone per net.** A KiCad zone outline
   cannot express a hole and several `(polygon ...)` blocks in one zone do not
   round-trip: written and read back, KiCad folded a contained polygon into a
   hole and dropped a disjoint one, filling 100 mm2 of a 400 mm2 request.
   Same-net zones merge when filled, so a rectangle each is both correct and
   the only form the file format survives.

### Two pad corrections the pours made necessary, and one they made visible

* **A thermal via is connected solid.** `WQFN-24-1EP_..._ThermalVias` gives U35
  nine 0.5 mm vias on a 0.2 mm drill; a 0.15 mm ring cannot hold two relief
  spokes, and the first filled board reported **25 `starved_thermal`** errors,
  all of them that part. The stock footprint already declares
  `(zone_connect 2)` on the exposed pads it shares the name with and omits it
  on the vias, so this completes the library.
* **A pad a plane cannot relieve is connected solid too** -- 13 pads, eleven on
  `J11`, the 1.27 mm-pitch header already responsible for this board's 36
  justified `annular_width` findings, for the same reason. No relief geometry
  removes it: gaps of 0.115/0.2/0.3/0.4 mm and spokes of 0.25/0.35/0.5 mm all
  leave the finding, because the obstruction is the neighbouring pad's antipad,
  not the relief. One spoke is not a relief; it is a neck.
* **`VDD_3V3` reaches 47 of 91 pads, and that is a routing fact.** Its base
  plane is cut into fragments by the two islands, and with `power` at 6 of 8
  nets routed and no stage that drops a via from a rail's pad into its own
  plane, most fragments hold no `VDD_3V3` via -- so KiCad's default island
  removal deletes them. Keeping them (`island_removal 1`) reads better, 85 of
  91 and 4 859 mm2 against 3 098, and is the worse board: 1 763 mm2 of copper
  connected to nothing. The number to fix is the vias, not the pour.

### Result

Same placement, same 1655 segments and 513 vias, pours the only difference:

| | before | after |
|---|---|---|
| copper-bearing layers | 4 of 10 | **10 of 10** |
| plane Gerber, each | 23 757 B, `G36` 0 | 529 587 - 798 519 B, `G36` 1-385 |
| signal Gerbers | -- | byte-identical |
| plane copper | 0 mm2 | **55 365 mm2** |
| filled zones | 0 | 293 (+3 fiducial keepouts) |
| DRC | 71 | **71**, same three categories |
| schematic parity | 0 | 0 |
| unconnected items (KiCad, uncapped) | 1553 | **1396** |

Pads reached by their own pour: `GND` 671/671, `VDD_1V05` 62/62, `VDD_2V5`
71/71, `VDD_1V8` 70/71, `VDD_3V3` 47/91. Electrically *joined* to their pour,
by KiCad's own connectivity, is 21 pads in total -- the same missing plane vias
as above, and the honest figure to quote next to the geometry.

The fiducials keep their optical contrast. With a `GND` pour forced onto `F.Cu`
-- the case the six inner planes cannot exercise, since the fiducial pad is
front-side only -- copper stops 1.101 mm from each fiducial centre with the
keepout and 1.100 mm without it, because KiCad honours the pad's own
`(clearance 0.6)` as well. The keepout is what makes that bdgen's guarantee
rather than a coincidence, and it is the only thing standing there for a pad
that declares a mask margin and no copper clearance -- a mask margin is not a
copper rule.

---

## D-046 -- The pours were joined to 21 pads, and no metric could report it

**Status:** accepted · **acts on D-045, D-024, D-027, D-009**
**Date:** 2026-09-03

### The finding

D-045 put 55 365 mm2 of copper on the six plane layers and closed with the
honest figure: *"Electrically joined to their pour, by KiCad's own
connectivity, is 21 pads in total."* Twenty-one, out of 966 pads on the five
nets the stackup pours. The 3.8 A core rail had **zero**.

Nothing reported it, and the reason is structural rather than an oversight. A
plane net is excluded from `ctx.routable_nets`, so it never enters the
completion figure -- `route.py` says so and is right to: *"they are not routed
at all, which is correct -- they are poured."* Both halves of that sentence are
true and together they leave the gap: **a pour on `In1.Cu` does not connect an
SMD pad on `F.Cu`.** Something has to drill through, and no stage did.

The defect also fed itself. KiCad's default `island_removal_mode` deletes a
fill fragment that holds no pad *or via* of the zone's net, which is why
`VDD_3V3`'s split base plane reached 47 of its 91 pads. D-045 measured keeping
those fragments (`island_removal 1`) and rejected it as 1 763 mm2 of copper
connected to nothing, with the right conclusion: *"The number to fix is the
vias, not the pour."* This is that number. With the vias in, `VDD_3V3` reaches
**91 of 91** and 4 864 mm2 against 3 098 -- at KiCad's default, with no
isolated copper kept.

`bdgen/layout/planevia.py`, opt-in per design like the fanout, run from
`route()` through `plane_vias=`.

### Where the via goes, and why the two tiers are not a preference

In the pad first. For a decoupling capacitor the loop that sets the effective
inductance is pad -> via -> plane -> via -> pad, so every millimetre of stub is
loop the capacitor has to drive and an in-pad via makes the term zero. D-024
chose ten layers *expecting* to need filled-and-capped in-pad vias and
`examples/alpha15/alpha15_layout.yaml` declares `via_in_pad: true`; this is the second
stage to read that declaration rather than restate it (D-034).

Decoupling capacitors are ordered first, from
`Instance.attributes["decouples"]` -- the record D-009 put in at capture time
so that "which IC does this capacitor serve" has a stated answer. Two pads
contending for one patch of board is the normal case at 0402 pitch, and the pad
whose inductance is on a critical path should get the tighter site.

Through-hole pads are skipped and **counted**: a plated barrel already crosses
every layer, so a via beside it connects nothing new. 40 of the 966 pads, 38 of
them `GND`. Counting rather than dropping them is what keeps "this pad got
nothing" distinguishable from "there was nowhere to put it".

The count is 40 and not 54, and the difference is worth stating. 671 `GND` pads
split 617 SMD, 38 through-hole and **16 card-edge fingers**; a finger is plated
surface copper on one face and crosses nothing, so it needs a via exactly as an
SMD pad does. Reading "not SMD" as "already in the plane" would write off 16
pads of the board's ground as connected when they are not.

Three policies, measured on one board -- the D-045 placement, same 1655
segments, same 513 router vias, same pours, policy the only variable, and
`joined` is KiCad's own connectivity from `kicad_zonefill.py`:

| policy | vias | in pad | stub | necked | blocked | pads joined | unconnected | DRC |
|---|---|---|---|---|---|---|---|---|
| none | 0 | -- | -- | -- | -- | **21** | 1396 | 71 |
| in pad only | 560 | 560 | 0 | 0 | 344 | 574 | 843 | 71 |
| short stub only | 712 | 0 | 712 | 191 | 212 | 714 | 708 | 71 |
| **both** | **737** | **560** | **177** | **69** | **169** | **752** | **671** | **71** |

Read the third row carefully, because it is the one that looks like it wins.
Stub-only reaches more pads than in-pad-only -- but 191 of its 712 stubs have
to **neck to the 0.10 mm minimum trace width** to fit between neighbouring
balls, and a 0.10 mm neck on a supply pad is a conductor decision nobody made.
The last row gets the coverage without most of the necks, and the reason is
that the tiers are applied *globally*: every pad is offered an in-pad via
before any pad is allowed to spend board area on a stub. Interleaving them per
pad -- try in-pad, else stub, next pad -- was measured and is worse on both
axes: 673 vias, 555 of them in pad. A greedy stub taken early is a via site an
in-pad candidate needed.

Two smaller knobs, both measured and both left alone. The stub width is a
ladder, widest first: as wide as the land, then the minimum trace, decided per
site rather than per board -- insisting on the wide one costs 58 vias, and
taking the narrow one everywhere costs 122 extra necks. Extending the stub
search to 1.2 mm with 32 directions and a 0.05 mm step finds **18 more vias
out of 737** for four times the runtime, so 0.8 mm / 16 directions / 0.1 mm is
where the return stops.

### It runs after the router, and the price is not completion

The fanout has to run before the search, because a ball it escapes still needs
a channel afterwards, and D-044 paid for that: `ddr4_clk` 25/30 -> 15/30. A
plane via needs no channel -- it drops into copper that already covers the
layer and nothing routes to it -- so it can take whatever the router left.

Measured anyway, because "it cannot move" is a claim and not a measurement.
Five seeds, D-044's configuration, `plane_vias` the only variable:

| | seed 0 | 1 | 2 | 3 | 4 | mean | best |
|---|---|---|---|---|---|---|---|
| before | 57.7% | 52.1% | 57.4% | 56.9% | 55.2% | **55.85%** | 57.7% |
| after | 57.7% | 52.1% | 57.4% | 56.9% | 55.2% | **55.85%** | 57.7% |

Identical seed for seed, and to the individual net: 206, 186, 205, 203 and 197
of 357 routed in both columns. Not approximately -- it is the same
`RouteResult`, because the stage cannot run until the last search has
finished. The `before` row also reproduces D-044's published 55.9% mean and
57.7% best, which is what says the comparison is against the right baseline.

The price is coverage, and 169 pads is not a rounding error. **82 of them are
one part and one inequality.** PCBWay's `via to track clearance` is 0.254 mm
hole-to-copper, so a 0.42/0.20 mm via must keep 0.404 mm from a 0.10 mm track's
centreline. The router's own model keeps a trace `clearance + trace/2` =
0.14 mm off a pad's *edge*, which at a 0.40 mm ball is 0.34 mm from its centre.
Every trace in that 64 um band is legal exactly where it stands and forbids the
via in the pad it passes -- and U1's top-layer escape traces run through it.
Every blocked ball on the FCVG784 is that, checked cause by cause; not one is a
pad or a via conflict.

### Hole-to-hole is edge to edge, and this project could not see it

The binding rule for a via near another net's via is not the copper one and not
the hole-clearance one. It is PCBWay's `hole to hole clearance (different
nets)`, 0.5 mm, and KiCad measures it **edge to edge**: two 0.20 mm drills need
**0.70 mm** between centres, against the 0.564 mm `max(via_pad + clearance,
via_pad/2 + drill/2 + hole_clearance)` implies.

Measured, not assumed. A probe board of different-net via pairs at 0.30 to
0.70 mm reports `hole_to_hole` with `actual 0.4000 mm` for the 0.60 mm pair --
0.60 minus the two 0.10 mm radii, which settles the question. The same probe
found the rule fires at **warning** severity in this project's `.kicad_pro`,
and every DRC count in this file comes from `kicad-cli pcb drc
--severity-error`, which never showed it.

Which means the board already violates it, and nobody knew. `--severity-all`
on the D-045 board reports **168 `hole_to_hole` findings, every one via to
via**: 162 different-net at down to `actual 0.3700 mm` -- 0.57 mm between
centres against the 0.70 mm the rule needs -- and 6 same-net. They come from
the router and the fanout, whose shared term is
`max(via_pad + clearance, via_pad/2 + drill/2 + hole_clearance, 0.5)` =
0.589 mm, and which reads the vendor's 0.5 mm as a *centre-to-centre* figure.
It is not. That is a pre-existing defect this measurement exposed rather than
one this stage introduced, and it is recorded in `TODO.md` rather than fixed
here: correcting it changes the router's via lattice and therefore every
completion number in D-044.

This stage enforces the edge-to-edge reading, 0.70 mm, and the count is
**168 before and 168 after**: 737 new vias, not one new finding.

The same-net floor is separate and also real -- `via to via clearance (same
nets)` is 0.254 mm edge to edge, 0.454 mm between centres -- and it is what
stops this stage from stitching a ground plane solid under a BGA.

### Result

Same placement, same routing, plane vias the only difference. Every row but
the completion one is the D-045 board -- seed 3, no fanout, 1655 segments --
reproduced exactly, so the "before" column is D-045's own published figures:

| | before | after |
|---|---|---|
| vias / segments | 513 / 1655 | **1250 / 1832** |
| pads joined to their own pour | **21** of 966 | **752** of 966 |
| `GND` | 19 / 671 | **522** / 671 |
| `VDD_1V05` | 0 / 62 | **47** / 62 |
| `VDD_1V8` | 0 / 71 | **53** / 71 |
| `VDD_2V5` | 1 / 71 | **54** / 71 |
| `VDD_3V3` | 1 / 91 | **76** / 91 |
| unconnected items (KiCad, uncapped) | 1396 | **671** |
| DRC, `--severity-error` | 71 | **71**, same three categories |
| DRC, all severities | 1060 | **871** |
| `isolated_copper` | 199 (capped) | **9** |
| `hole_to_hole` / `holes_co_located` | 168 / 9 | **168 / 9** |
| schematic parity | 0 | 0 |
| completion, seed 0 (D-044's fanout configuration, not this board) | 57.7% | **57.7%** |
| `VDD_3V3` pour reach / copper | 47 of 91, 3 098 mm2 | **91 of 91, 4 864 mm2** |
| plane Gerbers, each | 529 583 - 798 515 B, `G36` 1-385 | **856 123 - 1 889 111 B, `G36` 1-476** |

Three things the after column costs, all honest and all warnings rather than
violations. `via_dangling` goes 0 -> 1, a plane via whose fragment of pour
KiCad removed anyway. Two more zones are dropped as empty, 4 -> 6. And
`VDD_2V5`'s pour *reach* falls from 71 of 71 to 62 while its **joined** count
rises from 1 to 54 -- island removal deleting small fragments that now have
better-connected neighbours. All three are the island-removal behaviour D-045
characterised, and none is a rule violation.

### What is still missing

- **169 pads have no via**, 82 of them under U1 for the trace-clearance
  reason above. The fix is not a longer stub; it is either the fanout learning
  about plane balls before the router runs, or the router learning that a ball
  it routes past may still need a via. Both are new capability, and both would
  trade against completion the way D-044 did.
- **The stage claims nothing about current density.** One via per pad on a
  3.8 A rail is a decision about connectivity, not about ampacity; 46 vias on
  `VDD_1V05` is plausibly enough and nothing here checks it. The 69 stubs
  necked to 0.10 mm are the sharper version of the same gap.
- **A stub is a trace on the outer layer**, and 177 of them consume top- and
  bottom-layer area that a later routing pass would want. Because this runs
  last, nothing measures that cost -- it would only appear if the flow ever
  routes again afterwards.


---

## D-047 -- Spreading the placement to use the whole board is not reachable from outside, and Freerouting does not beat this router

**Status:** accepted -- two measured negative results
**Date:** 2026-09-03

Two hypotheses were tested against the 44% of nets this board cannot route.
Both are now settled, and neither is the answer.

### 1. Freerouting does not outperform `bdgen.layout.route`

D-044 built the dogbone fanout the router's docstring had asked for since it
was written, taking mean completion from 50.6% to 55.9%. The remaining
hypothesis was D-026's: that a mature rip-up-and-reroute autorouter with real
congestion history would unlock the rest. Freerouting 2.3.0 (with Java 25;
`tools/freeroute.py` drives it through Specctra DSN/SES) was run on the same
placement with the copper stripped, so both routers solved the same problem.

Judged by KiCad's own DRC on both boards:

| | bdgen | Freerouting |
|---|---:|---:|
| unconnected items | 499 (capped) | 497 (capped) |
| tracks laid | 1654 | **4915** |
| DRC **errors** | **71** | **257** |
| of which `hole_clearance` | 0 | **199** (capped) |
| of which `clearance` | 0 | **22** |
| wall clock | ~200 s | **84 min/pass** |

Freerouting laid three times the copper for the same connectivity and
produced 199 hole-clearance and 22 clearance errors where this router has
none -- because this router fails a net rather than emit copper that breaks a
rule, and that is the property worth keeping. It converged and stopped itself
at +0.00% improvement with, by its own count, 513 unrouted and 126
violations.

It also lost on the specific problem that motivated the comparison: its own
fanout stage escaped **1256 of 2053 SMD pins (61.2%)** and gave up after 12
passes with "no progress for 3 consecutive passes", where D-044's generator
escapes **195 of 195** connected balls on U1.

The bridge is kept as a measurement tool. The premise behind it is retracted.

### 2. The board cannot be spread through the public weights

The board is 102 x 99 mm and correctly sized (D-010), but courtyard occupancy
down it is very uneven -- measured per 10 mm band: **0.10** at the top,
**1.00** at 50-60 mm where U1's 25 x 25 mm BGA sits, 0.23 immediately above
it. Since U1 is on 131 of the 172 unrouted nets, the crowding and the routing
failure are in the same place, so evening the distribution is a reasonable
hypothesis.

`cost.density` is exactly the right term for it -- its docstring says "the
squared deviation of each bin's occupancy from the board average, so it
equalises rather than merely caps -- which is what stops a placer piling
everything into one corner and calling the rest of the board empty".

It does not work, at any weight reachable from outside:

| weights | band stdev | top band | HPWL |
|---|---:|---:|---:|
| baseline (`density=1`) | 0.2572 | 0.10 | 12700 |
| `density=8` | 0.2591 | 0.09 | -- |
| `density=160` | **0.2750** | 0.08 | 12760 |
| `density=160, overlap=6400` | 0.2634 | 0.11 | 14168 |

A **160-fold** increase makes the distribution *worse*, and raising overlap
alongside it costs 11.6% wirelength for no gain. The starved top band stays
starved throughout.

The mechanism is `analytic.spread0`, default **0.0005**, which multiplies both
`Weights.density` and `Weights.overlap` -- so `density=1` is really 0.0005 and
even 160x reaches only 0.08. `spread0` is not exposed through
`pipeline.run`, and the analytic stage additionally spends `spread_start` of
its run on wirelength alone before any spreading begins, then legalisation and
constraint repair move parts afterwards.

### What this leaves, and the part worth acting on

`spread0` **was** swept when it was tuned, and the table is still in
`analytic.py`:

```
spread0   global HPWL   overlap ratio   legalised HPWL   net separation
0.0       4851          1.958            9517             92.3
0.0005    8132          0.011            9183             77.9  <- chosen
0.08     11546          0.000           11644            129.0
```

It was chosen to minimise **legalised HPWL**. Nobody asked what it does to
**completion** -- and the row that was rejected has net separation 129 against
77.9, on precisely the Cheng, Ho & Holtz metric this project cites for "25%
shorter routed wirelength, 50% fewer vias and 79% fewer design-rule
violations". The rejected setting is better separated by the measure the
placer's own literature says predicts routability, and was discarded on a
metric that does not.

So the honest position is not "spreading does not help" -- it is **untested,
because the knob that would test it is not reachable and the one sweep that
moved it scored the wrong thing.** Answering it properly needs a change inside
`bdgen`: `spread0` exposed through `pipeline.run`, or a placement objective
that targets board-area utilisation directly rather than bin overlap, plus
legalisation that preserves spread instead of undoing it. That is a placement
change, not a parameter, which is why it is recorded here rather than done.

### 3. Answered: spreading the placement routes **worse**, and net separation does not predict it

`spread0` is now a parameter of `pipeline.run` (default `None`, so nothing
existing changes), which made the untested question above testable. Five
seeds, fanout and plane vias exactly as D-044/D-046 ship them, `spread0` the
only variable:

| `spread0` | mean | best | band stdev | worst band | HPWL | net sep |
|---|---:|---:|---:|---:|---:|---:|
| **0.0005** (shipped) | **55.85%** | **57.70%** | 0.2766 | 0.03 | 12287 | 142.3 |
| 0.02 | 52.10% | 54.90% | 0.2435 | 0.07 | 14034 | 183.6 |
| 0.08 | 51.88% | 54.34% | 0.2386 | 0.09 | 14158 | 177.6 |

The baseline arm reproduces D-044 exactly -- 55.85% mean, 57.70% best, all
five per-seed figures identical -- so the harness is measuring the shipped
configuration and the differences belong to `spread0`.

**The spreading worked.** Band unevenness fell 0.2766 -> 0.2386 and the
starved band rose from 0.03 to 0.09-0.15 occupancy: the placement genuinely
used more of the board, which is what the earlier `Weights.density` attempts
never achieved. This is the guard doing its job -- a completion change with an
unchanged distribution would have been seed noise, and twice today it was.

**And completion fell, monotonically, by about 4 points.** Four of five seeds
were worse; only seed 1 improved (52.1% -> 53.5%). Wirelength rose 15%
(12287 -> 14158 mm), which is the mechanism: a spread placement makes every
net longer, and longer nets cross more territory and contend for more of it.
For this router, compactness is worth more than free area.

**The most interesting part is that net separation moved the wrong way.** It
*improved* with spreading (142.3 -> 183.6) while completion got worse. That is
the Cheng, Ho & Holtz metric this project cites for "25% shorter routed
wirelength, 50% fewer vias and 79% fewer design-rule violations", and on this
board it anticorrelates with the thing it is supposed to predict. The metric
is not wrong in its own terms -- the hulls really are better separated -- but
it is not a proxy for what this router can complete, and it should not be
treated as one.

### Consequence

The original tuning chose `spread0 = 0.0005` to minimise legalised HPWL. It
turns out to be the right choice for routing completion too, so the concern
that it had been optimised against the wrong objective is resolved: here the
two objectives agree. The visible empty band at the top of the board is a real
property of the placement and it is **not** costing routability -- filling it
costs 4 points of completion.

`spread0` stays exposed. It cost one parameter, it turned an unanswerable
question into a measured one, and the answer is worth having written down.

---

## D-048 -- Functional blocks get a region of the board, because the graph the placer reads cannot say they are blocks

**Status:** accepted
**Date:** 2026-09-04

### Context

The placer implemented every objective its literature reports -- weighted-average
wirelength, bin density, the Cheng/Ho/Holtz net-separation margin, Louvain
cluster cohesion, an aux-to-parent association term -- and had no notion of a
*functional block occupying a part of the board*. Measured on the shipped
placement (`out/best/alpha15.kicad_pcb`, seed 0, 57.70% routed), using
`SCHEMATIC_BLOCKS` membership expanded by the ownership the capture already
records (D-009, D-041):

| block | parts | mean radius | span X x Y |
|---|---:|---:|---|
| power | 110 | 37.7 mm | 98.0 x 91.3 mm |
| reference | 16 | 26.3 | 80.4 x 22.0 |
| expansion_debug | 8 | 25.9 | 72.4 x 69.7 |
| soc | 84 | 18.5 | 50.9 x 48.2 |
| usb_console | 23 | 14.3 | 77.5 x 29.8 |
| rf_dac | 33 | 6.1 | 31.2 x 25.6 |

The board is 102 x 99 mm, so the power section covers essentially all of it. The
one tight block is tight because `examples/alpha15/alpha15_layout.yaml` anchors it there,
not because the optimiser did anything.

**The root cause is a deliberate and correct decision one level down.**
`graph.build(ignore_power=True)` drops every rail and plane net from the
placement graph, and it should: a 200-node ground net asserts that every part on
the board is adjacent to every other part, which is meaningless and numerically
dominant. The consequence is that a regulator and its output capacitor -- who
share only a rail -- and every one of the 329 support parts whose only two nets
are a rail and GND enter the optimiser with **no connectivity signal at all**.
`cost.cohesion_cost` cannot fix it, because the clusters it reads are computed
from that same graph. `Weights.assoc` at 6.0 was the only thing holding a decap
to its owner, and nothing at all held the power section together.

The information that says those parts belong together is not in the netlist. It
is in `design.metadata["schematic_blocks"]` plus `attributes["decouples"]`, both
of which already existed, both declared for the *schematic* emitter, and neither
of which the placer had ever opened.

### Options considered

* **Raise `Weights.cohesion`.** Rejected on the mechanism above: the term reads
  cluster membership, and the clusters cannot contain the information. Same
  failure D-021 and `cost.supply_nets` already recorded from the other
  direction -- a weight can only win where nothing else is pulling, and here
  nothing at all was pulling.
* **Put the rail nets back into the clustering graph.** Rejected: it would fix
  the block grouping by breaking the thing `ignore_power` exists to prevent,
  across every other objective that reads the same graph.
* **Partition the board and forbid a part from leaving its partition.**
  Rejected. A two-sided constraint makes a region a *target*, which is
  spreading, and D-047 measured what spreading costs this router: band stdev
  0.2766 -> 0.2386 for **four points of completion**, because wirelength rises
  15%. The penalty here is one-sided instead -- zero anywhere inside the
  rectangle -- so wirelength and association still decide the arrangement and a
  block does not expand to fill what it was given.
* **Derive the blocks in the placer, from net names or part classes.** Rejected
  for the reason D-041 rejected it for the schematic: which parts belong
  together is a fact about the circuit, and a stage guessing it re-guesses on
  every run and is wrong silently.
* **Fence every member of a block, decoupling included.** Measured and rejected
  -- see "The variant that scored better on the metric", below.

### Decision

`bdgen/layout/floorplan.py` runs as **stage 2b**, after seeding (which produces
the locked placements it needs) and before global placement (which it bounds).

1. **Membership** is `schematic_blocks` expanded transitively through
   `attributes["decouples"]`: 12 blocks over 399 parts. The 37 parts whose
   ownership chain reaches no block anchor get **no region and are reported**,
   because inventing a home for them is the D-009 error in reverse.
2. **A declared `Proximity(a, b)` that crosses a block boundary moves `a` into
   `b`'s block**, with everything `a` owns. `Proximity` is asymmetric in this
   codebase and always has been -- `a` is the part that yields. This is D-021
   restated for regions: an LDO belongs to the domain it feeds, and
   `SCHEMATIC_BLOCKS` is a *page* grouping, not a floorplan. On this board it
   moves U27, U28, U29, U30, U33 and Y3.
3. **Slicing** is recursive bipartition. At each node the block set is split in
   two, the rectangle is cut in proportion to the two groups' *free* courtyard
   area, and the split minimises `cut/total + 2.5*lock_misfit + 0.5*aspect`.
   Minimising the cut is what makes heavily interconnected blocks adjacent:
   two blocks with a lot between them are expensive to separate, so the
   recursion separates them last and leaves them sharing a boundary.
4. **The affinity graph keeps the power nets**, unlike everything else in the
   flow. At component level a rail carries no locality; at *block* level
   `VDD_1V0_PHY` joining the regulator block to the Ethernet block is exactly
   the adjacency a human floorplanner honours.
5. **Locked parts get no region** -- a bound on where a part may go says nothing
   about a part that cannot go anywhere -- but they pull their block's rectangle
   to them, and it is grown to take them in, capped at 40% of the board unless a
   declared proximity binds a free member of that block to that anchor.
6. **`cost.region_cost`** is the one-sided containment penalty, `Weights.region`
   10, carried by the analytic placer's gradient, by the legaliser's constraint
   step, and by the free-space search's candidate scoring.
   **`layout.block_region`** (warning, one violation per block rather than per
   part) reports what is left outside.

### Three things that had to be measured, two of which contradicted the first reading

**A slicing floorplan degenerates into slivers, and the lock term is why.**
Left free to choose the cut axis, the search picked whatever suited the locked
anchors -- six of the seventeen locked parts are SMAs down the left edge, so
every block holding one wanted to reach x = 2 -- and produced full-width
98 x 9.7 mm strips. Summing raw anchor gaps made it worse still: with shield
cans enforced, `adc_ch0` arrives with 27 of its 29 members already locked and
`reference` with none, so one block outvoted the entire board's cut weight and
`reference` got a 7.7 x 95 mm strip, narrower than several of the parts meant to
sit in it. Fixed by cutting the longer axis always, and by averaging the misfit
per block and per anchor rather than summing it.

**Capping the anchor growth by a multiple of the block's allocation refused
exactly the growth that mattered.** An allocation is sized on *free* members, so
`rf_dac` -- 22 of 33 members locked inside cans -- reads as 3x growth for taking
in its own cans, while `board_features` (three fiducials in three corners, two
free test pads) reads as 83x for a region covering 68% of the board. No multiple
separates those two; the absolute fraction of board claimed does.

**Region overhang is created downstream, and stage 5 was the largest source
until the block membership was corrected.** With the schematic grouping taken
literally, total overhang went 96 mm after global placement to **2046 mm** after
constraint repair, and `power` went back from 17.3 mm mean radius to 30.0 --
stage 5 dragging U28, U30 and their support parts to the loads the requirements
file declares for them. Nothing was wrong with the repair; the floorplan had
asserted something the design had already contradicted. After the
`follow_declared_proximity` correction the same figure is 557 mm.

### The variant that scored better on the metric, and why it was not taken

Every member of a block carried the containment term in the first version,
decoupling capacitors included. On seed 0 that looked clearly wrong --
`power.decap_distance` 102 -> 132 violations, decap median 2.81 -> 3.56 mm --
and the mechanism looked obvious: `Weights.region` is 10 and `Weights.assoc` is
6, so a capacitor whose owner had been pulled to the edge of its region by a
declared bound was held inside while the association could not pull it out.
U28's four capacitors ended 16.7 mm from it.

**Over five seeds that explanation does not survive**, and the correction is
worth more than the fix:

| | baseline | fence every member | support parts exempt |
|---|---:|---:|---:|
| completion, mean of 5 | 55.85% | **56.86%** | 56.02% |
| completion, best | 57.70% | **60.22%** | 58.26% |
| `power.decap_distance`, mean | 114.6 | 119.2 | 120.0 |
| decap median, mean of 5 | 3.04 mm | 3.25 mm | 3.19 mm |
| HPWL, mean | 12287 mm | 12298 mm | **11988 mm** |
| parts outside their region | -- | 64-82 | **8-11** |
| `layout.matched_distance` per seed | 2.2 | 1.4 | **0.4** |

The exemption does not recover the decoupling regression: 119.2 against 120.0 is
nothing, and the seed-0 improvement that motivated it was noise. **The
regression is legalisation's, not the floorplan objective's** -- measured per
stage on seed 0, the two arms are equal after global placement (decap median
2.34 mm baseline against 2.40 mm floorplanned) and separate only after
legalisation (2.81 against 3.29). A floorplanned placement is locally denser,
and overlap resolution then pushes aux parts further from what they serve. That
is the eviction-quality problem already recorded against `_pull_to_parents`, now
with a second symptom.

Support parts are exempt anyway, on three grounds. The floorplan is actually
honoured (8-11 parts outside their region rather than 64-82). Wirelength and
declared-constraint conformance are both better. And **fencing the capacitors
improves the cohesion *measurement* directly**, because the cohesion report
counts them -- which is a reason to distrust the arm that scores better on it
rather than to prefer it. The completion difference between the two arms,
0.84 points, sits inside a baseline seed band of 5.6 points and is not a result
either way.

### Consequences

Five seeds, `mechanical=None`, fanout and plane vias as
`alpha15_polarfire.alpha15_fanout()` / `alpha15_plane_vias()` ship them. The
baseline arm reproduces D-047 exactly -- 55.85% mean, 57.70% best, all five
per-seed figures identical -- so the harness is measuring the shipped
configuration and the differences belong to the floorplan.

**Block cohesion**, 5-seed means, `SCHEMATIC_BLOCKS` membership unchanged so
before and after are the same measurement:

| block | parts | before | after | span before | span after |
|---|---:|---:|---:|---|---|
| board_features | 5 | 44.5 | **47.0** | 73.5 x 87.6 | 74.3 x 87.1 |
| power | 110 | 36.3 | **26.3** | 94.6 x 91.0 | 89.9 x 70.8 |
| expansion_debug | 8 | 26.4 | 25.5 | 75.2 x 69.7 | 72.4 x 69.7 |
| reference | 16 | 25.3 | **16.0** | 78.5 x 20.6 | 47.3 x 22.2 |
| storage_config | 8 | 22.1 | **10.1** | 72.7 x 51.2 | 36.7 x 21.7 |
| soc | 84 | 18.2 | 17.0 | 49.1 x 45.0 | 41.2 x 48.8 |
| adc_ch1 | 29 | 16.9 | **9.6** | 43.9 x 56.7 | 34.3 x 30.2 |
| adc_ch0 | 29 | 14.3 | **9.7** | 36.5 x 53.0 | 41.6 x 20.4 |
| usb_console | 23 | 14.2 | 11.9 | 73.4 x 29.7 | 38.1 x 39.8 |
| clocking | 29 | 13.3 | 13.5 | 48.1 x 44.5 | 48.8 x 40.3 |
| ethernet | 25 | 8.1 | **10.1** | 65.4 x 55.1 | 35.5 x 37.1 |
| rf_dac | 33 | 7.9 | 8.8 | 35.4 x 25.3 | 39.9 x 26.5 |

Eight of twelve tighter, and the four that are not are worth naming rather than
averaging away. `board_features` is not a circuit -- three fiducials locked in
three corners plus two test pads -- so its "cohesion" is a property of the
artwork; the floorplan makes it worse by confining the two free pads, and
claiming otherwise would be claiming something untrue. `ethernet`, `rf_dac` and
`clocking` were already tight, and their *spans* fall while their radii rise
slightly, which is a block becoming squarer rather than looser.

**Decoupling**, closest pad-to-pad on the shared net -- `power.decap_distance`'s
own `_pad_distance`, not a second implementation of it:

| | before | after |
|---|---:|---:|
| median, mean of 5 seeds | 3.04 mm | 3.19 mm |
| mean | 4.05 mm | 4.06 mm |
| worst, over all 5 seeds | 37.17 mm | **26.61 mm** |
| within 2 mm | 18.7% | 19.2% |
| `power.decap_distance`, mean of 5 | 114.6 | **120.0** |
| `power.decap_distance`, seed 0 | 102 | 128 |

A real cost, mechanism above, and not one this change can fix.

**A measurement warning attached to those figures.** The brief that requested
this work quoted decoupling as median 5.8 mm, mean 7.8, worst 30.9, 0.9% within
2 mm and 80 pairs between 10 and 25 mm. Those are **courtyard-centre to
courtyard-centre**, over all 329 owned support parts. Reproduced exactly on the
shipped board: 5.87 / 7.84 / 30.91 / 0.9% / 81 in band. The rule measures
closest pad-to-pad on the net the two parts share, and on the identical board
that is 2.82 / 3.57 / 21.02 / 19.1%. Both numbers are correct; only one of them
is the one 102 violations were counted against. This is the fourth time on this
project that a diagnostic has recomputed a distance a rule already computes --
RETROSPECTIVE.md tabulates the first four, including this same one.

**Routing**, five seeds:

| | mean | best | per seed |
|---|---:|---:|---|
| baseline | 55.85% | 57.70% | 57.70 / 52.10 / 57.42 / 56.86 / 55.18 |
| floorplan | **56.02%** | **58.26%** | 55.46 / 56.86 / 55.46 / 58.26 / 54.06 |

Nominally better on both, and **not a result**: the arms' per-seed figures
interleave and the gap is a sixth of the baseline's own 5.6-point spread. The
honest claim is that floorplanning does not *cost* completion, which is the
claim that mattered -- D-047 had established that the obvious way to improve
block structure, spreading, costs four points. Mean HPWL falls 12287 -> 11988 mm,
so compactness was kept rather than traded.

**DRC**, seed 0, against `references/PCBWay_ALPHA15.kicad_dru` unmodified:
**71 errors before and after**, in the same three deliberate categories
(`annular_width` 36, `copper_edge_clearance` 18, `drill_out_of_range` 17).
`--severity-all` 963 -> 937; four of its categories sit at KiCad's 199-marker
report cap, so that total is partly a cap and is not a count.

**Courtyard overlap 0.000 mm2 and off-board area 0.000 mm2 on all ten runs.**

**`layout.outside_board`'s seven firings are a rule-context artefact, and both
numbers are right.** The seven are J2-J7, the end-launch SMAs, plus J10, the
card edge -- every part in a `flush` edge group. `cost.outside_area` excludes
*locked* placements by design, which is why `place_summary` reports
`outside_mm2` 0.000; `outside_incl_locked_mm2` is 756.16 mm2 and is entirely
those connector bodies legitimately overhanging the outline. The rule knows to
check a flush part against the outline plus a connector-body allowance rather
than against the margin -- but only if it can see which parts are flush, which
means `constraints` has to be in the rule context. Run with
`{"layout": ..., "layout_ctx": ..., "constraints": cons}` it reports **0**; run
without, **7**, as errors. Nothing is off the board either way, and the fix if
one is wanted is at the call site, not in the rule.

`python -m pytest tests/test_bdgen.py -q`: **141 passed** in 6:04, up from 132.

### Regression guards

`test_floorplan_assigns_every_part_to_one_block_or_reports_it`,
`test_floorplan_regions_fit_the_board_and_hold_their_largest_part`,
`test_floorplan_leaves_locked_placements_exactly_where_they_were`,
`test_floorplan_region_reaches_an_anchor_a_declared_bound_names`,
`test_a_declared_proximity_moves_a_regulator_into_the_block_it_feeds`,
`test_region_gradient_matches_finite_difference`,
`test_block_region_rule_fires_when_a_part_leaves_its_region` (rule-auditor
discipline: fires on a part dragged out of its region, silent on a good
placement, silent when no floorplan ran),
`test_floorplanning_tightens_the_blocks_it_was_built_for` (both membership
views, and it asserts HPWL does not rise, so the improvement cannot be bought by
spreading), and
`test_a_design_without_blocks_is_untouched_by_the_floorplanner`.

### What this does not do

Regions are rectangles, so an L-shaped block cannot be expressed. Adjacency
between heavily-connected blocks comes from minimising the cut, not from
reserving a routing channel between them. The FPGA's bank geometry -- which
fixes which side of the package a block's nets emerge from -- is in the library
and still unread by the placer. And the floorplan is progressively undone
downstream: region overhang on seed 0 goes 133 mm after global placement to
363 mm after legalisation to 557 mm after constraint repair, some of which is
stage 5 correctly satisfying declared bounds and some of which is the eviction
quality already recorded in TODO.md.

## D-049 -- Spreading the board is worth two points of routing once the blocks have regions, reversing D-047

**Status:** accepted
**Date:** 2026-09-04

### Context

D-047 measured `spread0` and concluded that filling the empty board space costs
this router four points of completion (55.85% -> 51.88% at `spread0 = 0.08`),
because wirelength rose 15%. It closed with: *"The visible empty band at the top
of the board is a real property of the placement and it is **not** costing
routability -- filling it costs 4 points of completion."* `floorplan.py`'s header
then cited that result to rule the question closed: *"a floorplanner that spread
the board would be re-running an experiment that has already been answered."*

**That sweep predates D-048.** It spread a placement in which nothing bounded a
functional block, so raising `spread0` smeared every block across the board and
lengthened every net. The region term did not exist. Asked again whether the
board could be evened out, the honest answer was that the question was open in
exactly one configuration nobody had run: spreading *with* the regions holding
the blocks together.

An intermediate hypothesis was wrong and is recorded so it is not retried:
spreading the blocks *as units* rather than the parts looked like it should be
cheaper, since it lengthens only inter-block nets. Decomposing HPWL with
`cost.hpwl_per_net` (checked against `cost.hpwl`: 12069 both ways) shows
**73.5% of wirelength already crosses a block boundary**, over 152 nets against
197 intra-block. Block spreading is D-047's mechanism, not an alternative to it.

### Measurement

Seven seeds, paired, floorplanning on in both arms, `spread0` the only variable,
fanout and plane vias exactly as D-044/D-046 ship them:

| seed | `spread0` default | `spread0 = 0.08` | delta |
|---|---:|---:|---:|
| 0 | 55.46% | 59.38% | +3.92 |
| 1 | 56.86% | 56.86% | 0.00 |
| 2 | 55.46% | 56.30% | +0.84 |
| 3 | 58.26% | 57.70% | -0.56 |
| 4 | 54.06% | 60.78% | +6.72 |
| 5 | 57.70% | 58.82% | +1.12 |
| 6 | 56.86% | 58.54% | +1.68 |
| **mean** | **56.72%** | **58.96%** | **+1.96** |

Five wins, one tie, one loss; delta stdev 2.35, so the mean sits about 2.2
standard errors from zero. Suggestive rather than conclusive on completion
alone -- but the distribution moved the way the hypothesis required, on every
seed: band unevenness 0.1982 -> 0.1826, the starved band 0.096 -> 0.136 (+42%),
and block cohesion *tightened* 16.28 -> 15.52 rather than loosening. Wirelength
still rose, 11944 -> 12468 (+4.4%), so the mechanism D-047 identified is intact;
what changed is that the regions stop the extra length from dissolving the
blocks, and 4.4% is a third of D-047's 15%.

The `spread0 = 0.02` arm was measured too (three seeds, 54.62-59.66%) and
dropped: widest spread of any arm and a mean between the other two.

### Decision

Build this board with **`spread0 = 0.08`**. `pipeline.run`'s default is
unchanged -- the evidence is for this board with these regions, and every other
number in this file was measured at the default.

Corrected in `floorplan.py`: the header claimed spreading was a settled question.
It was settled only for the configuration that existed when it was measured.

### Also measured, and rejected

**Moving U1 off the board centre.** U1 sits at (51.0, 49.5), the exact centre,
in the two densest bands, and carries 131 of the 172 unrouted nets -- so
relieving it looked targeted rather than global. Two seeds each at y = 40, 32
and 24 against a centre control, all on `spread0 = 0.08`:

| U1 y | mean completion | HPWL |
|---|---:|---:|
| 49.5 (control) | **58.12%** | **12520** |
| 40 | 54.90% | 14602 (+17%) |
| 32 | 56.86% | 15075 (+20%) |
| 24 | 54.62% | 15577 (+24%) |

Every arm worse, HPWL monotone in distance from centre, and -- decisively --
the starved band did not move (0.021-0.031 against the control's 0.022-0.023),
which was the entire rationale. Moving the hub relocates the dense region
instead of filling the empty one. U1 stays at centre.

### What this does not claim

The top band is still starved and this does not fix it; it improves it. The
reference board fills that band and we do not, and that is a part-count
difference as much as a placement one -- Koheron's top side carries roughly
800-900 parts against our 436, measured from their assembly drawing after
discarding 1559 sub-0.3 mm2 regions that are pads rather than components.

## D-050 -- The scarce resource is via sites, not trace cells; and "499 unconnected" was never the routing gap

**Status:** accepted
**Date:** 2026-09-04

### What was asked, and what was measured

Routing had been stuck near 59% through every parameter this project exposes.
The first question was which failure mode dominates, so the 145 nets a full
greedy run fails were each routed **alone** on a grid carrying no other net's
copper:

    routes alone : 124  (85.5%)   -> lost a race for shared territory
    fails alone  :  21  (14.5%)   -> no representable path at all

The 21 concentrate exactly where `route.py`'s header predicts -- 11 on the DDR4
FBGA-96, the rest on U15, the RJ45 and two 0.5 mm-pitch parts -- so the grid's
inability to represent the BGA escape channel is real but worth about six
points, not the "single biggest reason nets fail here" the header claims.

**That measurement was right and the conclusion drawn from it was wrong.**
"Contention" was read as contention for *trace cells*, and PathFinder
(McMurchie & Ebeling, FPGA'95) was implemented on that basis in
`bdgen/layout/negotiate.py`.

### Why negotiated congestion does not work here

It appeared to work spectacularly -- 59.38% -> 76.19% -- and the board carried
**201 shorting items and 501 clearance violations** against a baseline of 71.
`RouteResult.completion` counts nets *committed*, not nets *legally* committed,
and `RouteGrid.commit` claims cells without checking them because every prior
caller had come from `route_net`, which only ever searched legal cells.

With the via keepouts modelled, it does not converge at all: over-used cells
oscillate between 19 000 and 25 000 over 30 iterations and 48 minutes, with no
downward trend, against 7504 -> 8 in ten iterations when they were ignored.

The reason is a measurement:

| resource | cells consumed | share of grid |
|---|---:|---:|
| via keepouts (1364 through vias, overlaps counted once) | 206 312 | **20.0%** |
| every component courtyard, all 436 parts | 17 769 | 6.9% |

Every via here is a **through** via, so one layer change blocks a 7x7 cell
square on *every* signal layer. The contended resource is the via site, and
PathFinder over trace cells negotiates the wrong thing. It also explains the
isolation experiment: a net routed alone can put its vias anywhere.

### What followed from it, and worked

A fifth signal layer -- converting `L6_GND3`, which is a fourth GND plane
today -- attacks the measured constraint directly. Same placement, same seed,
same fanout:

| stackup | completion | nets | vias | time |
|---|---:|---:|---:|---:|
| 4 signal (shipped) | 59.38% | 212/357 | 1364 | 72 s |
| 5 signal (L6 -> signal) | **63.59%** | 227/357 | 1374 | 55 s |

**+4.2 points, and faster.** The best single lever found in a day of them.

It is not free, and the trade is the decision here rather than the number.
`L6_GND3` is declared as an analogue ground island under the converters and is
only a plain fourth GND plane because the capture has one `GND` net; the day an
`AGND` net exists, that layer is spoken for. `isolated_copper` also went 14 ->
30 and `via_dangling` 23 -> 27.

### The larger finding: 499 unconnected items was never the routing gap

`bdgen verify` (new, see below) breaks the count down by net:

    GND 284, VDD_1V2_DDR 112, VDD_1V8 82, VDD_1V05 48, VDD_1V0_PHY 36,
    PWR_GOOD 30, VDD_2V5 28, DEV_RESET_N 16

It is dominated by **plane** nets, whose pads have no via down to their pour --
GND has 3 plane zones and 674 vias and still leaves 284 pads unreached. That is
why the number is **499 on the routed board, 499 on the five-layer board, and
499 on the empty board of D-035**: signal routing barely moves it.

So the power distribution is substantially unconnected, and it is a more
fundamental defect than the 36% of unrouted signals. It was invisible because
one number was read as meaning something it never measured.

### Decision

Keep `spread0 = 0.08` and the shipped 4-layer stackup for now; the fifth signal
layer is a real +4.2 points and a real trade, and the analogue-ground question
belongs to whoever owns the analogue performance.

Fix the plane connectivity before chasing further signal completion. 499
unconnected power and ground pads outrank 130 unrouted signals.

`negotiate.py` stays, unused by default, with this recorded in its header: the
algorithm is right for contention and this board's contention is not the kind
it negotiates. Reviving it means negotiating **via sites**, or making vias
blind/buried so a layer change stops costing all four layers.

## D-051 -- The board has a fixed connection budget; scheduling the plane vias only decides who spends it

**Status:** accepted
**Date:** 2026-09-04

### Context

`bdgen verify` (D-050) showed that the 499 unconnected items are dominated by
**plane** nets -- GND 284, VDD_1V2_DDR 112, VDD_1V8 82 -- whose pads have no
via down to their pour, not by unrouted signals. `planevia`'s own accounting
agreed and named the cause: 169 pads have no legal site and **82 of them are
blocked by a routed trace**, because PCBWay's via-to-track rule needs 0.404 mm
from a 0.10 mm track's centreline while the router's grid model keeps that
trace only 0.34 mm off a 0.40 mm ball's centre. Every trace in that 64 um band
is legal where it stands and kills the via.

`route`'s docstring justified running the stage last on the grounds that a
pad-to-plane via "needs no channel at all, so it can take whatever space is
left and cost the router nothing". True, and half the ledger: it costs the
router nothing and costs the power distribution 169 pads. The other side had
never been measured, so `plane_vias_first` was added to measure it.

### Measurement

Same placement, same seed, same fanout, `spread0 = 0.08`. Judged by
`bdgen verify`, not by `RouteResult.completion`:

| plane vias | signal completion | plane vias placed | blocked pads | GND unconnected | **total unconnected** | DRC |
|---|---:|---:|---:|---:|---:|---:|
| after (shipped) | 59.38% | 702 | 207 | 240 | **499** | 71, all waived |
| **before** | 36.97% | 879 | 28 | 48 | **499** | 71, all waived |

Running first works exactly as intended on its own terms: blocked pads 207 ->
28, GND unconnected 240 -> 48. And the **total is identical**. The 192
connections the power network gained, the signals lost, because 80 fewer nets
routed.

**That is the result.** The board has a fixed connection budget at this
capacity, and ordering the two stages against each other only decides which
half of the design spends it. It also explains why every scheduling experiment
in this project has netted out near zero.

### Two defects found on the way, both mine, both in guard code

* `claim_on_grid` and `preroute_legal` both looked up `grid.claims` for a net
  id. `claims` is rip-up bookkeeping keyed `name -> (cells, vias)`; the id is
  in `grid.net_id`. So `claim_on_grid` reserved **nothing** -- 879 plane vias
  went onto the board as unclaimed copper and the router routed over them, 191
  shorting items -- and `preroute_legal` compared an int against a tuple and
  returned False for every path it was ever given. **A guard that rejects
  everything looks exactly like a guard that works**, which is why the
  negotiated-routing rejection in D-050 needs re-reading: the algorithm's
  failure to converge stands on its own evidence, but the commit-time rejection
  does not.
* A plane via is placed in exact millimetres -- in a pad or on a stub -- so
  claiming it at the *nearest grid cell* understates its extent by up to half a
  cell. The router then put its own vias 0.50 mm centre-to-centre from plane
  vias where two 0.42 mm pads need 0.51 mm: 20 clearance violations all reading
  "actual 0.0800 mm" against 0.0900 mm, the half-cell exactly. `claim_on_grid`
  now claims `via_radius + 1`.

### Decision

Keep the shipped order. 59.38% of signals with 240 GND pads unreached is not
obviously worse than 36.97% with 48, and at equal totals the choice should be
made on which connections matter -- which is an electrical question, not a
router one.

**Stop scheduling and buy capacity.** The only lever that moved the total is
the fifth signal layer (D-050, +4.2 points). `plane_vias_first` stays,
defaulting off, as the way to make that trade once the capacity exists.

## D-052 -- Eight power rails had no copper at all, and three correct metrics hid it

**Status:** accepted
**Date:** 2026-09-04

### The defect

`bdgen verify`'s uncapped cross-check (D-050) reported **155 nets with two or
more pads and no copper**, worst first: `VDD_1V2_DDR` 57 pads, `VDD_5V0_ADC`
40, `VDD_3V3_CLK` 27, `VDD_5V0` 22. All power rails.

`benchmark.BoardContext._build_nets` removes a net from `routable_nets` when
`len(pads) >= PLANE_NET_NODES and (looks_like_power or looks_like_ground)` --
name and pad count alone. It is stackup-agnostic on purpose, so it cannot know
whether any layer pours what it just excluded. It excluded **13** nets. The
stackup pours **5**. The other eight got neither a pour nor a route:

| rail | pads | feeds |
|---|---:|---|
| `VDD_1V2_DDR` | 57 | DDR4 core supply |
| `VDD_5V0_ADC` | 40 | ADC analogue supply |
| `VDD_3V3_CLK` | 27 | clock tree |
| `VDD_5V0` | 22 | |
| `VDD_N3V3_EXP` | 20 | expansion |
| `VDD_1V0_PHY` | 19 | Ethernet PHY core |
| `VDD_2V5_ADC` | 16 | ADC |
| `VDD_3V3_DAC` | 15 | DAC |

**216 pads.** The DDR4 had no core supply and the Ethernet PHY had no core
supply, on every board this project has produced.

### Why nothing caught it

Each of three metrics was individually correct and none could see it:

* `RouteResult.completion` **excludes plane nets deliberately** -- "a plane net
  is not a routable net". So the number everyone watches is structurally blind
  to this class of failure.
* KiCad's `unconnected_items` **saturates at 499**. It read 499 on the routed
  board, 499 on the five-signal-layer board, and 499 on a board with **zero
  copper**. Established by running DRC on the placement-only board.
* Nothing compared "skipped as poured" with "actually poured".

### What was tried

**1. Route them.** `route.unpoured_plane_nets(ctx, stack)` finds them and
`route()` now routes what nothing pours. It placed **2 of 8**; `VDD_1V2_DDR`
still had nothing. A 57-pad supply built as a spanning tree and attempted last
at `power` criticality is not something this router finishes, and it was never
the right shape -- a rail wants copper area, not a tree.

**2. Pour them onto the existing power layers.** Six added to `L7_PWR2`'s
three, two to `L4_PWR1`'s one:

| | shipped | 8 poured on L4/L7 |
|---|---:|---:|
| orphan rails | 8 | **0** |
| routed | 58.90% | **59.94%** |
| nets with no copper | 152 | **145** |
| `isolated_copper` | 20 | **55** |

Correct on every count except the last, and the last is disqualifying. The new
fragments are not the only casualties: `VDD_1V8` went to 14 fragments and
`VDD_2V5` to 13, both already on that layer. `island_removal_mode` is already
0, so fragments holding no pad or via are deleted -- the 55 reported are
fragments that *do* hold a pad and are still cut off from the rest of their
net. **Nine splits on one layer is not nine power planes.** A rail in fifteen
fragments is fifteen nodes with the regulator feeding one, which is worse than
having no plane.

**3. Give them a layer.** Measured separately; `L6_GND3` is the candidate --
the board has four GND planes (L2, L5, L6, L9), L5 and L6 are adjacent, and L6
is declared an analogue ground island that is a plain fourth GND plane in
practice because the capture has a single `GND` net.

### Decision

`route.unpoured_plane_nets` and the new rule **`power.rail_copper_path`** stay
regardless of which pour arrangement wins: the rule compares what the context
excludes against what the stackup pours and fires at design-check time, before
any board is emitted, so this cannot recur silently.

The pour arrangement is an electrical decision -- split planes change return
paths, and L6 is claimed by both this and the five-signal-layer experiment
(D-050). It cannot be both. That belongs to whoever owns the analogue
performance, and the measurements above are what they should decide on.

### The shape worth keeping

Any stage that removes work from a queue because something else will handle it
must **check that the something else exists**. And a metric that does not move
when the thing it measures moves is an instrument fault, not a result: 499 was
identical across four boards and an empty one.

## D-053 -- The point-of-use LDO was 72 mm from its point of use, and a load-count cutoff put it there

**Status:** accepted
**Date:** 2026-09-05

### Context

The board carries **20 supply rails at 12 distinct voltage levels**, and the
question that started this was whether some should be merged behind local
filtering to stop 13 rails competing for 6 plane layers (D-052).

They should not. Six of them come from **LT3045** ultralow-noise, ultrahigh-PSRR
LDOs, on exactly the ADC, DAC, clock-generator and reference supplies. Merging
`VDD_5V0_ADC` into `VDD_5V0` behind a ferrite trades roughly 70 dB of PSRR at
1 MHz for a ferrite's few dB, on the supply feeding a 15-bit acquisition chain.

But the instinct behind the question -- *local* -- was right, and measuring
each rail's spatial extent showed five of the six already are:
`VDD_2V5_REF` 1.0% of the board, `VDD_3V3_DAC` 2.1%, `VDD_1V0_PHY` 5.1%,
`VDD_3V3_CLK` 6.2%, `VDD_2V5_ADC` 7.9%. Those need no plane at all.

The sixth was not: **`VDD_5V0_ADC` spanned 54.1% of the board**, with its
LT3045 sitting 72.6 mm from its loads (max 87.2). A plane problem wearing a
placement problem's clothes.

### Why it was there

Two causes, and the second is the general one:

1. **`AUTO_LOAD_MAX_ACTIVE = 4`.** `constraints.auto_load_proximity` skipped
   any rail with more than four loads, on the grounds that "a proximity bound
   would pull one regulator toward contradictory positions".
   `.claude/skills/placement-practice/SKILL.md` stated the consequence
   explicitly -- `VDD_5V0_ADC` "feeds ten parts and is correctly left alone".
   It was not correct. **The objection is about emitting a bound to *every*
   load, which is what the few-load path does; one bound to one anchor cannot
   contradict itself.**
2. **U26 inherited its input stage's position.** It is fed from `VDD_6V0`
   (U31), which is correctly declared within 15 mm of J1 the power inlet. So
   the whole 12V -> 6V -> 5V_ADC chain finished at the entry and the *cleaned*
   rail then travelled 72 mm. An anchor placed on one part has consequences
   along the chain.

### Fix and measurement

`constraints._cohesive_anchor` gives a many-load rail **one** bound, to the
largest load by pin count, guarded by how many functional blocks the loads span
(`MAX_ANCHOR_BLOCKS`, 4) rather than by how many loads there are. Requiring
*one* block was tried first and rejected exactly the case it exists for:
`VDD_5V0_ADC`'s ten loads sit in `adc_ch0` (4), `adc_ch1` (4) and `reference`
(2), which together are the analogue front end.

Controlled A/B, `MAX_ANCHOR_BLOCKS` 0 against 4, seed 0, `spread0 = 0.08`:

| rail | anchor off | anchor on |
|---|---:|---:|
| `VDD_5V0_ADC` | 72.6 mm, 54.1% of board | **18.0 mm, 13.4%** |
| `VDD_2V5_ADC` | 17.5 mm, 7.9% | **7.9 mm, 2.8%** |
| `VDD_3V3_DAC` | 11.6 mm, 2.1% | **9.5 mm, 1.4%** |
| `VDD_3V3_CLK` | 11.4 mm, 6.2% | 11.3 mm, 6.1% |
| routing completion | 59.45% | 57.53% |

One anchor improved three rails: moving U26 out of the `power` block freed room
for the other analogue LDOs. The cost is 1.92 points of completion, and it is
the right trade -- board area spent where the noise argument requires it.

### A defect found on the way

**Six rails declare `kind="dcdc"` while sourced by an ADP7118, which is an
LDO**: `VDD_3V3`, `VDD_3V3_EXP`, `VDD_5V0`, `VDD_5V0_EXP`, `VDD_6V0`,
`VDD_N3V3_EXP`. Mislabelling a linear part as a converter switches off two
other checks -- `power.rail_tree` applies its dropout test only to
`ldo`/`linear`, and `auto_load_proximity` derives bounds only for those -- so
nobody is asked whether a 12 V -> 5 V linear drop is acceptable.
`power.rail_kind_matches_source` reports all six. `VDD_N3V3_EXP` is also why
U24 got no anchor despite sitting 70.8 mm from its loads.

### The measurement mistake, recorded because it nearly shipped

The first A/B filtered `cons.proximity` to remove the constraint from the
control arm. `pipeline.run` calls `constraints.auto_load_proximity(design)`
itself and never reads the constraints object for those, so the filter was a
no-op and **both arms had the anchor**. They agreed to the digit -- 18.0 mm,
36.9 max, 13.4% in both -- which on a deterministic pipeline is what a no-op
patch looks like, not what "no effect" looks like. The working control sets
`MAX_ANCHOR_BLOCKS = 0`, the constant the anchor itself reads.

## D-054 -- The orphan supply rails are poured; L6 stops being a fourth ground plane

**Status:** accepted
**Date:** 2026-09-05

### What changed

D-052 found eight supply rails, 216 pads, that `BoardContext` excluded from
routing as plane nets and that no layer poured -- including `VDD_1V2_DDR`, the
DDR4 core supply at 57 pads. It measured two ways of fixing it and **landed
neither**: both were variant stackups inside test scripts, and the shipped
`alpha15_stackup.py` was never touched. The rails were reported as fixed on a
configuration that only ever existed in a script. This is that change made real.

    L4_PWR1   VDD_1V05 + VDD_1V2_DDR + VDD_1V0_PHY     the low-voltage cores
    L6_PWR3   VDD_5V0, VDD_5V0_ADC, VDD_3V3_CLK,       was L6_GND3
              VDD_3V3_DAC, VDD_2V5_ADC, VDD_N3V3_EXP
    L7_PWR2   unchanged

`L6_GND3` was declared "analog ground island under the converters" and was
never that: the capture has one `GND` net with 621 connections, so it poured as
a plain fourth ground plane, adjacent to L5. Two adjacent solid grounds buy
nothing an impedance reference does not already have from one.

### Measured, on the shipped stackup

| | before | after |
|---|---:|---:|
| orphan supply rails | 9 | **1** |
| nets with 2+ pads and no copper | 177 | **172** |
| `track_dangling` | 3 | **0** |
| `hole_to_hole` | 10 | 8 |
| zones / filled polygons | 304 / 506 | 754 / 1557 |
| `isolated_copper` | 35 | **57** |
| routed | 54.31% (208/383) | 54.67% (205/375) |

The one remaining orphan is `VIN_12V`: the 12 V input, 21 pads, which `route`
carries as an ordinary net. That is correct for an input rail and it keeps
`unpoured_plane_nets` exercised on a real case rather than asserting an empty
set.

### The prediction did not hold, and why

D-052 measured L6-as-power-plane at `isolated_copper` **28**. This is **57**.
Not a contradiction, and worth writing down because the mistake was in the
comparison rather than in either number:

* `VDD_2V5` 21 + `VDD_1V8` 15 = 36 are the **L7 rails, unchanged** (35 before).
  Pouring L6 did not damage L7.
* `VDD_N3V3_EXP` 10 + `VDD_3V3_CLK` 6 + `VDD_2V5_ADC` 3 = 19 are **entirely the
  newly poured rails** -- the cost of giving copper to nets that had none.

D-052's "55 -> 28" compared **two ways of pouring** on the 436-part design. The
"35" here was **not pouring at all**, on the 458-part design. Different pairs
and a different design; the 28 was never a prediction of this.

**A positive result is scoped to its configuration exactly as a negative one
is** (D-049 recorded the negative case). Quoting a measured improvement as an
expected outcome across a changed design is the same error with the sign
flipped.

### Decision

Keep it. A fragmented plane is a pour-quality problem -- more plane vias, or
fewer splits per layer -- and no copper is a hard defect. The DDR4 core supply
having none outranks nineteen isolated fragments.

L6 is now claimed by this and by D-050's fifth *signal* layer (+4.2 points of
completion), and it cannot be both. Power distribution wins on 216 pads against
4.2 points. The day an `AGND` net exists in the capture, the layer is spoken for
again by the analogue ground island it was named after.

## D-055 -- Sourcing capacitor working voltages from the chips' datasheets, and the three defects that fell out of it

**Status:** accepted
**Date:** 2026-09-06

### Context

`bom.orderable` held 236 of 452 placements at `underspecified`, dominated by a
single 178-placement 100 nF line. A BOM line takes its worst member, so 60
capacitors sitting on signal nets -- where `builder._working_voltage` correctly
returns `None` rather than guess -- poisoned lines many times their size.

The framework was right and was nearly "fixed" the wrong way. Its own docstring
says it: *"a voltage rating chosen from a guess is the failure this whole
module exists to avoid."* The gap was that the design had **no way to state** a
voltage the rail table cannot derive. `b.capacitor(..., working_v=)` and
`(..., footprint=)` now exist for exactly that.

The instruction that shaped the work: *these capacitors support the key
functional chips, so corroborate with the datasheet.* Every value below is a
quoted line, not a judgement.

### What was sourced

| chip | caps | basis |
|---|---:|---|
| LMK04906 | 10 | `VCC -0.3 to 3.6 V`, footnoted "Never to exceed 3.6 V"; `VIN -0.3 to (VCC + 0.3)` |
| LTC2387-18 | 8 | REFBUF "nominally 4.096V"; REFIN abs max 2.8 V; VCM "nominally 2.048V" |
| LT3045 x6 | 6 | the SET resistor is sized `V x 10k` = V/100 uA and the part servos OUT to SET, so V(SET) = V(OUT). Taken from `d.rails[rail].voltage`, not written as a literal |
| RF attenuator | 6 | the design's own range taps: S1 +-1 V, S2 +-4 V |
| OPA188 | 4 | signal pins bounded `(V-) - 0.5` to `(V+) + 0.5`; U34 is single-supply from VDD_5V0_ADC |
| SGMII coupling | 4 | "VOD SGMII ... 300 800 mV Peak Differential"; VDDA1P8 rated -0.3 to 2.1 V |
| the new switchers | 8 | "BST Pin Above SW Pin ... 4V"; "FB, TR/SS, RT, INTVCC ... 4V"; TPS2595 "dVdt pin capacitor voltage rating ... 4 V" |
| AD9747 | 1 | REFIO abs max "AVSS -0.3 V to AVDD33 + 0.3 V" |
| ADR4540, DDR_VREF, PMIC, FT230X, USB, reset | 9 | each cited at its call site |

Underspecified capacitors **60 -> 1**; BOM placements at `underspecified`
**236 -> 12**, `sourcing` **34 -> 258**. The one remaining is C13, the
soft-start on U24 -- the ADP7118 that is itself wrong (D-053), so it resolves
when that part is replaced.

Two are marked in the code as weaker evidence rather than presented as equal:
the SGMII figure is a *supply-domain* bound, because the DP83867's absolute
maximum table lists MDI, the MAC interface, JTAG and XI and **does not list the
SGMII pins**; and `USB_1V2` rests on the pin name plus the design's wiring,
because ST's datasheet is not in `references/`.

### The three defects

Found while reading the datasheets for voltage ratings. **No rule was looking
for any of them**, and none would have been found by looking for them.

1. **The ADC reference bypass was in the wrong package.** LTC2387-18:
   *"bypassed to REFGND with a 10uF (X7R, **0805 size**) ceramic capacitor."*
   The design's comment cited that sentence and dropped the case size, so
   `capacitor()`'s value-to-package table chose **0603**, on both ADCs. MLCC
   capacitance falls with DC bias and falls further in a smaller case, and this
   part supplies the per-conversion charge to an 18-bit 15 Msps reference.

2. **A capacitor on the Ethernet PHY's XO pin.** DP83867IS pin 14: *"CRYSTAL
   OUTPUT: Second terminal for 25MHz crystal. **Must be left floating if a
   clock oscillator is used.**"* Y2 is a 4-pin SMD oscillator driving XI from
   its OUT pin. Removed -- and removing the capacitor was only half the fix:
   the pin was still wired to a one-pin net, which KiCad reported as
   `isolated_pin_label`. "Left floating" means absent from the wiring map.

3. **The same on the USB PHY's XO**, Y4 being an oscillator too. Removed on the
   same grounds, marked as resting on topology and the DP83867's wording rather
   than on ST's datasheet.

### Decision

Keep `working_v` and `footprint` as design-stated overrides, with the citation
at each call site rather than in a table somewhere else. The comment beside the
value is what makes it auditable.

### The shape worth keeping

**Read the datasheet for one reason and it will tell you about another.** All
three defects are the same failure -- a fact present in the source document and
lost when the design was captured, which `RETROSPECTIVE.md` already names and
the project has now hit at least four times. None was reachable from the
netlist, the rules or the board; each needed somebody to open the PDF for an
unrelated question.

---

## D-056 -- Every placed footprint was written 25 mm off its own board

### What was wrong

`agent.export` built its placement dict itself:

```python
placement = {ref: (p.x, p.y, p.rotation)
             for ref, p in session.layout.placements.items()}
```

The placer works **board-relative** (origin at the outline's top-left) and the
emitter writes **page** coordinates. `pipeline.to_placement` exists solely to
convert between them by adding `kicad_pcb.BOARD_ORIGIN_MM`, and its own
docstring records the last time this was missed. The dict comprehension above
skipped it.

Measured on the emitted board file:

| artefact | bounding box |
|---|---|
| Edge.Cuts | x 25.0..127.0, y 25.0..124.0 |
| tracks | x 27.9..124.8, y 27.1..121.0 (inside) |
| footprints | **x 1.4..98.5, y 2.7..96.6 (off-board)** |

All 456 footprints at offset (0, 0); all 1799 tracks at +25. The outline, the
copper, the pours and even the *staged* unplaced parts carried the origin --
only the placed footprints did not.

### Why nothing caught it

Each artefact was individually correct. The router's paths were legal on its
own grid: an audit of 35 653 sample points across 1800 emitted segments found
**zero** crossings of another net's pad envelope. KiCad's DRC was correct about
the file it was handed. The error existed only in the *relationship* between
two artefacts, which no single-artefact check can see.

What it looked like instead was a router bug -- 199 `shorting_items` (at
KiCad's report cap) and 313 `clearance` violations -- and it was chased as one.
Four hypotheses were raised and each disproved by measurement before the frame
was checked: pad rotation mismatch (0 of 2150 pads disagreed), mis-stamped net
ids (0 uncontested), unmodelled pads (2735 both sides), and off-grid emission
(the router's own coordinates were all on-lattice; the *file's* were not,
because they carried an origin the footprints lacked).

### Effect of the fix

Same placement, same router, same copper:

| | DRC errors | shorting_items | clearance |
|---|---:|---:|---:|
| before | 981 | 199 (at cap) | 313 |
| after | **18** | **0** | **0** |

All 18 remaining are the declared `copper_edge_clearance` waiver for the six
end-launch SMAs (D-035).

### The guard

`verify.frames()` reads the three bounding boxes back out of the board file and
`verify.frame_failures()` rejects a board whose footprints or copper sit
outside its own outline, before DRC runs -- because a frame error makes every
DRC number downstream meaningless. Tolerance is 2 mm against an error of 25,
so it needs no tuning. Both directions are tested, including that the guard
actually fires: a check that never rejects anything is indistinguishable from
one that works, which is how this survived.

### The shape worth keeping

**A defect can live in the relationship between two correct artefacts.** Every
check in this project judged one thing at a time -- the netlist, the placement,
the route, the board -- and all of them passed. Cross-artefact invariants are a
separate category of check and the project had none.

---

## D-057 -- Routing at the impedance plan's widths, and the lattice it needs

### The ask

Route each net class at the width `impedance_plan()` solved for, instead of
0.10 mm for everything. Emitting wider copper without widening the router's
reservation would create shorts, so the occupancy model had to change too.

`RouteGrid.half_span(w)` returns the cells either side of a centreline a trace
claims: `r = ceil((w/2 + clearance/2)/pitch - 0.5)`. Two traces separated by
`(r1 + r2 + 1)` cells are then always at least `(w1 + w2)/2 + clearance` apart.
`_astar` erodes the free mask by the net's span, `commit` dilates the claim,
and terminals are exempted -- a wide trace necks down into its pad, which is
what a hand layout does for the same reason.

### The lattice was the cost, not the width

The shipped pitch is `trace + clearance` for a 0.10 mm trace = 0.19 mm. On that
lattice **every** impedance width rounds to r = 1, so a 0.1456 mm trace spends
0.57 mm of centre-to-centre spacing to enforce a 0.24 mm rule. Completion fell
53.89% -> 37.53%.

`pitch_for_widths` halves the pitch against the narrowest class,
`(0.1456 + 0.09)/2 = 0.1178 mm`. Swept, impedance widths throughout:

| pitch | completion | impedance-class nets | vias |
|---|---:|---:|---:|
| 0.1900 | 37.53% | 43/129 | 413 |
| 0.2100 | 27.88% | -- | 271 |
| 0.1350 | 46.65% | 51/129 | 535 |
| 0.1270 | 48.26% | 56/129 | 546 |
| **0.1178** | **48.79%** | 55/129 | 567 |
| 0.0950 | 48.26% | -- | 494 |
| 0.2356 | 48.26% | 25/129 | 390 |

The 0.21 dip is not noise about a trend: at this resolution the dominant effect
is whether pads land on cell centres, so a finer pitch can align worse. The
rule and the sweep's argmin agree here; the rule is what is kept.

### Result

Correct widths cost **5.1 points** of completion (53.89% -> 48.79%) and *reduce*
violations. That is the honest price of copper whose impedance matches the
stackup the dielectrics were sized for.

### A shortcut that was only true at one pitch

`half_span` returned 0 for `width <= trace_mm`. That holds exactly while
`pitch == trace + clearance`; once the pitch is overridden it is false, and two
0.10 mm `power` traces in neighbouring 0.1178 mm cells left 0.0178 mm where the
rule asks 0.09. The general formula already yields 0 at the default pitch, so
the shortcut bought nothing and cost correctness everywhere else.

### Still missing

Width alone is not impedance. Per-class **layer** assignment is not
implemented -- a 0.1807 mm trace gives 100 ohm only as an L3 stripline, and the
router will put it wherever it fits. Differential pairs (32 of them) are routed
as independent single-ended nets at the right width and the wrong coupling;
`widths_from_plan` carries the width and drops the gap.

---

## D-058 -- `bdgen verify` judged a board against rules nobody chose

A board with no sibling `.kicad_pro` is checked by KiCad against its **built-in
defaults**, and KiCad says nothing about the substitution. For the ALPHA15 that
swaps 0.09 mm clearance for 0.20, a 0.09 mm minimum track for 0.20 and a
0.42 mm minimum via for 0.50 -- so a correctly routed board reported hundreds
of `track_width`, `via_diameter` and `clearance` violations of rules the
fabricator was never asked to apply. The same board read 1602 errors without
the project file and 887 with it.

`verify_board` now refuses to run rather than return a verdict measured against
unknown rules. A wrong verdict that looks authoritative is worse than none --
this one sent a real investigation chasing 199 phantom violations.

---

## D-059 -- Per-class layer preference: 41% -> 85% impedance compliance, free

### The gap D-057 left

D-057 routed each class at the width `impedance_plan()` solved for. Width alone
is not an impedance: 0.1807 mm is 100 ohm differential **as an L3 stripline**,
and the same copper on L1 over a 0.100 mm prepreg is something else. Measured
on the board D-057 produced, the share of each class's routed length actually
sitting on its own layer:

| class | wants | on it |
|---|---|---:|
| `default / rf_analog / clock` | L1_TOP | 38% |
| `lvds / sgmii / xcvr` | L3_SIG2 | 40% / 33% |
| `ddr4_clk` | L3_SIG2 | 75% |
| `ddr4_addr` | L8_SIG3 | 26% |

So roughly **three fifths of the controlled-impedance copper had the right
width on the wrong dielectric** -- a board that documents an impedance it does
not have, which is worse than one that documents none.

### Preference, not constraint

`layers_from_plan()` maps each class to a signal-layer index and
`RouteCost.off_layer` charges a per-step surcharge for being anywhere else.
Deliberately a cost and not a restriction: the plan puts 84 of the 129
controlled-impedance nets on L3 alone, so a hard rule would fail most of them,
and **a net that does not route has no impedance at all**.

### Sweep

| `off_layer` | completion | impedance nets on correct layer | vias |
|---|---:|---:|---:|
| 0.0 | 47.99% | 41% | 582 |
| 0.3 | 49.60% | 52% | 600 |
| **1.0** | **47.99%** | **85%** | 735 |
| 3.0 | 44.50% | 91% | 519 |

1.0 doubles compliance at **no** completion cost -- the same 179 nets route,
on the right dielectric. Per class at 1.0: `ddr4_addr` 97%, `ddr4_clk` 96%,
`lvds` 84%, `default` 75%, `sgmii` 72%, `ddr4_data` 53%.

It is not free in absolute terms: vias rise 26% (582 -> 735), and each via is a
return-path discontinuity. That trade is the right way round -- a via is a
known, modellable discontinuity; a trace at the wrong impedance for its whole
length is not.

0.3 is the interesting near-miss: **better** completion than 0.0 (49.60%) at
half the compliance. Both 0.0 and 1.0 land on exactly 179 nets, which is
coincidence, not a ceiling -- 0.3 and 3.0 give 185 and 166.

### The shape worth keeping

**A geometry spec has more than one dimension, and honouring one of them can
make the result more wrong, not less.** Routing to the plan's widths while
ignoring its layers produced copper that *looks* impedance-controlled to every
downstream reader -- the net class says 100 ohm, the width matches the plan --
and is not. The check that would have caught it is not a rule but a
measurement: what fraction of each class's length is on the layer its
impedance was solved for.

---

## D-060 -- Plane vias: the pour reached nothing without them

### What was wrong

Thirteen nets are poured onto inner plane layers. Their pads are on the outer
layers. Nothing connected the two, so every plane was a sheet of copper the
board could not touch, and the symptom was read as two separate problems:

* `isolated_copper` **199, at KiCad's report cap** -- fill areas with no pad or
  via of their net. `island_removal_mode` is 0 ("always remove"), so KiCad's
  filler should have deleted them; it could not delete a zone whose *entire*
  fill is unreachable without deleting the plane.
* `unrouted_nets` naming `VDD_3V3` (95 pads), `VDD_1V8` (71), `VDD_2V5` (71),
  `VDD_1V05` (62) as having no copper -- correctly, because that check counts
  segments, vias and arcs and not zones. A pour with no via genuinely is no
  copper as far as the pads are concerned.

### Measurement

Same placement, same widths, same layer preference:

| plane vias | completion | isolated_copper | via_dangling | worst no-copper nets |
|---|---:|---:|---:|---|
| off | 47.99% | 199 (at cap) | 199 (at cap) | VDD_3V3 95 pads, VDD_1V8 71 |
| **after** | **47.99%** | **49** | **7** | PWR_GOOD 14, DEV_RESET_N 9 |
| first | 34.58% | -- | -- | -- |

"After" is free: a pad-to-plane via needs no routing channel, so it takes
whatever space is left and the same 179 nets route. The composition of the
no-copper list is the result worth reading -- not one power rail remains in it.

"First" reserves 1294 via sites before the search and costs **50 nets**. D-051
measured the same trade on a smaller board and found the opposite balance;
this board is dense enough that the reservation dominates.

### The same-net drill rule, which nothing enforced

Turning the stage on took the board from ~500 vias to 1599 and surfaced 14
`hole_to_hole` and one `holes_co_located`, **every one via-to-via on a single
net**. Two separate gaps, both hidden by via counts too low to expose them:

1. `RouteGrid.via_window` excluded other nets' via centres and exempted the
   net's own entirely, so two vias of one net could share a cell. The comment
   above `DEFAULT_HOLE_TO_HOLE_MM` asserted the opposite -- that the grid
   "already honours it for free, because ``viak`` records which net owns a
   keepout cell and a via of that net is allowed inside it". Allowing a net's
   via anywhere inside its own keepout **waives** the rule; it does not
   honour it.
2. Even with that fixed, the grid only learns of a via at `commit()`, which
   runs once the whole spanning tree is built -- so two *branches of one net*
   still placed vias 0.24 mm apart. `_astar` now takes the net's own
   already-placed via sites and dilates them out of the via mask, and
   `route_net` refuses a second drill on a cell that already has one.

| | hole_to_hole | holes_co_located |
|---|---:|---:|
| plane vias on, no same-net rule | 14 | 1 |
| grid enforces same-net pitch | 4 | 1 |
| ...and within one net's own route | **0** | **0** |

### The shape worth keeping

**A rule can be documented as enforced, in a comment, in the module that does
not enforce it.** Both of these had prose describing the correct behaviour
next to code doing something else, and both survived because the board was not
yet dense enough to produce a counterexample. Scaling a stage up by 3x is a
way of testing every invariant it touches.

---

## D-061 -- U24: LT3581 inverting converter replaces the last placeholder

### What was wrong

`VDD_N3V3_EXP` is -3.3 V at 800 mA budgeted (544 mA declared, 500 of it J10's
published expansion limit). It carried an `ldo_adp7118` -- a **positive linear
regulator**, which cannot produce a negative rail at any current, and was
rated 200 mA besides. `power.source_current_rating` reported both symptoms as
ERRORs and they were the design's last two.

### Why not the ADP5074

The previous note named it as the candidate and it fails twice: its datasheet
is not retrievable from any source tried, and its **15 V input maximum** is
thin against a 12 V jack sitting at 13.2 V with a +10% adapter.

### The LT3581

`references/LT3581.pdf`, retrieved from Farnell's mirror (analog.com and
Mouser both time out from here; the `datasheet-source` skill already records
this). Used in the **dual-inductor inverting** topology of the datasheet's own
TA09a typical application, page 32, which is drawn for -5 V and rated:

> 0.9A (VIN = 3.3V), 1.5A (VIN = 12V), 1.6A (VIN = 16V)

This rail is that circuit at roughly half its stated output from the same
12 V, with only R(FB) changed. Every component value is the reference
circuit's.

Input margin: in an inverting topology the part's GND pin **is** the negative
output, so the IC sees VIN + |VOUT| = 15.3 V nominal and 16.5 V at +10%,
inside a 22 V operating range (40 V absolute maximum). That is the margin the
ADP5074 would not have had.

R(FB) is the only change: page 22 gives `R(FB) = |VOUT - VFB| / 83.3 uA` with
VFB = 5 mV typical for inverting topologies, so -3.3 V wants 39.6 kohm. The
nearest E96 values are 39.2k (-3.26 V) and 40.2k (-3.34 V); **40.2k** is
taken, because a slightly more negative rail is headroom for the ADA4817
buffers on it rather than a shortfall.

Package: MSOP-16E. The exposed pad and body were checked against the package
drawing on page 33 -- LTC DWG 05-08-1667 Rev F, EP 1.651 x 2.845 mm, body
3.00 x 4.039 mm, 0.50 mm BSC -- rather than recognised by name, which is the
mistake D-053 recorded when `Package_DFN_QFN:` was written from memory for a
part that lives in `Package_SON:`. The Schottky is the SSB44 the reference
names, and **its** pin numbering was read out of KiCad's own
`Device.kicad_sym` (`D_Schottky`: pin 1 K, pin 2 A) rather than assumed --
`Diode_SMD:D_SMB` has pads "1" and "2" and no opinion about which is the band,
so a reversed diode in a switching loop would have passed every check here.

### Two rules had to learn something

* **`power.ground`** flagged U24 as having no connection to GND. It has none
  on purpose: the GND pin sits at the negative output, and tying it to board
  ground would short the rail. Parts declaring `negative_output` are now
  exempt -- but only when their GND pin actually reaches a rail whose declared
  voltage is negative, so the exemption cannot excuse a part simply left
  unwired.
* **`power.source_current_rating`** read the rating out of the part
  description, and the LT3581's own datasheet titles it a "3.3A
  Boost/Inverting DC/DC Converter". **3.3 A is the combined switch limit** (a
  1.9 A master plus a 1.4 A slave), not what it delivers; the inverting output
  from 12 V is 1.5 A. `rated_ma` now prefers `attributes["iout_max_a"]`.
  Left alone it would have passed a 3 A rail on a 1.5 A part -- a false pass,
  which is the exact failure this rule was written to prevent.

### Result

`KNOWN_DESIGN_ERRORS` is now **empty**: the ported design has no rule errors.
The test that guards it failed on the *stale entry* rather than letting a
fixed defect keep its exemption, which is what that test is for. Its clean
result is backed by a positive control -- the rail's budget is raised in the
test and the rule must speak up again -- because a rule reporting nothing is
otherwise indistinguishable from a rule that has stopped running.

---

## D-062 -- Differential pairs: 25% -> 79% coupled

### What was wrong

The design has **38 complete `_P`/`_N` pairs** (26 `lvds`, 7 `sgmii`, 3
`ddr4_clk`, 2 `default`). D-057 gave each half the plan's width and D-059 put
it on the plan's layer, and both halves were still routed as **independent
single-ended nets**. A differential impedance is a property of the pair, so
two correctly-dimensioned traces that do not run together are not a 100 ohm
pair; they are two 50-ish ohm traces whose net class claims otherwise.

Measured on the emitted board, before any pair handling: **11.8% of the routed
P-half length had its N within the class gap.** Measured on the lattice, with
the tolerance the router itself uses (+/-1 cell), the same board reads
**25%**. Two different definitions of the same defect -- the figures are not
comparable to each other, only each to itself.

### What was added

* `diff_pairs()` -- the inventory, from `_P`/`_N` names, both halves required.
* `_order_nets(pairs=...)` -- the second half is pulled to immediately behind
  the first. Ordered independently they land near each other but with other
  nets in between, and the channel beside the first is taken by the time the
  second is attempted.
* `RouteCost.off_pair` -- a per-step surcharge when the second half is not at
  the pair spacing from the first. `_pair_mask()` builds a one-cell annulus
  around the partner's committed cells by dilating at `n` and subtracting the
  dilation at `n - 1`.
* `pair_coupling()` -- reported next to completion, so the figure cannot be
  omitted by forgetting to ask for it.

The mask is **built from the partner's claimed cells and only after it is
committed**, so it describes copper that exists rather than copper that was
planned.

### Sweep

All arms with impedance widths, layer preference and plane vias on. The
baseline arm has pair ordering *and* the surcharge off, so it is a real
baseline rather than the treatment at zero strength:

| `off_pair` | completion | pair coupling | layer compliance |
|---|---:|---:|---:|
| 0.0 (no ordering, no cost) | 47.51% | 25% | 75% |
| 0.5 | 46.72% | 28% | 78% |
| **1.0** | **45.67%** | **79%** | 80% |
| 2.0 | 45.41% | 83% | 77% |

1.0 triples coupling for **1.84 points** of completion -- seven nets. 0.5 buys
almost nothing (28%): below some threshold the surcharge is cheaper to pay
than the detour, so the router pays it and routes exactly where it would have.

### What is still not a differential pair

* **Length matching is absent.** The two halves are routed independently and
  their lengths are not compared, let alone tuned. Skew is unmeasured.
* **The gap is the lattice's, not the plan's.** A 0.1807 mm `lvds` pair wants
  0.13 mm of gap, so 0.3107 mm centre to centre, which is 2.64 cells at the
  0.1178 mm pitch. Two cells is 0.2356 mm -- a 0.055 mm gap, illegal against
  the 0.09 mm rule -- so `_pair_mask` raises it to three, giving 0.3534 mm and
  a 0.173 mm gap. The differential impedance that produces is **above** the
  100 ohm the plan solved for, and by how much is not yet computed.
* Pairs are coupled to each other but not routed as a unit: a via on one half
  is not mirrored on the other.

### The shape worth keeping

**Each dimension of a geometry spec can be honoured separately, and honouring
some of them makes the artefact more convincing without making it more
correct.** Width (D-057), then layer (D-059), then coupling (D-062) -- after
the first two, every downstream reader saw a net class saying "100 ohm diff"
on copper of the right width on the right layer, and 75% of it was not beside
its partner. The check that finds this is never a rule; it is a measurement
reported beside the headline number.

---

## D-063 -- The fanout stage is right for a different board than this one

The fanout stage exists, is measured, and is **not enabled**. That decision was
re-taken rather than inherited, because the configuration it was measured in no
longer exists.

The recorded A/B (module docstring, five seeds): mean completion 50.6% ->
55.9%, `ddr4_data` 19/90 -> 56/90. That was at 0.10 mm everywhere, no layer
preference, no pair coupling, no plane vias.

Re-measured in the current configuration -- impedance widths, layer preference,
pair coupling, plane vias -- same placement, fanout the only difference:

| | plain | with fanout |
|---|---:|---:|
| completion | 45.67% | **47.24%** |
| `ddr4_data` | 3/18 | **11/18** |
| `sgmii` | 4/18 | **8/18** |
| `ddr4_clk` | **6/6** | **1/6** |
| `ddr4_addr` | **8/27** | 2/27 |
| pair coupling | **79%** | 63% |
| layer compliance | **80%** | 73% |
| vias | 1505 | 1667 |

Six more nets route, and the docstring already explains why the top of
`CRITICALITY` gets worse: the fanout commits its vias and their keepouts
*before* the first search, so the most critical classes no longer route across
an empty board.

**`ddr4_clk` 6/6 -> 1/6 settles it.** A DDR4 interface missing five of its six
clock nets does not work at any data-bus completion; the aggregate figure that
prefers fanout is counting a data net and a clock net as one net each, and
they are not interchangeable. Coupling and layer compliance both fall as well,
so the trade is not even confined to completion.

Left available (`route(fanout=True)`) and off by default.

### The shape worth keeping

**A measured decision expires when the configuration it was measured in
changes.** The +5.3-point result was real and is still in the docstring; four
subsequent changes inverted the part of it that mattered. A recorded A/B is
evidence about a configuration, not a property of the stage.

---

## D-064 -- An `isolated_copper` fix that improved the number and damaged the board

### The finding

41 `isolated_copper` warnings, every one an **island zone of a split power
plane**: `L7_PWR2 VDD_2V5 island`, `L6_PWR3 VDD_5V0 island`, and so on. A split
plane is emitted as a base plane plus one island zone per region of a
nearest-pad partition, and an island with no via of its net fills with copper
connected to nothing.

KiCad's own island removal cannot help here. It deletes disconnected areas
*within* a zone's fill; when the whole zone is the disconnected area there is
nothing for it to keep.

### The fix that looked right

`_unreachable_islands()` -- skip emitting an island zone when no via of its net
lies inside it. The pour is planned before anything is routed, so this has to
happen at emit time, where both are known.

Result: `isolated_copper` **41 -> 7**, `copper_sliver` **7 -> 0**. It also
skipped **602 zones**, which is what prompted checking the copper rather than
the warning count:

| net | filled area before | after |
|---|---:|---:|
| `VDD_3V3_CLK` | 1192 mm2 | 170 mm2 (**-86%**) |
| `VDD_1V0_PHY` | 2213 | 369 (-83%) |
| `VDD_2V5` | 1430 | 298 (-79%) |
| `VDD_1V8` | 1520 | 425 (-72%) |
| `VDD_1V05` | 2305 | 7031 (**+205%**) |
| `VDD_5V0_ADC` | 1405 | 6473 (+361%) |
| total | 51 438 | 53 093 |

Total copper barely moved because deleting an island lets that layer's **base
plane** flood the space. So the change did not remove floating copper; it
transferred plane area from the island rails to whichever net owns the base
plane of each layer, and reported it as a DRC improvement.

### Why the test was wrong

Adjacent islands of one net on one layer **merge into a single fill**. The
partition's cells are ~1 mm, a via pad is 0.42 mm, and a via sitting in the
cell next door serves the merged region perfectly well. Testing each cell
alone asks a question the geometry does not answer.

Corrected to a union-find over islands of the same (layer, net) whose boxes
touch, with one via test per merged component: **1 island skipped**, and the
board is byte-identical to the unpruned one -- `isolated_copper` back to 41,
`copper_sliver` 7, all 751 zones, all the plane area.

### What the 41 actually are

Regions whose component *does* contain a via, but whose filled copper is cut
off from it by antipads and clearance inside the fill. The fix is not pruning
at all: it is **a via per island region**, which means the plane-via stage
needs to see the pour plan's regions rather than only the pads. That stage
places one via per pad; nothing guarantees a region gets one. Open.

### The shape worth keeping

**A fix that improves the metric by deleting the thing being measured is
indistinguishable, from the metric's side, from a fix that works.** The only
reason this one was caught is that the skip count was implausible -- 602 -- and
the next question was "what happened to the copper", not "did the warning go
away". Any change that removes geometry should be followed by measuring the
geometry, not the report.

---

## D-065 -- Three defects the finer lattice created, and one it exposed

D-057 decoupled the routing lattice from the trace width. Three things had
been quietly relying on `pitch == trace + clearance`, and one unrelated defect
only became visible once the others were fixed.

### 1. Every through-hole escape corridor became impassable

A through-hole part's courtyard blocks all layers, and `_fanout_corridors`
re-opens **one cell** from each of its pads to the courtyard edge. That was
right while a cell *was* a trace. At 0.1178 mm even a 0.10 mm trace reserves
three cells, so a one-cell corridor fits nothing, and every through-hole part's
pins became unroutable.

The symptom was all five JTAG nets failing at the same header -- J11 pins
2/4/6/8/10, "no path" -- on pads an empty-grid reachability check called
reachable, **because that check walks single cells and a trace does not**.

Corridors are now carved at the widest class reservation that may use one
(`corridor_half_cells`, from `route()`). Completion **45.67% -> 49.34%**,
174 -> 188 nets, and JTAG failures 5 -> 3.

### 2. A via at one cell covered only its first layer transition

`route_net` kept one `Via` per cell and discarded later transitions there --
introduced to stop `holes_co_located`, and wrong, because emitted vias are
**not** through vias. The board carries F.Cu-In2.Cu, In2.Cu-In7.Cu,
In1.Cu-In8.Cu and more. A via covering L1-L3 does not cover L3-L8, so when two
branches of one net crossed at a cell the second transition vanished and the
segments it joined were left with nothing between them.

Now one drill per cell spanning `min(lo)..max(hi)` of every transition at it --
one hole, every layer it has to reach. `track_dangling` 2 -> 1.

### 3. A pad's bounding box is not its copper

`terminal()` offered every cell in the pad's **box**. Of the 2184 pads the
router sees, **1379 are roundrect, 620 circle, 3 oval** -- 92% -- so a route
could terminate in a corner that carries no copper. Found on
`VDD_N3V3_EXP_MID`, whose second spanning-tree branch was seeded from a cell
0.02 mm inside a 1206 pad's box and outside its rounded corner; the emitted
trace started 0.3 mm off the land and the only symptom was one
`track_dangling` on a net the router reported as routed.

`PadRef` now carries `shape` and `terminal()` tests the real outline --
ellipse for circle/oval, rounded rect at KiCad's default 0.25 ratio, box for
`rect`. The radius is assumed in the safe direction (larger excludes more
corner cells, never fewer), and a pad smaller than a cell keeps the existing
nearest-cell fallback. No pad lost all its terminal cells.

### The shape worth keeping

**A constant that was a coincidence is indistinguishable from a constant that
is a rule, until you change the thing it coincided with.** `pitch == trace +
clearance` made a cell a trace, a corridor a channel and a box a pad. All
three read as deliberate; none survived the pitch becoming an independent
parameter. The tell in each case was a *reachability* claim that disagreed with
a *routing* result -- the pads were reachable and the nets did not route.

---

## D-066 -- A propagating delete cannot run on a test that disagrees with KiCad

`via_dangling` was 11, every one a power net: a plane via drilled to a plane
that carries no copper of its net at that point. The plane-via stage places one
via per pad and has no view of the pour's regions, and the geometry only exists
after the fill -- so the repair belongs at emit time, next to
`_drop_floating_fill`.

Removing the vias worked: `via_dangling` **11 -> 0**. It also orphaned the stub
track each via was joined to its pad by: `track_dangling` **1 -> 32**.

### The version that was reverted

Sweeping every track with a free end and iterating until stable:

| | ship6 (vias only) | ship7 (global sweep) |
|---|---:|---:|
| `via_dangling` | 0 | 0 |
| `isolated_copper` | 12 | 2 |
| `track_dangling` | 32 | **18** |
| segments | 1935 | **1633** |
| nets with no copper | 195 | **221** |

It removed **302 segments** and left **27 nets with no copper at all** --
whole two-pin nets, `REF_2V5_FB` 9 segments to zero, `TCXO_VC` 6 to zero,
`VDD_6V0_RT` 4 to zero -- peeled end to end. And KiCad still reported 18
dangling ends afterwards.

That last number is the one that settles it: **the test disagrees with KiCad's
in both directions.** It deletes copper KiCad considers connected and keeps
copper KiCad does not. Given a propagating delete, a single false positive
unravels an entire net, which is exactly what the 27 are.

### What ships

One pass, no propagation: vias whose own geometry reaches same-net copper on
fewer than two layers, plus only the segments that end on one of those vias
and whose other end reaches nothing else. Whatever `track_dangling` survives
stays in the report.

### The shape worth keeping

**Match the aggressiveness of a repair to the confidence of its test.** The
same bounding-box-ish connectivity test was safe for *grouping* fills, because
over-merging keeps copper, and unsafe for *deleting* tracks, because it
propagates. It is the same code either way; what changed is which direction an
error runs in.

---

## D-067 -- Differential pairs are coupled but not length matched

D-062 took intra-pair coupling from 25% to 79%. Coupling and skew are
independent, and the skew was never measured. Measured now, on the 14 pairs
with both halves routed:

| | mm |
|---|---:|
| median skew | **3.53** |
| mean | 3.91 |
| worst (`EXP_IOA4`) | 9.07 |
| pairs within 0.5 mm | **1 of 14** |
| pairs within 2 mm | 2 of 14 |

At roughly 6.7 ps/mm in FR-4 the median is about **24 ps**. An LVDS intra-pair
budget is nearer 5 ps (0.75 mm); DDR4's is tighter still. `DDR_CK` is 4.83 mm
apart and `DDR_DQS0` 3.42 mm.

And **7 of the 14 pairs have different via counts between halves** -- 3 vs 6 on
`EXP_IOB3`, 7 vs 8 on `EXP_IOA4`. A via is both extra delay and a return-path
discontinuity, so a via-count mismatch is a skew source that length tuning
alone cannot remove.

Nothing here matches lengths. Serpentine tuning in a grid router means routing
the shorter half, measuring, and inserting detours until the lengths agree,
which is a routing feature and not a cost tweak. What exists instead is the
number, reported beside completion and coupling on every run:

    intra-pair skew over 14 routed pairs: median 3.53 mm, worst 9.07 mm,
    1 within 0.5 mm -- NOT length matched

The board is therefore **not** usable for DDR4 or gigabit LVDS as routed, and
says so.

---

## D-068 -- The rail the whole supply arrives on was routed at 0.10 mm

### What was wrong

The router had **no term for current**. Every net got its class's impedance
width, or the grid's 0.10 mm if its class had none -- and `power` has none.

IPC-2221 for 1 oz copper on an external layer at a 20 C rise:

| rail | budget | needs | got |
|---|---:|---:|---:|
| **VIN_12V** | **3000 mA** | **0.90 mm** | 0.10 mm |
| VDD_5V0_EXP | 1300 mA | 0.28 mm | 0.10 mm |
| VDD_6V0 | 1000 mA | 0.20 mm | 0.10 mm |
| VDD_3V3_EXP | 1000 mA | 0.20 mm | 0.10 mm |

A 0.10 mm trace in 1 oz copper carries **0.61 A**. VIN_12V is the 12 V input
that feeds every regulator on the board, 25 pads, and it was on a conductor
rated for a fifth of its load. No rule looked for this and no DRC can see it:
0.10 mm is a legal width, and current is not in the board file.

### Why it was invisible even after per-net widths existed

`widths_for_rails()` computes the IPC width per rail and `route()` now takes
`net_widths`. It still emitted 0.10 mm, because the width tables are built
over `ctx.routable_nets` -- which **excludes plane nets by definition** -- and
VIN_12V is a *declared* plane net that no layer poured, picked up separately as
an "unpoured extra". The one net the width logic could not see was the one that
mattered. Fixed by giving the unpoured extras their own entries.

### Widening it did not work, and that is the answer

At 0.90 mm on the 0.1178 mm lattice VIN_12V reserves 9 cells, and it then
**failed to route entirely** -- along with the other three widened rails.

That is the correct outcome, twice over. A rail that does not route is a
visible gap in the unconnected count; a rail routed at a fifth of its required
width is an invisible thermal failure. And "carry 3 A on a trace across a
49%-congested board" is a question whose right answer is *don't*.

### What ships

`L6_PWR3` now pours VIN_12V, alongside the 2.5-5 V rails it feeds -- so the
island lands where the current was already going. Result: **954 mm2 of plane
and 21 through vias**, against the 90 mm2 a 0.90 mm trace would have given per
100 mm of run. `unpoured_plane_nets` is now empty for this design, and its
test keeps a positive control so an empty result cannot be confused with a
detector that has stopped running.

### The shape worth keeping

**A quantity absent from the artefact is absent from every check on it.**
Trace width is in the board file, so DRC checks it; current is not, so nothing
did. The defect was not that a rule was wrong -- it was that the rule could not
exist. Getting current into the router as a *width* is what made it checkable,
and the check immediately said the trace was the wrong answer.

### A side effect worth noting

Corridor width is `max` over every class and net width, so VIN_12V's 9-cell
reservation widened every through-hole escape corridor to 9 cells -- and the
last three JTAG nets, still failing at J11 after D-065, routed. The binding
constraint on through-hole parts is corridor width, and it was being set by the
narrowest trace on the board.

---

## D-069 -- The router is not the reason the board is 49% routed

193 nets fail, every one of them with "no path after 2 window(s)". Before
tuning anything, two measurements to find out what that sentence means.

### Are the pads enclosed?

Walking free cells outward from each failed net's pads on the **final** grid:

| | nets |
|---|---:|
| open at both ends (>= 300 reachable cells) | **153** |
| small pocket (< 300) | 29 |
| walled in (< 20) | 11 |

So four fifths of the failures are not trapped pads. Both ends sit in open
copper-free space and the search still could not join them.

Failures concentrate on the parts the module docstring already named: `U7`
(DDR4 FBGA-96) 34, `U4` (AD9747 LFCSP-72) 31, `U15` (uTFBGA-36 PHY) 11,
`U3`/`U2` (LTC2387) 15 between them.

### Did the searches give up?

Every failed net re-attempted **on the final grid** -- the most congested state
the board ever reaches -- with **16x the expansion budget** (4 000 000) and a
**3x window** (40 mm then 120 mm):

    would now route : 9 of 193
    still no path   : 184

Nine. And those nine were routed one at a time into space the others were not
using, so even nine overstates it.

### What that rules out

`max_expansions`, `window_mm`, `window_scale` and the A* weight are **not** the
constraint. 95% of the failures are a genuine absence of a path through the
copper that is already there -- congestion, not search budget. Any further
tuning of the search is measurably worth at most 9 nets out of 193, and this
should be re-measured rather than re-argued if it comes up again.

### What it leaves

Only things that change how much copper is in the way:

* the **placement** -- congestion is a property of where the parts are;
* the **escape plan** -- `fanout` decides whether a BGA's neighbourhood is
  spent on its own balls or on nets crossing it;
* the **layer count** -- four signal layers for 380 nets, which is a stackup
  decision, not a router one.

### The shape worth keeping

**"No path" is three different failures wearing one message.** A trapped pad, a
congested board and a search that quit all print the same sentence, and they
have nothing in common as problems. Two cheap measurements -- can the ends see
open space, and does a bigger budget find the path -- separate them, and
neither needs a change to the code being diagnosed.

---

## D-070 -- The placement seed is worth 6.3 points, and fanout still is not

D-069 established that completion is congestion-bound, not router-bound. That
leaves the placement, so it was swept. Four seeds, everything else identical,
plus fanout on the two best:

| arm | completion | `ddr4_clk` | `ddr4_data` | `ddr4_addr` | `sgmii` | impedance nets |
|---|---:|---:|---:|---:|---:|---:|
| seed 0 | 49.21% (187) | 6/6 | 3/18 | 8/27 | 8/18 | 63/129 |
| seed 1 | 52.11% (198) | 6/6 | 2/18 | 8/27 | 9/18 | 60/129 |
| seed 2 | 51.58% (196) | 6/6 | 3/18 | 5/27 | 9/18 | 63/129 |
| **seed 3** | **55.53% (211)** | **6/6** | 5/18 | **11/27** | 10/18 | **71/129** |
| seed 0 + fanout | 49.47% (188) | **1/6** | 11/18 | 2/27 | 11/18 | 61/129 |
| seed 1 + fanout | 53.68% (204) | **1/6** | 11/18 | 9/27 | 13/18 | 71/129 |

**Seed 3, no fanout.** It is 6.3 points above seed 0, at least as good on every
class, and beats the best fanout arm outright while keeping all six DDR4 clock
nets. `examples/alpha15/alpha15_layout.PLACEMENT_SEED` records it.

D-063 rejected fanout on one seed and one configuration. It has now been
measured on two seeds with the corridor, via-span, pad-shape and per-net-width
fixes in place, and the shape is unchanged: it trades the DDR4 clock for the
DDR4 data bus (`ddr4_data` 3/18 -> 11/18, `ddr4_clk` 6/6 -> 1/6). A data bus
without its clock is not a working interface at any completion, so the trade
is still refused -- but it is refused on evidence from the current
configuration rather than on the old measurement.

### What a seed is

A lottery ticket. Seed 3 is the winning one for *this* netlist and *this*
outline; either changing means re-sweeping. What the spread says about the
placer is more interesting than which ticket won: **6.3 points of completion
sit inside the placer's own run-to-run variation**, which is larger than every
router improvement made this session put together. The placement objective
does not model routability, so it cannot prefer the seed that routes -- it can
only be sampled.

---

## D-071 -- Copper slivers are the partition's staircase, closed one cell at a time

`copper_sliver` sat at 8-10, every one on `L4_PWR1`, `L6_PWR3` or `L7_PWR2` --
the three split power planes, and nowhere else on the board.

A split plane is a raster: the nearest-pad partition assigns 1 mm cells, so an
island's boundary is a staircase and the base plane pokes into it one cell at a
time. KiCad clips the base back `split_gap` from every island, and a one-cell
tongue clipped from both sides is exactly what the sliver check reports.

`_island_cells` now closes those notches: a base cell surrounded by one island
on three sides, or pinched between it on two opposite sides, is given to the
island. Base copper one cell wide at this pitch conducts nothing, so there is
nothing to lose. Two passes, 9 cells closed on this board (L4 1, L6 2, L7 6) --
the same order as the sliver count, which is the point.

**Cells the base-pad setback removed are never taken back.** That setback is
what keeps the base plane's own pads reachable; undoing it here would trade a
cosmetic warning for 40-odd unreachable pads, which is D-064 in another
costume. The exclusion is explicit in the loop rather than implied.

---

## D-072 -- A thermal relief is a conductor, and nobody had sized it

Pouring `VIN_12V` (D-068) produced one `starved_thermal` **error**: J1 pad 1 --
the 12 V barrel jack -- reached its island through a single spoke where KiCad
asks for two.

`solid_connect_pads` already existed and already forced 13 pads solid, on a
purely geometric criterion: a neighbouring through-hole pad closer than
`pad radius + thermal gap + clearance + half a spoke` erases the ring a spoke
needs to bridge to. That criterion cannot see this one. Nothing is beside
J1.1; the island is simply thin there.

The missing criterion is current. A relief's spokes are the *only* copper
between the pad and the plane, and IPC-2221 on an **internal** layer gives a
0.35 mm spoke **0.76 A** -- so KiCad's two-spoke minimum carries about 1.5 A.
`VIN_12V` budgets 3000 mA. The whole supply was arriving through two 0.35 mm
necks, and would have arrived through one.

A pad whose rail budget exceeds `min_spokes x spoke current` is now connected
solid, before the geometric test runs. Two pads qualify and both are right:

    J1.1   VIN_12V budgets 3000 mA and 2 spoke(s) of 0.35 mm carry about 1.5 A
    J11.20 VDD_3V3 budgets 5000 mA and 2 spoke(s) of 0.35 mm carry about 1.5 A

The internal constant matters: the external one would claim 1.5 A per spoke
and let both through. A spoke on a plane layer is buried.

### The shape worth keeping

**The same blind spot as D-068, one layer down.** Current is not in the board
file, so the relief was sized by geometry -- gap, spoke width, spoke count --
every one of which is a *length*, and none of which is the quantity that
decides whether the connection works. Two defects, same cause: a physical
quantity with no representation in the artefact is invisible to every check on
it, and both times the fix was to compute it from the design and hand it to the
stage that needed it.

---

## D-073 -- Even density is what a good board looks like, not what makes it route

Prompted by Koheron's own ALPHA15 assembly drawing, where parts cover
essentially the whole board with no bare regions, against ours which has
visible gaps. The inference offered was that our congestion comes from uneven
density. It is a reasonable inference and it is wrong on this board.

### First, a measurement I got wrong

The initial density map read **CV 1.21, 11 of 64 bins bare, densest 2.89** --
and was computed with `stop_after="seed"`, so it measured the *seed* placement,
before global placement and legalisation. The real placement is **CV 0.52, 4
bare bins, densest 1.00**. The failure-vs-density correlation quoted alongside
it was against the same wrong map and is void.

Uneven, but not the picture the first numbers painted.

### The test

`Schedule.spread0` multiplies the spreading pressure and `pipeline.run`
already exposes it. It was tuned to minimise legalised HPWL, and the comment
beside it says in as many words that nothing had measured what it does to
routing. So:

| `spread0` | completion | density CV | bare bins | impedance nets |
|---|---:|---:|---:|---:|
| **0.0005** (default) | **55.53%** | 0.52 | 4 | **71/129** |
| 0.005 | 51.05% | 0.53 | 4 | 61/129 |
| 0.02 | 51.32% | 0.55 | 6 | 59/129 |
| 0.08 | 49.74% | 0.49 | 2 | 58/129 |
| 0.30 | 47.89% | 0.48 | 2 | 60/129 |

Spreading works -- CV falls, bare bins halve -- and **completion falls
monotonically with it, 7.6 points**. Impedance-class nets fall further, 71 to
58.

`spread0` multiplies `Weights.overlap` as well as `Weights.density`, so this
is "more spreading pressure", not the density term alone. D-047 isolated that
one: 160x on `Weights.density` left the distribution unchanged. Two different
handles, same conclusion.

### Why the inference fails

Spreading buys even density by making nets longer. A longer net crosses more
territory, contends for more channels and occupies more of them when it wins.
Routing demand rises faster than the extra room supplies it.

Koheron's even density is an *outcome*, not a cause: a hand-placed board where
each part sits beside the one it serves, and the whole netlist is grouped into
functional blocks that each happen to fill their patch. Even coverage is what
that looks like from above. Copying the appearance without the grouping copies
the wrong half.

### What this does not excuse

Completion is 55.53%. The placement objective still contains no term for
**routability** -- not density, which is measured and weak, but congestion:
how much routing demand crosses each region against how much channel it has.
That is the term a modern placer has and this one does not, and the 6.3-point
spread across four seeds (D-070) is what its absence looks like -- the placer
cannot prefer the placement that routes, so it can only be sampled.

### The shape worth keeping

**A visible property of a good artefact is not necessarily a cause of its
goodness.** The observation was accurate, the metric agreed the gap was real,
and optimising the metric made the outcome worse. What made it answerable in
under an hour was that the handle already existed and the objection was
phrased as something measurable.

---

## D-074 -- Fanout's benefit and its cost were separable by *when* it runs

D-063 rejected the fanout stage and D-070 re-rejected it on a second seed, both
times because it commits escape vias and their keepouts to the grid **before
the first search**, so the classes at the top of `CRITICALITY` lose the empty
board they would otherwise route across and `ddr4_clk` goes 6/6 to 1/6. Both
times the benefit was equally clear, because 91 of 193 failures name five
fine-pitch packages (`U7` the DDR4 FBGA-96, `U4` the LFCSP-72 DAC, `U15` the
uTFBGA-36 PHY, `U2`/`U3` the ADCs) and escape is what those need.

Rejecting it twice was accepting a false choice. The benefit and the cost fall
on *different nets*, so they separate in time: run the stage **between** them.
`route(fanout_after=...)` names the last class attempted on a clean grid.

### The stage had to learn about copper it never expected

The first staged run gained completion and produced **6 `shorting_items`, 2
`clearance` and 1 `hole_clearance`** -- the first unwaived errors on this board
in the whole session.

`fanout.plan` checks a dogbone against `obs`, an obstacle set built from the
*design's* geometry. It contains pads and what the stage has placed itself. It
does not contain the router's traces, because when the stage ran first there
were none. `_mark_trace` then *skipped* cells it could not have and drew the
trace anyway. `_trace_clear` now tests the same envelope before committing.

### And one over-correction, measured and removed

`grid.via_legal` was added alongside it, on the reasoning that the router's own
via test also carries the hole-to-hole and same-net drill rules this module
never had. That is the wrong test here: it requires a via pad to clear every
other net's pad envelope, and **an escape via sits inside the ball it escapes**,
surrounded by other nets' balls at 0.8 mm. Applying it rejected nearly every
escape and took `ddr4_data` to 1/18 -- the stage doing nothing, expensively.
Via-in-pad is what this stage is *for*, and what D-024 declares the board
plated for.

### The sweep, with the dogbone check in and the via check out

Seed 3, everything else identical:

| when fanout runs | completion | `ddr4_clk` | `ddr4_data` | `ddr4_addr` | `lvds` | impedance |
|---|---:|---:|---:|---:|---:|---:|
| never | 55.53% (211) | 6/6 | 5/18 | 11/27 | 39/60 | 71/129 |
| upfront | 55.53% (211) | **1/6** | 9/18 | 5/27 | 41/60 | 66/129 |
| after `ddr4_clk` | 55.00% (209) | 6/6 | 4/18 | 5/27 | 42/60 | 65/129 |
| after `sgmii` | 56.84% (216) | 6/6 | 5/18 | 11/27 | 39/60 | 71/129 |
| **after `ddr4_addr`** | **57.63% (219)** | **6/6** | 5/18 | **11/27** | 39/60 | **71/129** |

After every impedance class has routed on a clean grid. Best completion, best
impedance-class count, and no class worse than the no-fanout arm.

Note `after ddr4_clk` is worse than both extremes: protecting only the clock
and then fanning out costs `lvds` and `ddr4_addr`. Every class at the top of
`CRITICALITY` wants the clean grid, not just the first one.

### And the verdict: staged, legal, and on

57.63% was the best completion this board had reached and it was **not design
rule legal**: 4 `shorting_items`, 3 `hole_clearance`, 1 `clearance`, 24
`hole_to_hole`, the last of them under the DDR4 BGA at 0.8 mm ball pitch.

The two tests tried first bracket the problem exactly:

| escape via test | completion | unwaived DRC | `ddr4_data` |
|---|---:|---:|---:|
| none (obs only) | 57.63% | **8** (+24 hole_to_hole) | 5/18 |
| `grid.via_legal` | 53.95% | 0 | **1/18** |

The router's full via test forbids a via inside another net's pad envelope --
and an escape via sits inside the ball it escapes, ringed by other nets' balls
at 0.8 mm. So it rejected nearly every escape and turned the stage off from the
inside. But the *other* terms of that test -- another net's via within six
cells, this net's own within four, routed copper under the pad -- are exactly
the rules the stage had been breaking.

`grid.via_legal(..., in_pad=True)` waives the pad-envelope dilation and keeps
everything else. Via-in-pad is what D-024 declares the board plated for, and
at 0.8 mm pitch the pad geometry clears on its own (hole to neighbouring ball
copper 0.50 mm against 0.25). Result:

| | completion | unwaived DRC | fab-blocking warnings |
|---|---:|---:|---:|
| stage off | 55.53% (211) | 0 | 18 |
| **staged after `ddr4_addr`, `in_pad` test** | **56.32% (214)** | **0** | **15** |

Legal, three more nets, fewer warnings. `DEFAULT_FANOUT_AFTER = "ddr4_addr"`.

The stage placed 52 via-in-pad escapes on U1, U15 and U7, and 33 more were
reserved for nets that then failed anyway -- those are trimmed at emit, which
is why `via_dangling` stayed at 2.

### The shape worth keeping

**A stage rejected for its side effects may only need moving.** Two decision
records rejected this one on good evidence, and both framed it as on-or-off
because that is the shape of the parameter. The cost fell on the nets attempted
first and the benefit on the nets attempted later -- a scheduling fact, which no
amount of re-measuring on-versus-off could have found.

And: **a measurement that looks like a win has to be verified on the artefact
before it is believed.** This one read 57.11%, then 53.95%, then 57.63%, across
three passes that changed what "legal" meant each time -- and only DRC on the
emitted board told them apart. The completion figure alone was wrong three
times in a row, in both directions.

## D-075 -- RUDY does not predict routability here, so no congestion term

D-073 closed with the observation that the placement objective has no
routability term -- not density, which is measured and weak, but congestion.
`bdgen/layout/congest.py` implements the standard cheap estimator, RUDY
(Spindler & Johannes, DATE 2007): each net spreads its own wirelength
uniformly over its bounding box, one pass over the netlist, no routing needed.

Validated against the only ground truth available -- four seeds whose
completion has been measured:

| seed | completion | overflow | peak demand/supply |
|---|---:|---:|---:|
| 0 | 49.21% | 0 mm | 0.36 |
| 1 | 52.11% | 0 mm | 0.44 |
| 2 | 51.58% | 0 mm | 0.37 |
| 3 | **55.53%** | 0 mm | 0.40 |

**Overflow is identically zero on all four.** The reported Spearman rho of 0.8
is an artefact of ranking tied values and means nothing. The only
non-saturating metric, `peak`, ranks seed 0 best -- and seed 0 is measurably
the worst.

The supply model is why: it counts a bin's area as channel at
`area / pitch * layers`, ignoring that through-via keepouts alone consume
**20.0% of the grid** on this board, plus pad envelopes and turning. It says
the board has 2.5x the channel it needs while barely half the nets route.

Calibrating it until overflow went positive would be fitting one constant to
one board. So the estimator ships **unused**, with `validate()` beside it and
this record saying what it does not do. A congestion term in the placement
objective would optimise a quantity that has no measured relationship to the
outcome, which is worse than no term at all.

The gap D-073 named is still open, and is now better specified: what is needed
is an estimator whose supply model includes via keepouts, and there is no point
adding the objective term before the estimator predicts something.

### The shape worth keeping

**Validate an estimator against an outcome before optimising it.** This one
took an hour to build and ten minutes to disqualify, and the disqualifying
test -- rank four known placements -- was available the whole time because
D-070 had already routed them. A metric that saturates tells you nothing and
looks like agreement while doing it.

---

## D-076 -- A fifth signal layer does not help, so the board is not channel-limited

Every router-side lever is swept and congestion-bound (D-069 through D-074).
The one *resource* lever untested was the layer count: 380 nets on 4 signal
layers in a 10-layer stack with 6 planes. Two 5-signal variants, same
placement (seed 3), same router configuration, impedance widths unchanged:

| stack | signal layers | completion | impedance nets | `ddr4_data` | vias |
|---|---|---:|---:|---:|---:|
| as designed | L1 L3 L8 L10 | **55.53%** (211) | **71/129** | 5/18 | 829 |
| A: L4 -> signal, its rails to L7 | L1 L3 L4 L8 L10 | 54.74% (208) | 68/129 | 4/18 | 797 |
| B: L7 -> signal, its rails to L4 | L1 L3 L7 L8 L10 | 54.74% (208) | 68/129 | 4/18 | 797 |

**A 25% increase in routing resource moved completion by -0.8 points.** Both
variants land on the identical figure, which says the extra layer was not
used for anything the router was short of.

That is the most informative negative result of the whole investigation. If
the board were channel-limited -- nets failing because the regions between
their pads are full -- a fifth layer would show it immediately. It does not.
Read together with D-069 (153 of 193 failures have both ends in open space;
9 recoverable with 16x search budget) and the failure census (91 of 193 name
five fine-pitch packages, every one "no path *to <pad>*"), the constraint is
**escape**: getting a net off its ball on the top layer through its own
package's ball field. A layer added underneath does not change the top-layer
escape, and every failure is on the top layer's terms.

Which is what the fanout stage is for, and why making its escapes legal is the
remaining work (D-074, D-077).

### The shape worth keeping

**Test the resource before assuming the resource.** "The board is congested"
had been the working conclusion for several decision records and it was half
right: routing was blocked, but not by channel. One experiment that added
channel and changed nothing is worth more than the four that tuned the router
around the wrong bottleneck.

---

## D-077 -- Rip-up is already at its best setting; more of it strands more nets

Rip-up and reroute is the router's one mechanism for resolving a conflict
between nets rather than declaring a loser, and its three knobs had never been
swept: 1 attempt per net, 2 victims per attempt, 150 rip-ups in total. Seed 3,
everything else identical:

| attempts x victims x cap | completion | impedance nets | rip-up events | time |
|---|---:|---:|---:|---:|
| **1 x 2 x 150** (default) | **55.53%** (211) | **71/129** | 77 | 300 s |
| 2 x 3 x 400 | 54.47% (207) | 66/129 | 148 | 475 s |
| 3 x 4 x 1000 | 54.21% (206) | 61/129 | 310 | 647 s |
| 5 x 6 x 3000 | 51.84% (197) | 64/129 | 682 | 1737 s |

Monotonically worse on completion, worse on the impedance classes, and the
last arm takes six times as long to lose nine nets.

The mechanism is not wrong; it is doing what it was built to do, and what it
was built to do is a local trade. A victim goes back in the queue behind the
net that displaced it and finds its next-best path -- which is longer, crosses
more territory, and strands a *third* net that had not yet been attempted.
Each rip-up spends channel to buy one net and the price rises with congestion.
At 55% routed there is no cheap channel left to spend, so every extra rip-up
is a net loss.

This is the last of the router-side knobs. Every one is now measured
(D-069 search budget, D-073 spreading, order and pairs-first, D-074 fanout
staging, D-076 layer count, this record), and none moves completion upward
from the defaults. The defaults are not tuned well by accident; they are where
the sweeps land.

### The shape worth keeping

**"Try harder" has a sign.** Every parameter that makes a router persist longer
-- search budget, rip-up depth, window size -- was assumed to be monotone in
completion, and the sweeps say the opposite past the default. Persistence
spends a shared resource. When the resource is what is short, persistence is
how you run out of it faster.

---

## D-078 -- A 0.8 mm BGA cannot be threaded with through vias under these fab rules, by 4 um

### The observation that would not go away

Every fanout configuration -- upfront, staged after `sgmii`, after `lvds`,
after `ddr4_addr`, with `min_ring` 1, 2 or 3 -- leaves the DDR4 FBGA-96 (`U7`)
failing **27 to 30 nets**, and `ddr4_data` at 5 or 6 of 18. The stage places
between 106 and 136 via-in-pad escapes and reports 65 to 88 of them "reserved
for nets that failed anyway". The ball gets off the top layer and the net
still goes nowhere.

### Why: the hole-to-track rule, not the pad

PCBWay's active rules (`references/PCBWay_ALPHA15.kicad_dru`):

    via hole             >= 0.20 mm
    via hole to track    >= 0.254 mm   (hole edge to track edge)
    trace / clearance    >= 0.09 / 0.09 mm

A trace threading between two adjacent through vias on a 0.80 mm lattice sits
0.400 mm from each via centre. It needs hole radius + hole-to-track + half a
trace = 0.100 + 0.254 + 0.050 = **0.404 mm**. It is 4 um short, and it is short
regardless of via pad diameter -- shrinking the pad from 0.42 to the fab
minimum 0.35 changes nothing, because the *hole* rule binds. A 0.15 mm drill
would clear it by 21 um, and 0.15 is PCBWay's mechanical-hole minimum, not
its via minimum.

The router agrees, quantised: `via_radius` is 3 cells, keepout diameter 7 x
0.1178 = 0.82 mm on a 0.80 mm pitch. Adjacent escape keepouts overlap. Under
U7 after fanout, 21% of cells sit inside some via's keepout; the 79% that do
not are diamonds sealed between four vias.

### What follows

**Every ring of a 0.8 mm BGA that is escaped with through vias seals every
ring inside it, on every inner layer.** The fanout stage's whole purpose --
getting a deep ball onto an inner layer -- is undone by its own output one ring
out. `min_ring` (this record) leaves the outer rings to the top layer and it
measurably helps at the margin (57.37%, impedance 73/129, the best either
figure has reached) but it cannot help ring *n+1* once ring *n* is escaped.

The FPGA is the real instance. `U1` is an FCVG784, 28 x 28 at 0.8 mm, with
**193 signal-connected balls, 131 of them at ring 3 or deeper and the deepest
at ring 11.** Whatever ring is the outermost escaped, everything inside it is
sealed. U7 is the visible symptom; U1 is where most of the 165 remaining
failures are made, and its ring histogram says roughly two thirds of its
signal balls are unreachable by construction with through vias.

### What would change it -- and none of it is a router change

* **Blind vias for the BGA escape** (L1-L2 or L1-L3), so the escape keepout
  exists on two layers and L8/L10 stay open under the BGA. This is what an
  FCVG784 design normally uses, and D-024's ten-layer choice "expecting to
  need via-in-pad" was the right instinct aimed at the wrong via type.
* **A 0.15 mm via drill**, if a fabricator will quote it for vias (PCBWay's
  standard tier will not).
* **Clearance 0.08 with via 0.35** clears the pad rule but not the hole rule,
  so it does not help on its own.

This is the ceiling of the current stackup and process, not of the router,
and it is where the "44% unrouted" actually lives.

### The shape worth keeping

**Read the rule that binds, not the rule that is familiar.** Pad-to-pad
clearance is the rule everyone reasons about; hole-to-track is the one on the
fabricator's sheet that decides this geometry, and it decides it by a margin
no amount of routing effort can see. D-069 through D-077 swept every router
parameter and correctly found none of them mattered. One arithmetic check
against the fab file explains why.

---

## D-079 -- The DDR nets face two walls in series, and only one of them is the router's

### Confirming D-078 the right way

D-069's "open at both ends" and a later which-end test both walked free cells
from a failed net's pads and stopped at a cap of 300-400 cells. Both reported
most DDR failures as open at both ends. Neither could distinguish a sealed
pocket larger than the cap from a connected board; the pocket under one BGA is
11 696 cells. So the question was asked properly: an **uncapped** BFS from the
U1 terminal, over the final grid, asking whether the U7 terminal is ever
reached -- first at span 0 (a 0.10 mm trace, the most generous legal reading),
then at the net's **own** span (0.3347 mm, 40 ohm, five cells).

| net | span 0: cells from U1 | reaches U7 | own span: cells from U1 | reaches U7 |
|---|---:|:-:|---:|:-:|
| DDR_A10 | 1 966 200 | yes | **16** | no |
| DDR_A11 | 1 966 004 | no | **16** | no |
| DDR_A14 | 1 967 010 | yes | 1 649 692 | yes |
| DDR_A16 | 1 966 004 | no | **16** | no |
| DDR_A3 | **37** | no | 3 | no |
| DDR_A4 | **44** | no | 6 | no |
| DDR_A6 | 1 966 004 | no | **12** | no |
| DDR_A8 | 1 966 274 | no | 505 | no |

Three populations, and they are the whole story:

1. **Sealed at the FPGA ball by width** (A10, A11, A16, A6, A8). At span 0 the
   net reaches two thirds of the board; at its own span it reaches its own
   terminal cells and nothing else. U1's balls are 0.40 mm with 0.40 mm
   between them; a 40 ohm trace needs 0.515 mm. **The DDR width cannot leave
   the FPGA at all.** This wall is the router's, in the sense that a neck-down
   removes it.
2. **Sealed at the FPGA ball by the hole rule** (A3, A4). 37 and 44 cells at
   span 0 -- ring-deep balls behind escaped rings. This is D-078, measured
   directly rather than by arithmetic.
3. **Path exists** (A14). One of eight. The residue that search effort could
   recover, consistent with D-069's nine of 193.

### The neck-down, and why it does not help here

`route(neck_in_fields=True)` runs a wide net at the grid's own 0.10 mm inside
any fine-pitch ball field -- reservation shrinks to span 1, `_segments` emits
the necked width there and the net's width outside, `commit` claims only the
neck. Standard DDR practice. With the mask off the router is bit-identical
(57.37% both ways, checked).

| | completion | `ddr4_data` | `ddr4_addr` | `lvds` | U7 failures |
|---|---:|---:|---:|---:|---:|
| neck off | **57.37%** (218) | 6/18 | 12/27 | 39/60 | 27 |
| neck on | 56.84% (216) | 4/18 | 10/27 | 41/60 | **31** |

It does what it should -- 235 segments necked, `lvds` gains two -- and the DDR
classes get *worse*. The nets it frees from wall 1 travel to U7 and meet wall
2: the DDR4 FBGA-96 has 0.52 mm balls with 0.28 mm between them, which not even
the necked width fits on this lattice, so every U7 ball needs its own via, and
ring 3 (22 of U7's 52 signal balls) sits behind ring 2's vias where D-078's
hole rule seals it. The freed nets fail anyway, having spent channel under the
FPGA that other nets needed.

**Two walls in series. Removing the first moves the failure to the second.**
The second is not a router property: it is the via drill, the hole-to-track
rule, and the ball pitch.

### What ships

`neck_in_fields=False`. The capability stays -- it is correct, and a board
whose second wall is not absolute would want it -- and the record says why it
is off.

### The shape worth keeping

**Fix the first wall and measure, before concluding the fix works.** The
geometry said the neck would free the DDR nets from the FPGA, and it did; the
BFS at the neck's span reaches 1.97 million cells. Completion still fell.
Reachability from one end is a necessary condition, not the route.

---

## D-080 -- 791 of the board's 1716 vias were blind or buried, on a through-hole fab tier

### What was wrong

The router's via model is a through-via model: `via_window` requires a via's
cell to be legal on **every** signal layer and `place_via_copper` claims every
layer. What it emitted was the two layers the path happened to change
between -- `Via(..., layer_name[la], layer_name[lb])` -- and KiCad reads
`F.Cu-In2.Cu` as a blind via and `In2.Cu-In7.Cu` as a buried one.

Census of the shipping board:

| span | count | KiCad reads it as |
|---|---:|---|
| F.Cu-B.Cu | 925 | through |
| F.Cu-In2.Cu | 282 | **blind** |
| In1.Cu-In8.Cu (stitch) | 231 | **buried** |
| F.Cu-In7.Cu | 162 | **blind** |
| In2.Cu-B.Cu | 64 | **blind** |
| In2.Cu-In7.Cu | 34 | **buried** |
| In7.Cu-B.Cu | 18 | **blind** |

**791 of 1716.** The fab rule file is PCBWay's standard multilayer tier, which
makes neither. The stackup declares no blind or buried via technology.

### Why nothing caught it

Two reasons, and both are gaps rather than accidents:

* `bdgen` does not emit a `.kicad_dru`. `references/PCBWay_ALPHA15.kicad_dru`
  is a *reference*; DRC on the emitted board reads only the `.kicad_pro`
  design settings `write_project` produces, and those never set KiCad's
  `allow_blind_buried_vias`. KiCad's default is to allow, so 791 vias of a
  type the fabricator cannot drill passed every DRC run in this project.
* The fab file's own author saw it coming and deferred it -- lines 92-96:
  "disallow buried_via is NOT carried over here because the 6/10-layer stacks
  may need buried vias for the plane-sandwiched signal layers -- that decision
  belongs with the routing work." The routing work never took the decision,
  so the board got both answers at once: a through-via grid model and a
  blind/buried file.

### What ships

Every via -- signal and stitch -- is emitted `F.Cu-B.Cu`, which is what the
grid reserved. The plane-via and fanout stages already did this. No routing
changes: same cells, same keepouts, same completion; only the file now says
what the model always said.

### Confirmed on the rebuilt board

1716 of 1716 vias `F.Cu-B.Cu`; `allow_blind_buried_vias: false` and
`allow_microvias: false` in the project; DRC 18 errors, all the declared SMA
waiver; completion 57.37%, fab-blocking warnings 14 -- both identical to the
board before the change, as they must be, because only the file's description
of the vias changed. A regression test now asserts every emitted span is one
the stackup declares.

### What this does *not* settle

Whether this board **should** adopt blind vias. D-078 and D-079 established
that the DDR interface cannot be completed with through vias under this
fabricator's hole-to-track rule -- a blind L1-L3 escape would leave L8 and L10
open under the BGAs, which is exactly the "plane-sandwiched signal layers"
case the fab file anticipated. That is a stackup and fab-tier decision with a
cost, and it is the next one to take (D-081). Until it is taken, the honest
file is a through-via file.

### The shape worth keeping

**A model and its serialisation have to agree, and the check has to be in the
artefact.** The router was right and the emitter was right about what the
router did; the two disagreed on what a via *is*, and the only tool that could
have noticed -- DRC -- was never told what the fabricator allows. The reference
rule file was correct and unread.

---

## D-081 -- Blind vias: the via model goes per-layer, and the gain turns out to be phantom

### The decision that was deferred

`references/PCBWay_ALPHA15.kicad_dru`, lines 92-96, on why `disallow
buried_via` was not carried into the active rules: "the 6/10-layer stacks may
need buried vias for the plane-sandwiched signal layers -- that decision
belongs with the routing work, not with this file." The routing work then ran
for the rest of the project on a through-via model (D-080) and never took it.

D-078 and D-079 made the case unavoidable: a through via's keepout is 0.82 mm
on a 0.80 mm ball pitch, on **every** layer, so each escaped BGA ring seals
every ring inside it, and 131 of the FPGA's 193 signal balls sit inside. A
blind escape via reserves L1-L3 only. L8 and L10 stay open under the BGA.

### The model

`RouteGrid.viak` becomes `(nl, ny, nx)`. Every via carries a `(lo, hi)`
signal-layer span: `place_via_copper` claims cell and keepout on those layers
only; `via_window`/`via_legal` test only those layers; `rip_up` rebuilds
per-layer keepouts from the spans; `_astar` builds one via mask per declared
type and a transition `L -> L2` uses the smallest type that covers it; the
emitter writes the type's real span; the fanout stage places its escape at the
top-anchored blind span when one exists. `Stackup.via_technology` is where a
board declares what its fabricator will drill, and `write_project` sets
`allow_blind_buried_vias` from it so KiCad's DRC enforces exactly those spans.

With nothing declared the only type is through, and the router is
**bit-identical**: 156 tests pass, and the control arm below reproduces 57.37%
to the net.

### The measurement

Seed 3, staged fanout with `min_ring=3`, everything else identical:

| via technology | completion | impedance | `ddr4_addr` | `lvds` | U7 fails | vias used |
|---|---:|---:|---:|---:|---:|---|
| through only | 57.37% (218) | 73/129 | 12/27 | 39/60 | 27 | 882 through |
| blind L1-L3 | 58.95% (224) | 75/129 | 13/27 | 42/60 | 28 | 584 through, 307 blind |
| **blind L1-L3 + L8-L10** | **61.05% (232)** | **76/129** | **14/27** | 40/60 | **24** | 629 / 307 / 87 |

**+3.7 points, +14 nets, no class worse, and U7's failure count moves for the
first time in eleven configurations.** Every router-side sweep in D-069
through D-077 moved completion by at most +2 points and most of them moved it
down; a fifth signal layer moved it -0.8. This is the first change to the
*resource model* and it is worth more than all of them together.

### What it costs, and who decides

A fabricator tier that drills blind vias. PCBWay's standard multilayer tier
does not; its HDI tier does, at a higher price and with its own rule set
(laser drill diameters, aspect ratio, pad sizes) that this board has **not**
been checked against -- the active `.kicad_dru` is still the standard tier's.
Before ordering: get the HDI tier's rule file, put it in `references/`, and
re-verify. `alpha15_stackup` now declares the technology so the file, the
router and DRC agree; whether to pay for it is a decision the numbers above
inform and do not make.

### What it does not fix

61% is not a functional board. U7 still fails 24 nets and U4 23; the QFN
perimeter packages are untouched by any via decision (their escape lane is
one cell wider than a trace, per the parallel QFN investigation). The DDR
interface is not length matched. This record closes the via-type question;
it does not close the board.

### The shape worth keeping

**When every parameter sweep on a model returns the default, the model is the
parameter.** Nine decision records tuned the router inside a through-via
world and correctly found nothing to gain. The tenth changed what a via *is*
and gained more than the nine combined. The signal that it was the model, not
a knob, was in D-069: a search with sixteen times the budget recovered nine
nets of 193. Budget was never what was missing.

---

## D-082 -- The QFN failures are ordering, not geometry: vias take the escape lane first

Delegated as a read-only investigation while the via model was being rebuilt.
Seven 0.5 mm-pitch perimeter packages account for the failures that are not
BGA: `U4` LFCSP-72 (24-30), `U2`/`U3` QFN-32, `U5` QFN-64, `U35` WQFN-24,
`U60`/`U63` UDFN-9. The fanout stage detects round-ball lattices only, so none
of them has any escape planning.

### Geometry -- fits, with one cell to spare

| package | pad | pitch | own-net lane | span-1 needs | slack |
|---|---|---:|---:|---:|---:|
| U4, U2, U3 | 0.25 x 0.875 | 0.50 | 0.47 mm = **4 cells** | 3 cells | **1 cell** |
| U5 | 0.20 x 0.875 | 0.50 | 0.48 mm = 4 cells | 3 | 1 |
| U35 | 0.30 x 0.875 | 0.50 | 0.42 mm = 3-4 cells | 3 | 0-1 |

Measured on the empty grid: every one of the 79 QFN pads of failed nets
reaches ~2.2 million cells at its own span. **Every QFN pad is escapable in
principle.** No side, corner or class pattern in which pins fail. Adjacent pad
envelopes overlap by 0.03 mm and produce contest cells between neighbours,
which is why the lane is exactly the pad's own width and no wider.

### At the moment of failure -- 73 nets touching a QFN

| what walled it | nets |
|---|---:|
| **A** the QFN pad itself (14-645 reachable cells) | **34** |
| **B** the QFN pad open, the *other* end walled -- U1 in 25 of 28 (D-078) | 28 |
| **C** both ends open and connected; A* gave up | 11 |

For the 34 A-nets, what sits in the lane (cells within a span of the sealed
region's edge, the pad's own neighbours excluded):

| ref | foreign cells | of which via keepout | of which traces |
|---|---:|---:|---:|
| U4 | 421 | **335 (80%)** -- 251 earlier nets' vias, **63 stitch vias** | 79 |
| U2 | 148 | 97 | 24 |
| U35 | 128 | 0 | 128 |
| U60 | 112 | 69 | 43 |

A through via's keepout is three cells across on every layer. One foreign via
within 0.35 mm of a four-cell lane removes three of its cells, and the pad is
sealed before its net is ever attempted. Nearly every waller is earlier in the
routing order; the stitch vias are the router's own return-path stitches for
those earlier nets.

### What it is not

Not a geometry problem -- widening traces or narrowing pads is not the fix.
Not a search problem for 34 of the 73 -- the pad is sealed. 28 of the "QFN"
failures are BGA failures wearing a QFN's name, because the failure note names
the net's *target* pad; they belong to D-078/D-079/D-081.

### The fix, and what it can and cannot reach

Reserve each fine-pitch perimeter pad's outward lane against **other nets'
vias** until the pad's own net is committed: `RouteGrid.lane`, consulted by
`via_window` only, built by `reserve_escape_lanes`, released per net at
`commit` and wholesale before the plane-via stage. Traces may still cross a
lane -- a crossing on another layer costs nothing and on the top layer costs a
detour the QFN net can usually make; a via keepout cannot be crossed at all.

Upper bound on what this reaches: the 34 A-nets, about 20% of all failures.
It cannot touch the 28 B-nets (BGA) or the 11 C-nets (search cap). Measured
below.

### The shape worth keeping

**The failure note names the target, not the blockage.** "No path to U4.17"
was read for weeks as a U4 problem; 28 of those were U1 problems, and the 34
that were U4 problems were caused by vias placed for other parts' nets. A
census of *where the sealed end is* had to be built before the count of
*which part is named* meant anything -- and an uncapped BFS at attempt time,
not on the final grid, because later nets fill in behind a failure and make
the final grid over-report walls (44 sealed pads on the final grid, 35 at
attempt time).

### Measured: the first implementation is negative

| | completion | impedance | QFN failures | U7 |
|---|---:|---:|---:|---:|
| lanes off | **61.05%** (232) | **76/129** | 52 | 24 |
| lanes on, first detector | 58.68% (223) | 70/129 | 50 | **31** |

Two QFN nets recovered, nine others lost. The detector ("SMD, eight or more
pads, median neighbour spacing under 0.65 mm") reserved lanes for **334 pads
on some twenty parts** -- `J10`, a card-edge connector, and a dozen regulators
among them -- and a shortcut for rotated parts reserved both orientations of
every lane. That is not the fix the diagnosis asked for; it is a broad via
embargo that starved the BGA nets of via sites. Tightened to elongated pads at
or under 0.55 mm with the cross-axis rotated properly; re-measured below.

### The board, and the one-token bug on the way to it

First blind-via build: **367 DRC errors, 349 unwaived -- 147 `shorting_items`,
100 `hole_clearance`, 42 `clearance`.** The router's model was right; the
file was wrong. KiCad's via type is a bare token after `via` -- `(via blind
...)`, 183 occurrences in KiCad's own demo boards -- and without it a via
whose `layers` read `F.Cu In2.Cu` is still a *through* via to KiCad: the pair
says where it connects, not where the barrel stops. So every blind escape's
barrel ran the full stack and shorted the traces the router had legally put
on L8 and L10 underneath it. One token in `_route_nodes`; then:

    61.05% routed, 232 of 380
    DRC 18 errors, all 18 the declared SMA waiver
    vias: 1422 through, 266 blind F.Cu-In2.Cu, 87 blind In7.Cu-B.Cu
    allow_blind_buried_vias: true

Same shape as D-080, opposite direction: there the file claimed blind vias
the model never had; here the model had them and the file failed to say so.
`test_every_emitted_via_is_a_through_via` now checks the token as well as the
span.

### Measured again, tightened: dead even, and off

Elongated pads only (aspect >= 2), median neighbour spacing <= 0.55 mm, the
cross-axis rotated with the part. 150 pads on five refs -- still `J10` and
`U22`, so the detector is not yet the seven packages the diagnosis named --
7 880 cells:

| | completion | impedance | QFN failures | U7 |
|---|---:|---:|---:|---:|
| lanes off | 61.05% (232) | **76/129** | 52 | **24** |
| lanes on, tightened | 61.05% (232) | 74/129 | 50 | 28 |

Two QFN nets gained, four BGA nets lost, impedance-class count down two. The
vias the diagnosis found in the QFN lanes do not vanish when the lane is
reserved; they land on the next-best site, which is on some other net's path.
A reservation moves a wall.

`reserve_lanes` stays off. The diagnosis in this record is sound and stays;
the remedy has to be one that gives those vias somewhere *better* to go -- a
blind escape (D-081) removes three of every four layers' worth of keepout
from each of them, which is the same 34 nets' best hope and is already on.

### And one more, found by the dangling copper

The legal blind-via board carried 26 `track_dangling` and 14 `via_dangling`,
against 2 and 2 before -- 14 of the tracks on In7.Cu, and the dangling vias
were through vias with copper on one layer and no pad near them. The fanout
stage registers each escaped ball's *handoff* -- the via's cell, offered to
the router as the ball's terminal -- on **every** signal layer, "because the
via physically joins all of them". A blind L1-L3 via does not. The router
landed on L8 at the escape's xy, declared the ball reached, and emitted a
track ending on a via that is not there. Handoff now spans exactly the via's
layers. Third instance in this record of the same shape: a through-via
assumption written as a fact, surviving until the first via that was not.


### Correction: the 61.05% was not real, and blind vias do not ship

The handoff fix above cost **7.9 points**: 61.05% -> **53.16%**, 232 -> 202
nets. That is not a side effect; it is the same ~30 nets. Every one of them
had been declared routed because the search landed on L8 or L10 at a blind
escape's xy and the handoff said that was the ball -- the exact copper the
dangling-track check flagged. Remove the phantom terminal and the phantom
routes go with it.

| via technology, honest handoff | completion | impedance | DRC |
|---|---:|---:|---|
| **through only** | **57.37%** (218) | **73/129** | 18, all waived |
| blind L1-L3 + L8-L10 | 53.16% (202) | -- | 18, all waived |

Blind vias, correctly modelled and correctly emitted, are **4.2 points worse**
on this board -- and would cost an HDI fab tier. The reason is not mysterious
once the phantom is gone: an escaped ball can now only continue on L3 (the one
inner layer its via reaches), so every escaped net crowds L3 until it finds a
site for a second via, where before a through escape could start on any of
four layers. The BGA's inner layers are opened at the price of the escaped
nets' choice of layer, and on this board that trade is a loss.

`alpha15_stackup.via_technology = ()`. The board stays on the standard tier;
`out/SHIP` is the through-via build at 57.37%. The model, the `blind` token,
the per-span handoff and their tests stay -- they are correct, and a board
whose BGA is deeper or whose inner layers are emptier would want them.

### The shape worth keeping, revised

**Completion is a claim about connectivity, and only the artefact can check
it.** The router said 232; the file, read back by DRC, said 26 of those tracks
ended on nothing. Every "win" in this record was measured on the router's own
report first and the board second, and the one time the two disagreed the
board was right. D-069 through D-079 tuned a router that was, on this axis,
telling the truth; D-081's first result came from a model change that made it
lie, and the lie was caught only because the dangling-copper counts were read
rather than waved through as "residue".


## D-083 -- The wall was one cell wide, and it was the fabricator's

**Status:** accepted -- a fabricator profile, three quantisation fixes, supply vias first, one regression caught by DRC
**Date:** 2026-09-13

### Where the 43% lived

D-078 found the ceiling by arithmetic: under PCBWay's 0.254 mm hole-to-track
rule a trace between two through vias 0.8 mm apart is 4 um short, so every
escaped ring of the FCVG784 seals every ring inside it.  D-079 confirmed it
with an uncapped reach test.  D-081 tried blind vias and measured them worse.
A fifth signal layer measured worse (`out/layers_exp.json`, 55.53 -> 54.74).
Every router-side lever had been swept.  Two questions remained, and this
record answers both.

**1. Is the fab rule the fab's, or ours?**  The fabricator's published
capability pages, read on 2026-09-13:

| fabricator, 10 layers | trace/space | via hole | hole edge to copper | room for a trace between 0.8 mm vias |
|---|---|---|---|---|
| PCBWay standard | 0.10/0.10 | 0.20 | **not published**; advanced tier 10L: 0.254 | 0.8 - 0.2 - 0.508 = **0.092** -- none |
| PCBWay advanced, medium difficulty (surcharge) | 0.102/0.102 | 0.20 | 0.203 | 0.194 |
| **JLCPCB multilayer** | **0.09/0.09** | **0.20** | **0.20** (hole edge to track; inner via hole to copper 0.20) | 0.8 - 0.2 - 0.40 = **0.20** -- one 0.10 mm trace, 0.10 mm to spare |
| Eurocircuits 6C/7C | 0.15/0.125 | 0.25 (class C) | 0.20 from *tool* edge (+0.05) | none |
| Würth, Aisler, OSH Park | -- | -- | 0.225 / unpublished / 0.254 | none, or no 10-layer service |

The PCBWay rule file this project has carried since D-027
(`references/PCBWay_ALPHA15.kicad_dru`) says in its own header that it "tops
out at 4 layers" and that the 10-layer capability was never confirmed.  The
board was being routed to a rule set its fabricator does not publish for its
layer count, and the one number in it that decides a 0.8 mm BGA is the number
JLCPCB publishes 54 um looser.  **JLCPCB's multilayer rules fit this board;
PCBWay's standard tier does not.**  That is a fabricator choice, and the
escape plan now makes it (`alpha15_stackup.ESCAPE["fab"]`).

**2. Does the router meet the rule, or over-reserve it?**  Three places where
it charged the same clearance twice, each found by arithmetic against the
rule and confirmed by measurement:

* **Via keepout radius.**  `via_radius` was `ceil(req / pitch)` where a
  dilation by `r` permits distance `r + 1`, so the correct radius is
  `ceil(req / pitch) - 1`.  The old value was 3 -- right for PCBWay only
  because the *hole* rule, which the formula had no term for, asks 0.404 mm
  and rounds to the same three cells.  Under a 0.20 mm hole rule the
  requirement is 0.350 mm and the radius is **2**: keepout diameter 5 cells
  (0.59 mm) on a 0.8 mm (6.79-cell) lattice leaves a free cell between
  adjacent escape vias.  `via_keepout_mm` / `via_radius_cells` now compute it
  from the rule that binds.
* **Erosion against pads and vias.**  `_astar` eroded the free mask by the
  net's `half_span` against *everything*.  Against another trace that is
  right -- each holds its half of the rule.  Against a pad envelope or a via
  keepout, which already contain `clearance + trace/2`, it charged clearance
  and half a trace twice: a 0.10 mm trace kept 0.35 mm from a ball's copper
  where 0.09 is the rule and 0.47 mm from a via centre where 0.35-0.40 is.
  `obs_span = half_span_obstacle(w)` = the width *beyond* the grid's trace
  only; 0 for the 0.10 mm classes, 1 for 0.15-0.33 mm.
* **Not the via window.**  Dilating routed copper by `via_radius - 1` looked
  like the same double count in the other direction and was tried.  359
  `clearance` errors, vias 0.053-0.071 mm from 0.14-0.18 mm traces: those
  widths still have `half_span` 1 but need 0.135 mm, and the reservation's
  rounding *up* is what covers them.  The via needs `pad/2 + clearance/2` =
  0.255 mm beyond the reservation = `ceil(0.255/pitch - 0.5)` = 2 cells =
  `via_radius`.  Reverted; the arithmetic is in the comment.

### Measured, same placement, same order

| | completion | nets | impedance | `ddr4_data` | `lvds` | vias |
|---|---:|---:|---:|---:|---:|---:|
| SHIP (PCBWay rules, D-082) | 57.37% | 218 | 73/129 | 6/18 | 39/60 | 882 |
| + obstacle-aware erosion, PCBWay hole rule | 58.16% | 221 | 75/129 | 6/18 | 39/60 | 871 |
| + JLCPCB hole rule 0.20 (via radius 2) | **61.32%** | 233 | 77/129 | 3/18 | **48/60** | 1012 |
| + neck-down in ball fields (D-079's switch, now positive) | **63.95%** | 243 | **90/129** | **12/18** | 48/60 | 1044 |
| fanout `min_ring` 2 instead of 3 | 61.84% | 235 | 78/129 | 3/18 | 48/60 | -- |
| hole-to-hole 0.20 (JLCPCB's) instead of 0.50 | 60.53% | 230 | 78/129 | 8/18 | 47/60 | -- |
| fifth signal layer (L4), JLCPCB rule | 59.47% | 226 | 72/129 | 3/18 | 48/60 | -- |

The ring histogram of U1 says what changed: under PCBWay's rule rings 9-11
routed 5 of 19 balls; under JLCPCB's, 9 of 19, ring 9 at 7 of 9.  The field
is threadable.  And D-079's neck-down, negative by 0.5 points when the second
wall (the DDR4 FBGA-96 behind the same hole rule) was absolute, is +2.6
points and doubles `ddr4_data` once that wall is a rule the fab does not have.

Hole-to-hole stays at 0.50 mm: JLCPCB allows 0.20, the router then packs
different-net vias 5 cells apart instead of 6, and completion drops 0.8.
A fifth signal layer is negative for the third time (D-047, D-078, here).

### What the DRC caught

The first build under the new keepout emitted **3 `clearance` errors**,
6-12 um short, between escape vias and DDR tracks.  Cause: the fanout stage
placed each via at the ball's *exact* centre and marked its keepout on the
nearest *cell*, up to 59 um away (0.8 mm is 6.79 cells).  PCBWay's radius
had 0.185 mm of slack to hide that in; a radius sized to the rule has 4 um.
Escape vias are now emitted at the cell centre they are held on
(`fanout._try_via` tries the nearest cells and judges each where it will
stand); a dogbone whose exact diagonal is the only legal point keeps it and
takes a one-cell-wider keepout, the plane-via stage's existing rule.  The
same off-lattice offset is why the plane-via stage found "no legal site" for
hundreds of ball pads -- see below.

Every build in this record was checked by KiCad DRC **with the fabricator's
rule file beside the board**.  The shipped board never had been: no
`.kicad_dru` sat in `out/SHIP`, so PCBWay's custom rules (hole-to-hole 0.5,
via-to-track 0.254, pad-to-track 0.20) were honoured by the router's
construction and verified by nothing.  Run with the file present the old
board shows 36 `annular_width` and 17 `drill_out_of_range` on stock
through-hole footprints (waived since D-050) and one `hole_to_hole`.
`agent.export` now copies `ESCAPE["dru"]` beside every project it writes, and
`write_project` takes `min_hole_clearance` from the same dict instead of a
hard-coded 0.25.

### The supply network was never counted, and it was not connected

Plane vias run *after* routing (D-060: "after is free").  Free of what?  Of
completion.  Nothing in the shipped figure counted the pads the stage could
not reach, and on the 63.95% build there were **363 of them** -- 164 FPGA
balls, 32 DDR4 balls, and ~150 SMD supply pads.  A post-mortem that replays
the stage's exact-geometry test at each skipped pad's lattice-snapped in-pad
site (`out/diag_pv.json`) names the blocker:

| skipped pads, first failing check | count | median shortfall |
|---|---:|---:|
| U1 ball: a signal **track** under the ball | 140 | **0.242 mm** |
| SMD pad: a track beside it | 107 | 0.165 mm |
| U7 ball: a track | 29 | 0.124 mm |
| U1 ball: a signal via within the hole rule | 24 | 0.121 mm |
| other | 48 | -- |

Not a margin problem: the router had run 0.33 mm DDR traces straight across
the inner layers under supply balls, because on the grid an inner layer under
a top-side ball is free space.  It is -- until the ball needs its via, and a
supply ball's via has exactly one place to be.

| plane vias | completion | supply pads with no via | DRC errors (fab file present) |
|---|---:|---:|---|
| after routing (D-060 order) | 63.95% | **363** | 71, all waived classes |
| ball fields first, SMD pads after (`plane_vias_first="balls"`) | 59.74% | 150 | 71 |
| **every supply pad first** (`plane_vias_first=True`) | **56.58%** | **27** | **71** |

The 27 are pads no via can reach on an empty board (the 0.5 mm uTFBGA-36's
interior balls among them).  D-051 had measured "first" at -13 points and
called it the losing order; that measurement charged every first-placed via a
7-cell keepout for an off-lattice offset the in-pad candidate no longer has
(`claim_on_grid` charges the extra cell only where the offset is real, and
the in-pad candidate tried first is now the cell centre).  Charged correctly,
"first" costs 7.4 points and connects 336 more supply pads.

**`DEFAULT_PLANE_VIAS_FIRST = True`.**  A supply pad without a via is a part
that is not powered.  The order a designer works in -- power delivery down,
then signals in what is left -- is the order the router now works in, and the
63.95% was a number about a board that could not have run.

### Where the remaining 43% lives, by wall

An uncapped reach classification of the 147 failed nets on the 61.32% grid
(subagent run; `out/wall_classes.json`, `out/wall_report.txt`):

| class | nets | what it is |
|---|---:|---|
| A: a terminal sealed even for a 0.10 mm trace | 68 | 56 by other nets' *traces under the pad* taking every via site (the same mechanism as the supply balls; all 16 U7 balls); 12 by **geometry** -- sealed on an empty board: the STULPI01A's interior balls (uTFBGA-36, 0.5 mm pitch) and two connectors inside through-hole courtyards; 8 by via keepouts |
| B: open at 0.10 mm, sealed at the net's own width | 62 | 49 U1 balls at every ring; all 62 connect at the grid's trace width -- the neck-down's population (D-079) |
| C: a legal path exists at own width | 17 | asked too early in the order; a replay routes 12 within the cap and 5 need up to 6 M expansions |

Class C is what `final_passes=1` is for: one more attempt per failed net on
the finished grid, no rip-up.  Measured +2 nets on one build and +0 on
another; kept because it is cheap.  Class A's geometry sub-population is a
**part-selection finding**: a 0.5 mm-pitch BGA's inner balls cannot be
escaped on a through-via tier, and no router setting changes that.  The
other 56 are the same lesson as the supply balls, for signal balls: the site
a ball will need is taken by whatever routes under it first.  Escape vias for
every connected ball up front (`fanout_after=""`) was re-measured under the
new rules and is still 1.6 points negative (62.37% vs 63.95%); the class
stays open.

### What ships

`out/SHIP`: 56.58% of 380 nets, 1161 supply vias (1120 in pad), 27 supply
pads unreachable, DRC under `references/JLCPCB_ALPHA15.kicad_dru` **71
errors -- 36 `annular_width`, 17 `drill_out_of_range` (stock through-hole
footprints, waived since D-050), 18 `copper_edge_clearance` (waived)** -- and
zero `clearance`, `hole_clearance`, `hole_to_hole` or `shorting_items`.
Warnings: 13 `isolated_copper` pour islands, 9 `copper_sliver`, 1 dangling
track, 1 dangling via.  The rule file sits beside the board; it did not before.

Against the previous SHIP (57.37%, PCBWay rules, no rule file present, supply
pads uncounted): 0.8 points fewer signal nets, every supply pad but 27
connected, and a rule set the fabricator publishes for this layer count.

### The shape worth keeping

**When every parameter sweep returns the default, check the rule the
parameters are measured against -- and check that the router meets it rather
than exceeds it.**  D-069 through D-082 swept fourteen levers against a wall
that was (a) a fabricator's number that fabricator does not publish for this
board, and (b) one cell of quantisation slack the router did not know it was
spending.  Neither is visible from inside the router.  Both are visible from
one line of arithmetic against the fab's sheet and one DRC run with the fab's
file present.

**And count what the best number leaves out.**  The 63.95% was the best
completion this board has measured, and it was a board with 363 unpowered
pads.  The figure that matters is the pair.

## D-084 -- The USB PHY was a package that cannot be routed on this fab tier

**Status:** accepted -- part swap, with the datasheet
**Date:** 2026-09-13

### Why

D-083's wall classification put 12 failed nets in the "sealed on an empty
board" class, and seven of them were U15's: the STULPI01A ULPI PHY in a
uTFBGA-36 at 0.5 mm pitch.  Between 0.25 mm balls 0.25 mm apart no legal
trace fits (0.10 + 2 x 0.09 = 0.28 mm) and no via fits in the 0.354 mm
diagonal, so its interior balls -- rows C-E, columns 2-5 -- can be reached
only by a fabrication tier this board is not ordered on.  The design had also
carried the part on the strength of its KiCad symbol: ST's datasheet was never
in `references/`, which the wiring comments admitted twice.

### What

`usb_phy_usb3320c` -- Microchip USB3320C-EZK, QFN-32 5 x 5 mm, 0.5 mm pitch,
every terminal on the perimeter.  Datasheet DS00001792F in
`references/USB3320C.pdf` (+ `.txt`); pins transcribed from its Table 2-1 into
`vendor/pinouts/usb_phy_usb3320c.csv`; footprint
`Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.3x3.3mm`, chosen against the
drawing's 3.20-3.40 mm exposed pad (EP3.1 is under its minimum, EP3.45 over
its maximum).  The MSS USB controller speaks ULPI, so the replacement had to
be a ULPI PHY.

The wiring is not a rename.  From the datasheet:

| STULPI01A | USB3320C | consequence |
|---|---|---|
| CLK / DIR / NXT / STP / D0-7 | CLKOUT / DIR / NXT / STP / DATA0-7 | direct |
| ~{RESET} | RESETB | direct; no internal pull-down, Link drives it (5.5.2) |
| 3V3V and VBAT (5 V) | VDD33 **and VBAT tied to 3.3 V** | Figure 5-7; feeding VBAT 5 V makes VDD33 an LDO output that cannot also be VDD_3V3 |
| 1V2V (own 1.2 V regulator) | -- | no counterpart; core is external 1.8 V on **two VDD18 pins**; `USB_1V2` and its capacitor removed |
| VDVIO | VDDIO | 1.8 V; VDD18 before VDDIO unless tied (5.5.3) -- tied |
| XI (+ XO floating) | REFCLK (+ XO floating) | 24 MHz is REFSEL[2:0] = 111 (Table 5-10); three REFSEL pins to VDDIO; REFCLK VIH to VDD33 allowed (Table 4-4) |
| RREF 8.06 k | RBIAS 8.06 k 1% | same value, new net name |
| VBUS direct | VBUS through **RVBUS 10 k** (Table 5-7, host) | new net `USB_VBUS_SENSE` |
| ~{CS}/PWRDN + 10 k | -- | no power-down pin; removed |
| VB_REF_FAULT (VBUS divider) | -- | no fault input; divider removed |
| ~{PSW} (active-low P-FET gate) | **CPEN, active-high** (5.6.2) | the DMG2301L P-FET cannot be driven by it; U16 is now a TPS259531 eFuse (active-high enable, 5.7 V clamp, ~0.62 A limit via 3.32 k RILM) -- a current limit a user-accessible port should have had anyway |
| ID 100 k pull-up | ID to GND | a dedicated Type-A host port is the A-device |
| load 60 mA on 3.3 V | 12 mA on 3.3 V, 36 mA on 1.8 V | Table 4-1, Hi-Speed |

SPK_L / SPK_R are left unconnected per 5.6.3; NC is open.  Decoupling: 2.2 uF
+ 0.1 uF on VDD33 (Table 4-9), 0.1 uF at each VDD18 pin and at VDDIO.

### Not verified, and said so

REFCLK driven at 3.3 V swing into a part whose VDDIO is 1.8 V rests on Table
4-4's REFCLK-specific VIH (to VDD33) over Table 3-1's generic VDDIO + 0.7 V;
running Y4 from VDD_1V8 is the conservative alternative.  Table 5-7's host
row conditions RVBUS = 10 k on `UseExternalVbusIndicator = 1`; the MSS USB
driver's setting of that bit was not traced.

### The shape worth keeping

**A part that cannot be fabricated is a part-selection error, and the router
is where it surfaces.**  Seven nets failed for months as "congestion" that
were never routable; the reach test that separates "sealed on an empty
board" from "sealed by other nets" is what named the part.  Package pitch
against the fabrication tier is now a part-intake question (the skill says
so), asked before the pins are transcribed.

## D-085 -- A check whose failure deletes copper, and a 14 um circle

**Status:** accepted -- one emitter fix, two positive-control tests, one open defect named
**Date:** 2026-09-13

### The symptom

The board rebuilt after D-084 reported **10 `track_dangling`** against one on
the board before it.  Each flagged track ran from a via and stopped in open
copper, 2 to 12 mm short of the pad it was meant to reach -- `ETH_LED1`,
`TCXO_100M`, `CLKO_EXT_N`, `EXP_IOA0_P`, `FPGA_CLK_OUT_RET`, both SGMII AC
pairs.  The router called every one of them routed.

### Where it came from -- not the router

Emitting the same routing twice, once with the zone fill and its repair
passes and once without (`fill=False`), isolates it exactly:

| | segments | vias |
|---|---:|---:|
| the router's output, unfilled | 2908 | 2048 |
| after the fill-time repairs | 2898 | **1993** |

Sixteen nets lost copper, eleven of them nets the router had connected.
`_trim_dangling_copper` (D-066) removes a via that reaches same-net copper on
fewer than two layers, plus the stub it orphans.  Its test for "does this via
reach the pad on this layer" was::

    hypot(via - pad_centre) <= max(pad_w, pad_h) / 2 + 0.01

which is neither the via's copper nor the pad's shape.  `ETH_LED1`'s via sat
**0.344 mm** from an 0402 pad's centre against a **0.330 mm** radius: 14 um
short.  So the via "reached nothing" on F.Cu, and the trim deleted it *and the
track feeding it* -- opening a net the router had legitimately routed.

A via-in-pad is off-centre **by construction**, and D-083 made it more so: an
in-pad via is now placed at the lattice cell centre, up to 59 um from the pad
centre.  The same arithmetic is wrong in the other direction for an elongated
pad, where `max(w, h)/2` describes a circle far wider than the land.

The fix tests copper against copper on the pad's real rectangle, at its own
rotation inside the footprint plus the footprint's::

    rect_dist(via, pad) <= via_pad / 2 + 0.01

and the stub test in pass 2 likewise asks whether the track's own copper, not
its centreline, reaches the land.

| nets losing copper at fill time | before | after |
|---|---:|---:|
| total | 16 | **10** |
| of them, nets the router had routed | 11 | **5** |
| vias removed | 55 | **48** |
| segments removed | 10 | **4** |

### The rule

**A check whose failure deletes copper must err towards keeping it.**  A via
wrongly kept is one `via_dangling` warning, which `bdgen verify` reports and a
human reads.  A via wrongly removed is a net that does not connect on a board
that says it does -- and it is reported, if at all, as a *different* net's
`track_dangling` somewhere else.  The trim's own docstring already said this
about propagation ("one false positive unravels an entire net") and the
geometry test underneath it did not honour it.

Two tests now hold both directions on one fixture: the real `ETH_LED1` via and
pad must survive, and a via with copper on a single layer and nothing else
must still be removed with its stub.  The first fails against the old
predicate by exactly the 14 um above, so it is a regression guard rather than
a restatement.

### What this did not fix, and is now named

Of the 48 vias still removed, **43 are plane vias on five supply rails**
(`VDD_2V5` 17, `VDD_1V2_DDR` 12, `VDD_1V8` 11, `VDD_1V0_PHY` 2, `VDD_3V3_DAC`
1).  Their far side is not a pad but a pour, and they are removed because the
pour has no copper at that point -- the region they aimed at was dropped as
floating fill (D-064) in the same pass, moments earlier.  **Those supply pads
are not connected to their rail**, and deleting the via is the honest
reporting of that, not the cause.  It is a pour-partitioning defect, it is the
same five rails KiCad reports `isolated_copper` islands on, and it is open.

Two signal nets (`RF_ADC0_DA_N`, `RF_ADC1_ATTEN_1X`) still lose a via and a
segment.  Their vias have copper on one layer only in the router's *own*
output, so the router emitted a layer change whose far side never got a run --
a router-side defect, smaller than the one fixed here and not the same one.
Both are counted in the shipped board's figures rather than waived.

### And one more, found by the same DRC run

Fixing the trim left a single `clearance` error: a 0.3347 mm `ddr4_addr`
trace 0.0474 mm from a GND plane via against a 0.09 mm rule.  The neck-down
(D-079, on since D-083) runs a wide net at 0.10 mm inside a ball field, and
`_segments` split the run at the field's boundary -- putting the boundary
cell in *both* pieces.  The router had cleared that cell under the neck's
rule, which spends one cell less against a via; the emitter then covered it
with full-width copper.  The boundary cell now belongs to the narrow piece,
and the narrow piece starts at the wide piece's last cell so the two still
share a point and the trace stays continuous.

**A width the emitter chooses must be the width the router cleared for.**
Both read the same mask and still disagreed, because a rule about *cells* was
implemented as a rule about *runs of cells* and the two differ at exactly one
cell -- which is the whole margin.

### What ships

`out/SHIP`, rebuilt: **55.26%** of 380 nets, 1168 supply vias (1128 in pad),
26 supply pads with no legal site, and under
`references/JLCPCB_ALPHA15.kicad_dru`:

| DRC, all severities | count |
|---|---:|
| errors | **71** -- `annular_width` 36 and `drill_out_of_range` 17 on stock through-hole footprints (waived since D-050), `copper_edge_clearance` 18 (waived) |
| `clearance`, `hole_clearance`, `hole_to_hole`, `shorting_items` | **0** |
| `track_dangling` / `via_dangling` | 2 / 1 -- the two nets named above |
| `isolated_copper` / `copper_sliver` | 16 / 5 |
| `silk_edge_clearance` | 10 -- reference text clipped by the outline, cosmetic, new with this placement |

Completion is 1.3 points below the board D-083 promoted, and the two are not
the same board: this one has the QFN USB PHY (D-084) and an eFuse where a
P-FET was, so the netlist differs.  The board it replaces was emitted by the
trim described above, which is reason enough on its own.

## D-086 -- Out of via sites, not out of channel; and a neck-down that never fired

**Status:** accepted -- one dead branch revived, one search budget spent where it pays, two resource hypotheses killed
**Date:** 2026-09-13

### The question

`out/SHIP` routed 55.26% of 380 nets with the power network connected.  That
is not a working board, and every previous record had attacked it by tuning
the router.  This one asks what resource it is short of, measures it, and then
spends the answer.

### Measured: the board has channel and has no via sites

An uncapped reach classification of all 170 failed nets over the final grid,
with the free mask matching `_astar` term for term:

| layer | routed copper | via keepout | pads | free |
|---|---:|---:|---:|---:|
| L1_TOP | 7.7% | 2.2% | 25.7% | **58.5%** |
| L3_SIG2 | 9.7% | 6.8% | 2.0% | **75.1%** |
| L8_SIG3 | 5.9% | 7.0% | 2.0% | **78.8%** |
| L10_BOTTOM | 3.7% | 7.1% | 3.4% | **79.4%** |

The tightest 5 mm cut across the board still has 183 free cells.  **Channel is
not the constraint.**  Legal sites for one more via are:

| region | cells where a via may stand |
|---|---:|
| board-wide | 30.8% |
| within 5 mm of U1 | **6.4%** |
| the U1-U7 band | **0.44%** |
| U1-U8 band | 8.6% |

and **160 of the 164 sealed pockets hold no legal via site at all and never
leave L1_TOP.**  Attribution inside U1+5 mm: pads alone leave 28.6%, the 2058
vias take it to 19.2%, routed copper to 6.4%.

### So two resource hypotheses die, with numbers

**A 14-layer stackup makes it worse.**  Six signal layers, five ground, three
power, every signal layer referenced, impedance re-solved for the new
dielectrics (which also narrows `ddr4_data` from 0.3347 to 0.2155 mm):

| stack | plane vias first | completion |
|---|---|---:|
| 10-layer, 4 signal | yes (ships) | **55.26%** |
| 14-layer, 6 signal | yes | **40.79%** |
| 10-layer, 4 signal | no | 63.95% |
| 14-layer, 6 signal | no | 61.05% |
| 14-layer, 4x search budget | yes | 43.68% |

Layers add channel where 58-79% is already free, and they add **no via sites**
-- a through via is a column through the whole board, and on 14 layers it must
clear six signal layers instead of four to be placed at all.  That is why the
loss is worst with the supply vias pre-placed: 1161 through vias cost half as
much again.  The third measured negative for a fifth signal layer (D-047,
D-050, here), and the first with a reason rather than a number.

**Blind vias are still negative, re-measured on the corrected model.**  D-081
rejected them under PCBWay's 0.254 mm hole rule, with a via keepout one cell
too large and the erosion double-charged -- all three since corrected, so the
premise was gone and the answer was re-taken rather than inherited: **51.84%
against 55.26%**.  The conclusion survives its own premises changing, which is
worth more than the original measurement.

### Where the failures actually are

| class | nets | what stops them |
|---|---:|---|
| A | 79 | a terminal sealed even for a 0.10 mm trace; **68 of 83 sealed terminals unseal when other nets' committed copper is removed** -- ordering, not geometry. 9 are via keepouts, 6 are geometry (a micro-USB and an RJ45 inside through-hole courtyards, a QFN) |
| B | 76 | open at 0.10 mm, sealed at the net's own width |
| C | 15 | a legal path exists; **none routes within 250k expansions and all 15 route at 1.5M** |

### The neck-down had never run

`_astar` necked a net inside a ball field only when `neck_span < span`.  At
this pitch `half_span` is 1 for 0.10, 0.1456 and 0.1807 mm alike, so for
`default`, `lvds` and `sgmii` -- most of the board -- the test was false and
**the branch was dead**.  D-079 measured the neck as slightly negative and
D-083 as +2.6 points; both were measuring only the two DDR classes, the only
ones wide enough to trip the gate.

What those nets actually pay is `obs_span`: one extra cell from every pad
envelope and via keepout (D-083).  Inside a ball field they should not, since
there they run at the grid's width.  The gate is now
`neck_span < span or obs_span > 0`.

**Except a differential pair, which does not neck.**  Necking buys a pair's
two halves room to separate, and the coupling mask is built at the pair's own
spacing, so a necked half no longer fits it.  With pairs necking, coupling
fell to 43% of routed pair length; excluding them it is 57%, and *coupled
length rose* (19 432 to 20 685 cells) -- the percentage moved because more
pair length is routed, not because existing pairs got worse.

### A big search budget is worth it in exactly one place

Raising `max_expansions` for the whole route is a measured non-event: D-069
found it, and 1M re-measured here is **+1 net**.  Every net simply buys a more
expensive path and the board fills the same.  On the *finished* grid the
question is different -- these nets have a legal path or they do not -- and
that is where the 15 class-C nets live.  `final_expansions` defaults to 1.5M
and applies only to the final pass.

### Measured together, on the shipped configuration

| | completion | nets | impedance nets | coupling |
|---|---:|---:|---:|---:|
| before | 55.26% | 210 | 77/129 | 66% |
| neck gate alone (250k final cap) | 53.95% | 205 | 77/129 | -- |
| final budget alone (neck off) | 55.26% | 210 | 65/129 | -- |
| both, pairs necking too | 56.58% | 215 | 80/129 | 43% |
| **both, pairs excluded** | **59.21%** | **225** | 79/129 | 57% |

Neither fix pays on its own; the neck alone is *negative*, in the D-079 shape
-- it frees nets from the first wall and they spend channel others needed.
Together they are +15 nets.

### What is left, and it is not a router parameter

**68 of 83 class-A terminals are sealed by copper other nets committed
earlier**, on pads that have no via site and never leave the top layer.  That
is the ordering problem, and it is the same mechanism as the 363 unconnected
supply pads D-083 fixed by reserving supply vias before the search: a pad's
escape site is taken by whatever routes over it first.  The fix that worked
for supply pads -- reserve first, route second -- has been tried for ball
fields (`fanout_upfront_refs`, negative) and for perimeter lanes (D-082,
negative).  It has not been tried as *one escape via reserved per routable
pad of every fine-pitch package*, which is what the measurement now points at.

### What ships

`out/SHIP`, rebuilt: **59.21%** of 380 nets, 1168 supply vias, 26 supply pads
with no legal site, DRC under the fabricator's own rule file **71 errors, all
long-waived** (`annular_width` 36 and `drill_out_of_range` 17 on stock
through-hole footprints, `copper_edge_clearance` 18) and **zero** `clearance`,
`hole_clearance`, `hole_to_hole` or `shorting_items`.

One cost to state: `isolated_copper` rises from 16 to 44.  More routed copper
cuts the supply pours into more islands, and an island with no via in it is a
piece of plane that carries nothing.  It is a warning, not an error, and it is
the same pour-partitioning defect D-085 left open -- now larger, because the
board routes more.  It is the next thing to fix after the escape ordering.

## D-087 -- The escape stage only knew about ball grids

**Status:** accepted -- measured, on by default
**Date:** 2026-09-14

### What D-086 pointed at

68 of 83 sealed terminals unsealed when other nets' committed copper was
removed: a pad's escape site is taken by whatever routes over it first.  That
is the mechanism D-083 fixed for supply pads by reserving their vias before
the search, and the fanout stage is the same idea for signal pads -- except
`detect_ball_fields` only recognises a *lattice*.  The sealed pads are on
`U15`, `U2`, `U3`, `U4`, `U8` -- QFN, LFCSP and WQFN at 0.5 mm pitch, every
terminal on the hull.  Nothing had ever reserved them anything.

### The stage

`detect_perimeter_packages` finds an SMD part with at least 8 pads whose
median nearest-neighbour spacing is at or under 0.65 mm, whose pads sit on the
bounding box's hull, and which the lattice detector has not already claimed.
29 parts on this board, 206 escapes placed.

Two details that decide whether it finds anything:

* **The exposed pad is excluded, by area against the median.**  Every QFN and
  LFCSP here has a thermal pad in the middle, and leaving it in makes the hull
  test reject the whole part -- the first version found `U8` and `U15` and
  missed `U4` and `U35` for exactly that reason.
* **Outward is the pad's own long axis, not the vector to the package
  centre.**  A perimeter pad is a rectangle pointing out of the package; using
  the radial direction sends a corner pad diagonally into its neighbour.

Each pad gets one via stepping outward from its outer edge, starting at
`via_pad/2 + clearance` and stepping by the lattice pitch to 1.6 mm, dogboned
from the pad, judged by the same exact-geometry `_try_via` the ball stage uses.

### Measured

| | completion | nets | impedance nets | `ddr4_clk` | coupling |
|---|---:|---:|---:|---:|---:|
| before (D-086) | 59.21% | 225 | 79/129 | 6/6 | 57% |
| **perimeter, staged after `lvds`** | **61.32%** | **233** | 79/129 | **6/6** | 56% |
| perimeter, whole stage upfront | 61.84% | 235 | 81/129 | **4/6** | 51% |

The upfront variant routes two more nets and loses two of six DDR4 clocks.
That is D-074's finding again -- the critical classes want a clean grid -- and
a clock is the reference every data bit is measured against, so the staged
variant ships.  `DEFAULT_FANOUT_PERIMETER = True`.

### What ships

`out/SHIP`: **61.32%** of 380 nets, 1168 supply vias, 26 supply pads with no
legal site, DRC under the fabricator's own rules **71 errors, all long-waived**
and **zero** `clearance`, `hole_clearance`, `hole_to_hole` or `shorting_items`.
`isolated_copper` 45, and that is the open defect: more routed copper cuts the
supply pours into more islands, and an island with no via carries nothing.

**It is still not a working board.** 147 nets have no copper.

## D-088 -- The board has two sides, and the FPGA's decoupling belongs on the other one

**Status:** accepted -- measured, emitter extended, two tests
**Date:** 2026-09-14

### The directive, and the measurement behind it

"Route the lines between the main functional chips; the auxiliary components
can be shifted around."  The measurement agrees with the premise: inside U1's
halo (its body plus 5 mm), the region with **5.3% legal via sites** and the
scarcest on the board, pads occupy 67.8% of the cells --

| occupant | share of the halo |
|---|---:|
| U1's own balls | 49.3% |
| support components (C/R/L/D/TP/Y) | **17.3%** |
| other functional parts | 1.2% |
| free | 32.2% |

Clearing the support components raises free area there by half.  They cannot
be deleted; they can be moved to the other side of the board, which is where
a large BGA's decoupling goes on a real design anyway.

### Three ways to do it, two of them worse

| | completion | nets | impedance | `ddr4_clk` | supply pads with no via |
|---|---:|---:|---:|---:|---:|
| unchanged | 63.68% | 242 | 81/129 | 6/6 | 26 |
| placer free to pick sides (`try_sides=True`) | **45.26%** | 172 | 49/129 | 3/6 | -- |
| U1's decoupling, moved *under* the ball field | 58.42% | 222 | 70/129 | **2/6** | **95** |
| **U1's decoupling, flipped in place** | **64.74%** | **246** | **87/129** | 6/6 | 26 |

The free-choice placer flips 277 parts and their pads then block
`L10_BOTTOM`, a signal layer -- measured at 45.26% and 43.42% on two seeds, so
not a draw.  Moving the capacitors under the ball field is what a real board
does and is wrong *here* for a specific reason: with through vias, the area
under the BGA on the back is where the escape vias land, so the capacitors
collide with the escapes and take 69 supply pads' via sites with them.

Flipped **in place** -- same x and y, back side -- costs nothing and pays.
`pipeline.backside_decoupling` moves the decoupling of any part with at least
`DEFAULT_BACKSIDE_BGA_PADS` (200) pads, which on this board is U1 and its 68
capacitors, and it runs last so legalisation and constraint repair cannot undo
it.

### The emitter had never emitted a back-side part

`to_placement` *raised* on one, because the placement contract was
`(x, y, rotation)` with no side, and emitting a bottom-side part on the front
would have put copper where the router had not reserved any.  The contract is
now four fields and `_place_footprint(side=...)` mirrors the footprint: local
y negated, rotation negated, every `F.*` layer swapped for its `B.*` -- which
is exactly what `geo.transform(..., flipped=True)` does to the pad position
the grid reserves.  **The two flips have to be the same flip**, and a test
compares them: it reads the emitted board back, recomputes each pad's absolute
position the way a KiCad reader does, and requires it to equal the router's,
at a rotation of 90 degrees where a sign error cannot hide.  2787 pads on the
real board, zero mismatches.

Text on the back needs `(justify mirror)` or it reads backwards through the
board; KiCad said so, 136 times, the first time this ran.

### What ships

`out/SHIP`: **64.74%** of 380 nets, 1168 supply vias, 26 supply pads with no
legal site, DRC under the fabricator's own rule file **71 errors, all
long-waived**, and zero `clearance`, `hole_clearance`, `hole_to_hole` or
`shorting_items`.  `isolated_copper` is 8, the lowest it has been.

Honest cost: differential coupling falls from 69% to 55% of routed pair
length, and coupled length itself falls slightly (24 973 to 23 272 cells)
while 6 more impedance-class nets route.  More pairs get on the board and the
average pair is held less well.  That is a real trade and not obviously the
right one; it is recorded rather than buried.

**The board still does not work.** 134 nets have no copper.

### The shape worth keeping

**A stage that has never run is not a supported feature.** `Placement.side`,
`geo.transform(flipped=)` and `RouteGrid._layers_for(pad, side)` had all
modelled two-sided boards since they were written, and the one place that had
to agree -- the emitter -- raised an exception instead. The capability read as
present in three files out of four, which is worse than absent, because it
invites exactly the change that would have emitted copper in the wrong place.

## D-089 -- Looking at the board, and a necked trace or none

**Status:** accepted -- one rendered picture, three hypotheses killed, one fallback shipped
**Date:** 2026-09-14

### Nothing had ever looked at it

Eighty-eight records of measurement and not one rendered image.  Asked why
the work had stalled, the honest answer was that every decision had come from
counts.  So the board was drawn -- copper per layer, part outlines, and the
unrouted nets as pad-to-pad spanning trees -- and read.

Two things were visible at once that no metric in this file had reported:

* **the failures are dominated by long diagonal bundles.**  Median unrouted
  connection 17.7 mm, mean 21.5, p90 **47.0**, max 71.8 on a 102 x 99 mm
  board; 16% are over 40 mm.  Two bundles carry most of it -- the DAC in the
  top-left corner reaching the FPGA, and the FPGA reaching the USB PHY on the
  far right;
* **the routed copper is not spread over the board.**  It fills the left and
  centre; the top-right quadrant and the right edge are nearly bare, and many
  routed nets make long rectangular sweeps around the perimeter to get past
  the middle.

### Three hypotheses the picture suggested, and what they measured

| | completion |
|---|---:|
| shipped at the time | 64.74% |
| floorplan blocks off (`floorplan=False`) | **56.05%** |
| hub-first net ordering (all 194 U1 nets first) | 63.68%, and 65.00 -> 64.74 on a second config |
| board grown to the enclosure, 113 x 108 mm | 61.32% -- identical to 102 x 99 |

The distances are **design intent, not a defect**: the DAC is 37.9 mm from
the FPGA because `follow_declared_proximity` anchors it to its RF output
connectors at the board edge, and the floorplanner already minimises the
inter-block cut -- removing the blocks costs 8.7 points.  Ordering the hub's
links first moves no copper out of the corridors and measures negative twice,
so `hub_first` ships **off** with the tier kept.  Board size is not the lever
either: +80% area buys 8 nets (D-086's sweep).

### What did pay: a necked trace or none

D-086 measured 42 failures as sealed by the impedance widths' *obstacle*
clearance -- open at 0.10 mm, sealed at 0.1456.  Necking board-wide abandons
the impedance every classed net exists for, and gating it on the ball-field
mask reaches only the pads inside a BGA.  The designer's move is neither:
route the net at its proper width if it fits, and if it does not, neck **that
net** and say so.

`relax_width` gives a failed net one attempt at the grid's own 0.10 mm, in
the final pass, after its class width has already failed on the finished
board.  Only classes whose width is a nominal single-ended target --
`default`, `power`, `ctrl` -- are eligible; `lvds`, `sgmii`, the DDR classes
and the clocks are excluded because for them the width *is* the
specification.

| | completion | nets | impedance nets | coupling |
|---|---:|---:|---:|---:|
| without | 65.00% | 247 | 88/129 | -- |
| **with** | **68.16%** | **259** | **88/129** | 69% |

97 nets were offered the narrow width and **12 took it**; the impedance-class
count does not move, because no impedance class is eligible. The router names
those 12 in its notes -- a net below its nominal impedance is a fact the
board has to carry, not a rounding.

### What ships

`out/SHIP`: **68.16%** of 380 nets, 1168 supply vias, 26 supply pads with no
legal site, DRC under the fabricator's own rule file **71 errors, all
long-waived**, and zero `clearance`, `hole_clearance`, `hole_to_hole` or
`shorting_items`.  Differential coupling 69%, impedance-layer compliance 70%,
`isolated_copper` 9.  12 nets are narrower than their class and named.

**Still not a working board.** 121 nets have no copper.

### The shape worth keeping

**Render it and look.**  Eighty-eight records of arithmetic had not produced
the two facts a single picture gave in seconds, and both were about the
*distribution* of the problem rather than its size -- which is exactly what a
scalar cannot carry.  Three of the four hypotheses it suggested were wrong,
and that is the normal yield; they were wrong in ten minutes each because
they were specific enough to test.

## D-090 -- Ripping up the net that walls the pocket, and why it does not pay

**Status:** rejected -- measured negative, machinery kept for diagnosis
**Date:** 2026-09-14

### The hypothesis, and it was a good one

D-086 measured 92 of 147 failures as having a terminal sealed by copper other
nets committed first, with twelve nets doing 72% of the sealing, and an
isolated experiment on the finished grid recovered **23 of 63** affected nets
by removing one offender and letting the neck run.  `_victims` does not aim at
those nets at all: it picks the least critical routed nets with copper
anywhere in a 2 mm-grown bounding box, which on this board holds dozens of
nets, most of them irrelevant.

So: flood the pocket the failed net's terminal can actually reach, using the
router's own free mask, and evict the nets whose copper lines it, most wall
first.

### Three bugs before it ran once, each silent

1. **Seeded on every layer at the pad's centre.**  A top-side pad's cell is
   open board on L3, L8 and L10, so the flood escaped through a layer the pad
   does not touch and hit its cap every time: 0 of ~120 pockets closed.  It
   must seed `grid.terminal`, which is what the search starts from.
2. **Called at failure time.**  A net fails mid-route against a board that is
   still half empty, so at that moment there is no pocket -- the wall is built
   later, by nets that had not been attempted yet.  Moved into the final pass,
   where the grid is finished.
3. **No rip-up budget left.**  `max_ripups` is 150 and the main loop spends
   about 162 (81 events, two victims each), so `ripped_total < max_ripups` was
   already false and every eviction was skipped.  The first two measurements
   came back *byte-identical* to the control, which should have been read as
   "this code did not run" and initially was not.

### What it measures, working

On the finished board, of 60 failures sampled: **25 pockets close** and **16
have a wall that may legally be evicted**.  The walls are dominated by the
supply vias placed before routing (`GND` 2518 boundary cells, `VDD_1V2_DDR`
901, `VDD_2V5` 554), which are not rippable and should not be -- the rippable
remainder is DDR address and expansion I/O.

| | completion | nets |
|---|---:|---:|
| without | **68.16%** | 259 |
| wall-targeted rip-up in the final pass | 67.37% | 256 |

**Negative, by 3 nets.**  The isolated experiment does not transfer, and the
difference is the shape of the trade: it removed one named offender and
retried *all 24* of its victims, where the router evicts two victims to retry
*one* net and the evicted pair frequently does not come back.

### What is kept

`pocket_walls` and the `_layer_free` helper it shares with `_astar` stay, both
off (`pocket_ripup=False`, `final_ripup=False`).  The wall census is the
clearest available picture of what stops a net -- it is what showed that the
pockets are lined mostly by the supply vias D-083 deliberately placed first --
and `_layer_free` removes a second implementation of "may this net stand
here", which is the defect class this file keeps recording.

### The shape worth keeping

**An A/B that comes back byte-identical is a bug report, not a result.**  Two
runs of this measured exactly the control's completion, impedance count and
net list. That is not what a real mechanism with no effect looks like; it is
what unreachable code looks like. The third bug was found by asking why the
numbers were *too* equal.

## D-091 -- Every router knob, re-swept on the rebuilt router, and still flat

**Status:** accepted -- five negatives, one criterion corrected
**Date:** 2026-09-14

D-069 swept the router's parameters and found none of them mattered.  Since
then the via keepout, the obstacle erosion, the fab hole rule, the neck gate,
the perimeter fanout, the width fallback and the back-side decoupling have all
changed, so the sweep was re-run rather than inherited.  Against 68.16% with
88 of 129 impedance-class nets:

| | completion | impedance |
|---|---:|---:|
| shipped | **68.16%** | **88/129** |
| `order_by="long"` | 62.11% | 74/129 |
| `order_by="pins"` | 66.05% | 83/129 |
| `final_passes=2` | 68.16% | 88/129 |
| `victims_per_attempt=4` | 64.21% | 80/129 |
| `rip_up_attempts=2` | 65.79% | 81/129 |

Flat or negative, every one.  The second final pass is *exactly* identical,
which is the correct behaviour rather than a bug: the first pass already
retried every failed net at 1.5M expansions on the finished grid, so the
second finds the same board.

### And the supply vias are not the ceiling either

The pocket census (D-090) showed the walls sealing failed nets lined mostly by
supply-via keepouts -- `GND` alone 2518 boundary cells -- and a through via
blocks a five-cell ring on all four signal layers with no pad under it on
three of them.  That suggests blind L1-L2 supply vias, which is an HDI tier.
The upper bound says no: routing with **every one of the 612 ground vias
removed** -- not a shippable board, 692 pads would reach no plane -- is
**69.29% against 68.16%**, five nets.

**Dominating a census is not the same as being the constraint.** The ground
vias line most of the wall because there are 612 of them everywhere, not
because they are what holds the door shut.

### The criterion was wrong, and it changed a decision

A seed re-sweep against the rebuilt router put seed 1 at **69.47%** against
seed 7's 68.16% -- and at **81/129** impedance-class nets against 88.  Five
more nets, seven fewer of the ones that carry DDR, LVDS and SGMII: twelve
extra slow nets bought with seven high-speed ones.  Seed 7 stays.

Completion alone has been the headline all through this file and it is the
wrong single number.  A board is not better for connecting a test point if it
disconnects a byte lane.  Quote completion **with** the impedance-class count,
the way `out/SHIP` already quotes it with the unconnected-supply-pad count.

## D-092 -- Placement decides this board, and no cheap measure of a placement predicts it

**Status:** accepted -- one estimator built and disqualified, one negotiated router accepted
**Date:** 2026-09-14

### The premise is right, and it is this file's own data

Across twelve seeds the completion spread is **10.5 points** (58.95 to 69.47)
and across the seven re-measured on the rebuilt router it is 4.5.  Every
router change in D-083 through D-091 put together moved less than that.  So
the placement is the dominant variable, and the question is whether a
placement can be *judged* without routing it.

### An estimator whose supply is measured, not modelled

D-075 disqualified RUDY here and named the fix: its supply model counts a
bin's area as channel and ignores via keepouts, so overflow came out
identically zero on every placement and it ranked the worst seed best.  The
grid already knows the answer -- `RouteGrid` is built from pads, courtyards,
keepouts and the fanout **before any net is routed** -- so the supply can be
counted instead of estimated, for about five minutes a placement and no
routing at all: free cells per layer, and cells where one more via could
legally stand.

Ranked against seven placements whose completion and impedance-class count
are measured:

| metric | rho vs completion | rho vs impedance nets |
|---|---:|---:|
| free cells, L1 | +0.500 | +0.214 |
| free cells, all layers | +0.464 | +0.464 |
| via sites, board | +0.500 | +0.214 |
| **via sites, hub halo** | **+0.571** | +0.143 |
| RUDY peak demand / measured supply | +0.429 | **-0.500** |
| RUDY overflow against measured supply | -0.107 | +0.643 |

Better than RUDY -- the metrics no longer saturate, and the overflow that was
identically zero on D-075's model is still zero on this one only because the
measured supply genuinely exceeds RUDY's demand everywhere.  **Still not
predictive.** rho 0.571 on seven points is not significant, and the sign
flips between the two outcomes that matter.

The reason is visible in the numbers themselves: across seven placements
`via_sites` spans **65.08% to 65.38%** and `via_sites_hub` 44.86 to 47.76,
while completion spans 65.00 to 69.47.  The placements barely differ in
aggregate supply and differ a great deal in outcome.  **What distinguishes a
good placement here is not how much room it leaves but where** -- which
particular pads end up sealed, which corridors line up -- and no scalar over
bins carries that.

`spread0`, which D-047 identified as the term scaling the density objective
into irrelevance and which `pipeline.run` now exposes, is negative at both
values tried: 0.005 -> 66.05%, 0.05 -> 63.95%, against 68.16%.  Spreading is
still not the answer.

**So the only reliable evaluator of a placement on this board is the router.**
Screen seeds by routing them, and rank by the impedance-class count as well as
completion.

### Negotiated congestion, finally worth its time

`bdgen.layout.negotiate` (PathFinder) was written when greedy sat at 59% and
has not been run since the grid was rebuilt.  Re-run against the current
router it reports the gap directly: at iteration 0, with no contention
penalty, **318 of 380 nets route** against greedy's 259.  Six sevenths of the
remaining failures are contention, exactly as that module's header claimed.

It does not converge -- overuse rises from 11 282 to 44 555 and is still
34 125 at iteration 16 -- so the historical-cost schedule does not tame this
board within a time budget.  What saves it is the module's own abandonment
step: drop one net from each contested cell, keep what is legal, and feed the
rest to a greedy pass as validated suggestions.

| | completion | nets | impedance |
|---|---:|---:|---:|
| greedy | 68.16% | 259 | 88/129 |
| **negotiated hybrid** | **68.95%** | **262** | **90/129** |

86 nets survive as negotiated paths and greedy fills the rest.  Better on
both criteria, legal, and it cost an hour of compute for three nets -- which
is the honest summary of where this board is.

## D-093 -- The FPGA's own pin and bank assignment is not the lever

**Status:** rejected -- two estimates, both negligible, neither implemented
**Date:** 2026-09-14

Placement dominates this board (D-092: a 10.5-point completion spread across
seeds), and the obvious placement-adjacent lever on an FPGA design is the one
a real flow uses after placement: **pin swapping**.  `builder.allocate` hands
out "the next free I/O pins in a bank" in bank order, so which ball carries
which signal is arbitrary geometry-wise.  Two estimates, before building
anything:

| | total ball-to-far-end distance | cut |
|---|---:|---:|
| as assigned | 6058 mm | -- |
| optimal pin assignment within every bank (Hungarian, pairs kept) | 5931 mm | **2.1%** |
| best re-assignment of interfaces between the two free fabric banks | 5770 mm | **5.3%** |

Both negligible, and the reason is geometric rather than incidental: **the
package is 23 mm across on a 102 mm board.**  A bank occupies a contiguous
patch of the ball grid, so every ball in it is about equally far from anything
outside it -- the two free fabric banks' centroids are 11 mm apart, against
net lengths of 20 to 50 mm.  Where a signal lands *on* the FPGA is swamped by
where the part at the other end sits.

That does not weaken "placement decides this board"; it locates it.  What
matters is the placement of the **other** components relative to the hub, and
that is set by the floorplan blocks and by connectors anchored to the board
edge -- removing the blocks costs 8.7 points (D-089) and the DAC is 37.9 mm
from the FPGA because its RF outputs are at the edge, which is correct.

### The shape worth keeping

**Estimate the headroom before building the optimiser.**  Pin swapping is a
day of work -- assignment problem per bank, differential pairs constrained to
P/N, special-function pins excluded, the netlist rewritten -- and two hours of
arithmetic said it was worth 2%.  The same test that disqualified it also
explained *why*, which is what makes it a result rather than a dead end.

## D-094 -- Functional hierarchy is already doing the work, including where it looks wrong

**Status:** accepted -- four placement experiments, all negative, one misreading corrected
**Date:** 2026-09-14

Placement decides this board (D-092), so the hierarchy that drives it was
examined rather than assumed.  `examples/alpha15/alpha15_polarfire.py` declares 12
functional blocks naming 74 parts; `floorplan.expand_blocks` follows
`attributes["decouples"]` transitively and reaches **428 of 470**, leaving 42
(mostly pull-ups and terminators that state no owner).  Each block gets one
rectangle sized by its members' courtyard area, and `region_cost` is
**one-sided** -- a part pays for overhang and nothing at all inside.

### What looked wrong

Drawing the blocks as placed, their bounding boxes sum to **276% of the
board**: they overlap heavily rather than tiling it.  Two are extreme --
`power` holds 137 parts spread over 94 x 88 mm, and `board_features` 5 parts
over 71 x 85 mm.  And `power`'s assigned region is a 41 x 43 mm rectangle in
the **top-right corner**, which is exactly the area that reads as bare of
routing in the rendered board.

The obvious reading: `power` is a functional grouping, not a spatial one --
a regulator must sit near the load it feeds, so 137 parts are being herded
into a corner they do not belong in and paying overhang for it.

### The measurement says the opposite

| floorplan | completion | nets | impedance |
|---|---:|---:|---:|
| all 12 blocks (ships) | **68.16%** | 259 | **88/129** |
| without `power` and `board_features` | 67.11% | 255 | 83/129 |
| without `power` | 64.21% | 244 | 71/129 |
| no floorplan at all (D-089) | 56.05% | -- | -- |

Dropping `power`'s region costs **four points**.  The corner is not wasted
space: it is 137 parts that need almost no routing, held out of the
signal-dense middle.  The region that looked like a mistake is the reason the
centre is routable at all, and the bare patch in the picture was the
floorplan working, not failing.

### The rest of the placement levers, also negative

| | result |
|---|---:|
| optimal pin assignment within every bank | 2.1% wirelength (D-093) |
| re-assigning interfaces between free banks | 5.3% wirelength (D-093) |
| `spread0` raised so the density term bites | 66.05% / 63.95% against 68.16% |
| routing-driven feedback: boost the failed nets' placement weight, re-place | **65.00%**, impedance 81 |

The feedback loop is the interesting failure.  D-092 concluded that the only
evaluator of a placement that works here is the router, so the loop that
follows is: route, raise the weight of every net that failed, re-place,
re-route.  One iteration costs 12 nets and 7 impedance-class nets.  The
placer minimises *total weighted* wirelength, so boosting 121 failed nets by
4x makes them dominate and stretches the 259 that were routing -- it trades
the working majority for the failing minority, which is the opposite of what
was wanted.

### The shape worth keeping

**A picture shows you where to look, not what you are looking at.**  D-089
credits rendering the board with the session's biggest gain, and it earned
that.  Here the same picture produced a confident, wrong diagnosis -- an empty
corner read as wasted area when it was a deliberate quarantine -- and the only
thing that caught it was doing the experiment anyway.  Render to generate
hypotheses; never to conclude.
