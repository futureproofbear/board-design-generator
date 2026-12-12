<!-- doc: title="Replacing the six placeholder regulators — intake notes" status=draft date=2026-12-01 owner=futureproofbear -->
# Replacing the six placeholder regulators — intake notes

Six of the board's power converters are `mpn_placeholder` ADP7118 symbols,
taken for their real KiCad pin data and never replaced with the parts the
design's own comments describe. `power.source_current_rating` (D-053) reports
them as errors: they are rated 200 mA on rails budgeting up to 5000 mA, and one
is a positive regulator on a −3.3 V rail.

This file records the intake as it is done, so the work is not repeated and so
the *unfinished* parts are visible rather than assumed.

## The requirement

| ref | rail | in | out | budget | topology the code asks for |
|---|---|---:|---:|---:|---|
| U22 | `VDD_3V3` | 12 V | 3.3 V | 5000 mA | buck |
| U21 | `VDD_5V0` | 12 V | 5.0 V | 2500 mA | buck |
| U31 | `VDD_6V0` | 12 V | 6.0 V | 1000 mA | buck |
| U24 | `VDD_N3V3_EXP` | 12 V | −3.3 V | 800 mA | inverting |
| U23 | `VDD_3V3_EXP` | 3.3 V | 3.3 V | 1000 mA | **pass-through** — wants an eFuse, not a regulator |
| U25 | `VDD_5V0_EXP` | 5.0 V | 5.0 V | 1300 mA | **pass-through** — same |
| U29 | `VDD_3V3_CLK` | 5 V | 3.3 V | 600 mA | LDO, and this one is a *real* LT3045 at 500 mA |

## Status

| ref | candidate | datasheet | pinout | footprint | intake |
|---|---|---|---|---|---|
| U31 | **LT8610** 42 V 2.5 A | RELATED PARTS table of LT8645S | not yet read | **`MSOP-16-1EP_3x4.039mm_P0.5mm_EP1.651x2.845mm` exists** | ready to start |
| U21 | **LT8610A** 42 V 3.5 A | not yet fetched | not yet read | same MSOP-16E | ready to start |
| U22 | LT8645S 65 V 8 A | `references/LT8645S.pdf` ✔ | **extracted ✔** | **built ✔** `tools/make_lqfn32.py` | **in the library** |
| U24 | ADP5074 2.4 A inverting | not yet fetched | — | LFCSP-16, likely standard | not started |
| U23/U25 | TPS2595 eFuse | not yet fetched | — | likely standard | not started |
| U29 | 2× LT3045-**1** paralleled | — | already in library | already in library | design change, not intake |

## LT8645S — what was established

From `references/LT8645S.pdf` (Farnell mirror 2280915; analog.com times out on
`curl`, per the `datasheet-source` skill).

**Absolute maximum V<sub>IN</sub> 65 V**, minimum input 3.0–3.4 V. That is
excellent margin on a 12 V jack, and far better than the ADP5074's 15 V.

Package **LQFN-32, 6 × 4 × 0.94 mm**, LTC DWG # 05-08-1512 Rev B.
Pitch `e` = 0.50 mm, D = 4.00, E = 6.00, exposed heat feature 2.40 × 4.40 mm,
lead `b` = 0.25 nom, `L` = 0.40 nom.

Pins, read from the PIN FUNCTIONS table itself, not from a search result:

```
 1        BIAS
 2        INTVCC          (float)
 3,7,20,24  NC
 4,5,6,21,22,23  VIN
 8,9,10,17,18,19 GND
11        BST             (float)
12,13,14,15,16  SW
25        EN/UV
26        RT
27        CLKOUT
28        SYNC/MODE
29        TR/SS
30        GND
31        PG
32        FB              (regulates to 0.97 V)
33-38     GND, exposed pads
corner    mechanical only, tie to GND or NC
```

### Why it is blocked

**No KiCad footprint matches.** The library's LQFNs are 2×2, 3×3 and a 48-lead
7×7; none is 32-lead 6×4. `HVQFN-24-1EP_4x4mm` is *not* a substitute for the
LT8640S either, and the reason matters: note 6 of the package drawing says
"the exposed heat feature is **segmented** and arranged in a matrix format",
so a footprint with one 2.5 × 2.5 mm exposed pad has the right outline and the
wrong pad structure — which is precisely the correspondence failure the
`part-intake` skill exists to prevent.

The datasheet carries a SUGGESTED PCB LAYOUT, but it is a figure: the text
extraction yields bare coordinates (0.0000, 0.2500, 0.7500, 1.2500, 1.7500,
2.2500) with no pad geometry attached. Reconstructing a footprint from that is
the thing the `datasheet-source` skill says not to do.

**So the 5 A rail needs one of:** ADI's own ECAD model for the LQFN-32, a
hand-built footprint from the package drawing read graphically, or a different
part in a standard package.

## The finding that changes the plan

The LT8645S datasheet's own RELATED PARTS table gives the package for the whole
family, and two of the three bucks turn out not to need a custom footprint:

| part | rating | package | in KiCad? |
|---|---|---|---|
| LT8645S | 65 V, 8 A | LQFN-32 6×4 | **no** |
| LT8640S | 42 V, 6 A | LQFN-24 4×4 | no (segmented EP) |
| LT8641 | 65 V, 3.5 A | QFN-18 3×4 | check |
| **LT8610A/AB** | 42 V, **3.5 A** | **MSOP-16E** | **yes** |
| **LT8610** | 42 V, **2.5 A** | **MSOP-16E** | **yes** |
| LT8609/A | 42 V, 2 A | MSOP-10E | check |

So `VDD_5V0` (2.5 A) takes an **LT8610A** and `VDD_6V0` (1 A) an **LT8610**,
both in a footprint the library already has. Only `VDD_3V3` at 5 A is forced
into an LQFN, because no MSOP part in the family reaches 5 A.

**Package availability belongs in part selection, not after it.** Choosing on
electrical specification alone put three custom footprints on the critical path
when two were avoidable.

## ECAD model for the LQFN-32: not obtainable without an account

Every aggregator gates downloads behind registration and refuses automated
requests. Recorded so nobody repeats the attempt:

| source | result |
|---|---|
| SnapEDA / SnapMagic (`snapeda.com/parts/LT8645SIV%23PBF/...`) | **403** — lists the part as "32-TFQFN Exposed Pad", account required |
| ComponentSearchEngine / SamacSys | **403** |
| Ultra Librarian | 404 on the search URL; account required |
| analog.com product page | times out on both `curl` and WebFetch, as `datasheet-source` records |
| **KiCad upstream `Package_DFN_QFN.pretty`** | **515 footprints, no LQFN-32 6×4.** Every QFN-32 is square, 4×4 or 5×5 |

Note the package-name discrepancy: ADI's drawing says **LQFN**, SnapEDA's
listing says **TFQFN**. Worth resolving before trusting their model — it is the
kind of mismatch `layout.footprint_package` exists to catch.

Do not guess distributor URLs. A guessed Digi-Key product id returned a
completely different part (a BZD27C20PW Zener), which would have been taken for
LT8645S package data by anything not checking.

## Is the 5 A real? Yes

It is the reason the LQFN cannot be avoided, so it was checked rather than
assumed. `VDD_3V3` carries **nine child rails** —

    VDD_1V05 6000, VDD_1V8 2000, VDD_1V2_DDR 2000, VDD_2V5 1500,
    VDD_3V3_EXP 1000, VDD_0V6_VTT 500, VDD_2V5_ADC 200,
    VDD_2V5_REF 200, VDD_XCVR_VREF 50 mA

— and the PMIC alone draws about **2.5 A** from it (`metadata["pmic_input"]`:
7.00 W across six sequenced outputs, 2496 mA at 85%). Plus `VDD_3V3_EXP` at
1 A and U1's own 3.3 V banks. 5000 mA is not padded.

## The three ways forward for U22

1. **Get the LT8645S model** (SnapEDA or Ultra Librarian, needs a login).
   Best part by a distance: 65 V abs max against a 12 V jack, 8 A against a
   5 A rail, Silent Switcher 2 with the bypass capacitors integrated so the
   EMI performance does not depend on our layout.
2. **Hand-build the footprint.** The *perimeter* is fully specified
   numerically in the dimension table and needs no figure reading: 32 leads,
   0.50 mm pitch, 10 per long edge and 6 per short edge (10+6+10+6, consistent
   with the corner list 27/32/16/11/1/10/26/17 and with VIN 4,5,6 mirroring
   21,22,23), body 4.00 × 6.00, land pattern 4.50 × 6.50, lead b = 0.25,
   L = 0.40. What is **not** in the numeric table is the six-segment exposed
   pad matrix (pins 33-38) — note 6 says it is segmented in a matrix, and only
   its overall 2.40 × 4.40 envelope is given. That part would be *inferred*
   and must be recorded as such in `pin_source`.
3. **Change the part**, accepting a standard footprint:
   - **TPS54560** — 60 V, 5 A, HSOP-8 PowerPAD, footprint available, TI
     datasheets fetch cleanly. But it is **non-synchronous**: an external catch
     diode carrying ~3.5 A average, roughly 1.4 W of extra dissipation, and it
     sits at exactly 5 A with no headroom.
   - **TPS54620** — 6 A synchronous, VQFN-14, but 17 V maximum input on a 12 V
     jack, which is the same thin-margin objection raised against the ADP5074.

**Recommendation: option 1.** The blocker is a login, not an engineering
problem, and options 2 and 3 both trade something real away to work around it.


## U22 — intake complete

The package drawing was supplied directly (LTC DWG # 05-08-7027 Rev A), which
removed the only blocker. `buck_lt8645s` is now in the library with
`provisional_pins: False`.

**Revision discrepancy, resolved in favour of the supplied drawing.** The
datasheet fetched from Farnell is the 2017 Linear Technology `8645Sf` and cites
DWG 05-08-1512 Rev B with A = 0.94, D1 × E1 = 2.40 × 4.40. The supplied drawing
is ADI/Power-by-Linear branded, DWG 05-08-7027 Rev A, A = 0.95, D1 × E1 =
2.45 × 4.45. The datasheet itself says "refer to
linear.com/product/LT8645S#packaging for the most recent package drawings", so
the newer drawing wins. Both files are in `references/`.

### Footprint

`bdgen_local:LQFN-32-6EP_4x6mm_P0.5mm_EP2.45x4.45mm_6xSegment`, generated by
`tools/make_lqfn32.py`. Verified against the drawing:

| | generated | drawing |
|---|---:|---:|
| overall land X | 4.500 | 4.50 ±0.05 |
| overall land Y | 6.500 | 6.50 ±0.05 |
| heat feature X | 2.450 | D1 2.45 |
| heat feature Y | 4.450 | E1 4.45 |
| courtyard | 5.00 × 7.00 | body 4.00 × 6.00 + 0.5 |

38 pads, numbered 1-38 with no gaps or duplicates, no overlapping pairs, and
every part pin has a pad and every pad a pin.

**Two errors the self-check caught, both worth keeping:**

1. The first version guessed the exposed-pad gaps at 0.05 and produced a heat
   feature of 2.500 × 4.324 against the drawing's 2.45 × 4.45. Solving against
   D1/E1 instead of eyeballing gives Y gap = (4.45 − 3 × 1.408)/2 = 0.113, and
   in X the `1.225` on the drawing turns out to be **D1/2, a position, not a
   segment width** — with the drawn 0.20 gap the segment is
   (2.45 − 0.20)/2 = **1.125**, which is also the `1.125` in the older
   datasheet's dimension text. Two independent sources agree.
2. The first self-check filtered to the long-edge pads and reported the land as
   4.750 in Y against the drawing's 6.50 — the *check* was wrong, not the
   footprint. A check that measures the wrong subset fails exactly like a real
   defect.

### Pins

Transcribed from the PIN FUNCTIONS table of the PDF, never from a search
result. 6 × VIN, 13 × GND (3+3+1+6 exposed), 5 × SW, 4 × NC, and the singles.
Order confirmed twice: the PIN CONFIGURATION prints its top row
"32 31 30 29 28 27" left-to-right so 32 abuts pin 1 at the top-left, and the
assignment is symmetric about that origin.

154 tests pass.
