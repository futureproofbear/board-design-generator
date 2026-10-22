---
name: part-intake
description: Add a part to the bdgen library, or replace a part's placeholder pins with real ones. Use whenever a new component is introduced, a footprint or ordering code is in doubt, or `bdgen references` reports a part as placeholder or inferred.
---

# Adding a part to bdgen

A part with invented pin numbers looks exactly like a part with real ones. The
netlist builds, ERC passes, the BOM prints — and every trace lands on the wrong
pad. This procedure exists because that happened repeatedly on this project.


## Correspondence, not just provenance

A part is not intaken until the footprint has been checked to be *that part's*
footprint. Recording where the pins came from is necessary and not sufficient.

`Y1` on the ALPHA15 shipped with an Abracon ABLNO-V value on a Fordahl DFAS3
footprint — 66 mm² against the real 180 mm² — and with pins 1 and 2 swapped
against the datasheet, putting the tuning voltage on the ground pad and the
ground rail on the frequency-control input. It passed every existing check,
because each verified that something existed and was sourced.

So, before adding a part:

- **Compare the datasheet's body dimensions against the footprint's courtyard.**
  ABLNO is 9.2 × 14.8 mm; the Fordahl footprint is 10.1 × 9.12 mm. One number
  either way and the error is visible without any vendor knowledge.
- **Read the pad drawing and transcribe pin *numbers*, not just names.** Pin
  names come from whichever symbol was to hand and are not evidence about the
  package.
- **Check the manufacturer token.** `layout.footprint_package` now fires when the
  part identity and the footprint name each contain a known vendor token and they
  disagree — one finding and no false alarms across 387 parts. It is a backstop,
  not a substitute for the dimension check: a footprint from the right vendor and
  the wrong series passes it.
- **Record the supply current from the datasheet**, not from a similar part. Y1's
  was declared 30 mA against a datasheet 35 mA at 100 MHz.


## 1. Look in the workspace before the web

```bash
ls references/
```

Datasheets get dropped there. Checking took one command and would have saved
several rounds of scraping, plus an incorrect claim that none had been
supplied. **Always look first.**

If it isn't there, invoke the `datasheet-source` skill rather than guessing at
URLs.

## 2. Never take pin numbers from a search result

Two web searches returned two *different* and both *wrong* pinouts for the
LTC2387-18. Read the PIN FUNCTIONS table in the PDF itself:

```bash
python -c "
from pypdf import PdfReader
r = PdfReader('references/<file>.pdf')
open('/tmp/x.txt','w',encoding='utf-8').write(
    '\n'.join((p.extract_text() or '') for p in r.pages))"
grep -n -i -A40 "PIN FUNCTIONS\|Pin Function Descriptions\|PIN DESCRIPTION" /tmp/x.txt
```

## 3. Confirm the package before the pins

**And confirm the package can be routed on the fabrication tier the board
is ordered on.** A 0.5 mm-pitch BGA's interior balls have no legal escape
with through vias: no trace fits between 0.25 mm balls 0.25 mm apart
(0.10 + 2 × 0.09 = 0.28), and no via fits in the 0.35 mm diagonal. The
STULPI01A (uTFBGA-36) shipped on the ALPHA15 for months; D-083's reach
classification found seven of its nets sealed on an *empty* board, and the
replacement (USB3320C-EZK, QFN-32, every terminal on the perimeter) was a
part-intake job, not a router job (D-084). Rule: **fine-pitch BGA at or
below 0.5 mm ⇒ HDI or a different package.** Say which at intake, in the
part's docstring.


Check the ordering code against the package. `LTC2387CMS-18` was carried for
most of this project; `CMS` is the MSOP suffix and the part is a 32-lead QFN —
`LTC2387IUH-18`. A wrong suffix means a wrong footprint means a dead board.

Cross-check the lead count in the footprint against the row count in the pin
table. They must agree.

## 4. Transcribe to `vendor/pinouts/<key>.csv`

Columns are `pin,name,type,supply`; `type` uses the legacy KiCad letters
(`I O B T P W w C N U` — see `bdgen/library/kicad_legacy.ETYPE`). Include the
exposed pad as its own row. Record the source document in
`vendor/pinouts/README.md`.

Use the datasheet's own mnemonics verbatim — `CSB` not `CS_N`, `SDIN` not
`DIN`, `IN+` not `AIN_P`. Renaming to something tidier means the design's
`wire_named()` calls silently match nothing.

## 5. Define the part

`bdgen/library/discretes.py`, via `_native(...)`. `pinouts.apply()` runs
automatically on load and replaces the placeholder pins. Then:

- **rails**: every supply, with real min/max from the recommended operating
  conditions. The LTC2387-18 has three, not the two originally modelled, and
  its OVDD is 2.5 V only rather than 1.8–2.5 V.
- **input_levels**: if the datasheet gives fixed VIH/VIL rather than levels
  ratiometric to a supply, record them with the `pins` scope they apply to.
  This is what `si.logic_level` checks against.
- **footprint**: must resolve. `bdgen/library/footprints.py` validates against
  the installed KiCad libraries and anything under `references/**/*.pretty`.

## 6. Verify

```bash
python -m bdgen.cli references <design>      # exits 0 only when all verified
python -m bdgen.cli check <design>
python -m bdgen.cli export <design> --formats schematic,erc
python tests/test_bdgen.py
```

Expect the design to break when real names replace placeholders — that is the
procedure working. Fifty-one DDR pins were silently unconnected until real
names exposed it.

## 7. Update the record

```bash
python -m bdgen.cli references <design> --update REFERENCES.md
```

A test asserts the document matches the design, so a stale one fails CI.

## Provenance is not optional

Every part carries `pin_source`. The trust levels in `bdgen/references.py`:

| Source | Trust |
|---|---|
| `vendor-symbol:` — vendor symbol for the exact ordering code | verified |
| `datasheet:` — hand-transcribed | verified |
| `kicad:` — stock KiCad library | verified |
| `derived:` — inferred from a sibling part | **inferred** |
| `generated` | **placeholder** |

**Verified pin data is not an orderable part.** `references` measures whether a
library part has a real *pin table*, and nothing else. The ALPHA15 reports "39
verified, 0 inferred, 0 placeholder" while 366 of its 431 placements carry
`CAP`, `RES` or `IND` as their MPN and 98 of 108 BOM lines have no
manufacturer — nothing had ever asked whether a 0402 capacitor had an ordering
code, so nothing recorded one (D-035). Irrelevant to bare-board fabrication, a
hard blocker for assembly. Give every passive a real MPN and manufacturer at
intake, not when the BOM is first read by someone trying to buy from it.

**Inference is not a substitute for the part's own data.** The FCVG784 ball map
was derived from a sibling in the same package, on the evidence that all three
FCVG484 transcriptions agreed on every one of 484 balls. It was still wrong:
bank 9 has 60 I/O, not 84. Mark inferences as inferred and replace them.


## The footprint resolver substitutes silently, and it substituted wrongly

`library.footprints.resolve` falls back to "the closest installed footprint"
when the requested one is not an exact hit. That fallback matched
`Texas_DSG0008A_WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm` with
**`Texas_UQFN-8_1.5x1.5mm_P0.5mm`** — a different package, 1.5 mm square
instead of 2 mm, and **no thermal pad at all**, on an eFuse whose datasheet
says "the exposed pad must be connected to GND".

Three things had to line up, and all three did:

- `_features` took the **first token** as the package family, so the family of
  that name was `TEXAS` and it matched every other TI footprint in the library.
  Fixed with `_VENDOR_PREFIXES`; families now read `DSG0008A`, `UQFN`, `LQFN`.
- Pin count matched 8 against 8, because **an exposed pad is not in the name**.
  The part has 9 pins.
- The size test allows 4 mm of slack, so 2×2 against 1.5×1.5 passed.

Nothing reported it. It surfaced two stages later as `('U23', '9')` in
`LayoutContext.missing_pads` — an unbindable pin, three abstractions away from
the cause.

**So: after adding a part, assert its footprint is an *exact* index hit.**

```bash
python -c "
import sys; sys.path[:0]=['.']
from bdgen.library import footprints as F, standard_library
idx = F.index()
for k in ('my_new_part',):
    fp = standard_library().get(k).footprint
    print(k, fp, 'EXACT' if fp in idx else '*** WILL BE SUBSTITUTED ***')"
```

`apply_to_design` also returns the substitution list — `[c for c in changes if
c['resolved']]` should be empty for anything you just intaked.

## Check the library prefix; do not write it from memory

The above happened because I wrote `Package_DFN_QFN:` for a footprint that
lives in **`Package_SON:`**. A `find` across the whole footprint tree returns
the file and tells you nothing about which library it belongs to. Read the
directory name:

```bash
find "$KICAD/footprints" -name "<name>.kicad_mod"
# The library is the *.pretty directory the file sits in:
#   .../footprints/Package_SON.pretty/Texas_DSG0008A_WSON-8-...
#                  ^^^^^^^^^^^ this is the prefix
```

## Two members of one family can have different reference voltages

`LT8645S` regulates FB to **0.97 V**; `LT8610AC` regulates it to **0.800 V**,
and the datasheet says so in its opening paragraph — "a lower feedback voltage
of 800mV". Same vendor, same product line, adjacent part numbers. Assuming one
value would have put the wrong voltage on every rail computed from it.

Read the FB pin's own description for each part. Never carry a divider ratio
across from a sibling.

## Host notes, from another round of retrieval

Confirming and extending the table above:

| host | what happened |
|---|---|
| **TI** `ti.com/lit/ds/symlink/<part>.pdf` | worked first time, 49 pages |
| **Farnell** `farnell.com/datasheets/<id>.pdf` | worked twice for ADI parts where analog.com would not. Find the id through a search |
| **ADI** `analog.com` | timed out on every attempt, `curl` and WebFetch, product pages and `/media` PDFs alike |
| **Mouser** | served its **13,897-byte HTML error page** with HTTP 200, exactly the size recorded above. `file -b` said `HTML document` |
| **RS** | 403 |
| SnapEDA / ComponentSearchEngine / Ultra Librarian | 403 or account wall — ECAD models are not automatable |

**Delete a failed download.** The Mouser HTML page was left on disk as
`references/ADP5074.pdf` for an hour. Anything reading the directory listing
would conclude the datasheet had been obtained.


## The headline current in a part's own title may not be an output current

The LT3581's datasheet is titled **"3.3A Boost/Inverting DC/DC Converter"**.
3.3 A is the *combined switch* limit — a 1.9 A master plus a 1.4 A slave. What
it delivers as an inverting converter from 12 V is **1.5 A**, which is what
its typical application on page 32 is rated at.

`power.source_current_rating` parsed its rating out of the part description,
so it would have read 3300 mA and passed a 3 A rail on a part good for half
that — a false pass, the exact failure that rule exists to prevent.
`rated_ma` now prefers `attributes["iout_max_a"]`, the curated number, and
falls back to the description only when the library states none.

When entering a converter, record the **output** current for the topology you
are actually using, and record which topology that is. A boost part's boost
figure, a buck part's buck figure and an inverting part's inverting figure are
three different numbers on one datasheet.

## A two-pin part still has a pin order, and the footprint has no opinion

`Diode_SMD:D_SMB` has pads `"1"` and `"2"` and nothing that says which is the
cathode. Get it backwards and the diode is reversed in a switching loop —
which no rule on this board catches, because both pins are PASSIVE and both
nets exist.

Read it out of KiCad's own symbol library rather than from memory:

```bash
python - <<'PY'
import re
t = open(r"<kicad>/share/kicad/symbols/Device.kicad_sym", encoding="utf-8").read()
i = t.find('(symbol "D_Schottky"')
for m in re.finditer(r'\(pin.{0,300}?\(number "(\d)"', t[i:i+2500], re.S):
    nm = re.search(r'\(name "([^"]*)"', m.group(0))
    print("pin", m.group(1), nm.group(1))
PY
```

For `D_Schottky` the answer is **pin 1 = K, pin 2 = A**. It took ten seconds
and is the same class of check as reading the exposed-pad dimensions off the
package drawing instead of recognising the package by name.

## Read the datasheet for one reason and it will tell you about another

Sourcing working voltages for 60 capacitors -- a BOM-tier chore -- turned up
**three real defects that no rule was looking for**, in about an hour:

- The LTC2387-18 asks for *"10uF (X7R, **0805 size**)"* on REFBUF. The design's
  own comment quoted that sentence and dropped the case size, so the
  value-to-package table picked 0603 on both ADCs. MLCC capacitance falls with
  DC bias and falls further in a smaller case; this part supplies the
  per-conversion charge to an 18-bit 15 Msps reference.
- The DP83867IS says of XO: *"Must be left floating if a clock oscillator is
  used."* Y2 is a 4-pin oscillator driving XI, and the design hung 100 nF on
  XO. The USB PHY had the identical arrangement.

All three are the same failure -- **a fact present in the source document and
lost when the design was captured** -- and none was reachable from the netlist,
the rules or the board. Each needed somebody to open the PDF for an unrelated
question.

So when a chore sends you to a datasheet, read the pin's *whole* entry, not
just the field you came for. The paragraph around your number is where the
capture errors live.

### Removing a part is two edits, not one

Deleting the capacitor from XO left the pin wired to a one-pin net, which KiCad
reported as `isolated_pin_label`. **"Left floating" means absent from the
wiring map**, not connected to a net with nothing else on it. The test caught
the half-finished fix; nothing else would have.

### State what cannot be derived, do not teach the deriver to guess

`builder._working_voltage` returns `None` for a capacitor on a signal net and
says why: *"a voltage rating chosen from a guess is the failure this whole
module exists to avoid."* That is correct and was nearly "fixed". The real gap
was that the design had no way to **state** a voltage the rail table cannot
derive, so `b.capacitor(..., working_v=, footprint=)` now exist.

Put the citation at the call site, not in a table elsewhere -- the quoted
sentence beside the value is what makes it auditable later. And prefer a
derivation over a literal where one exists: the six LT3045 SET capacitors take
`d.rails[rail].voltage`, because the SET resistor is already sized `V x 10k`
and the part servos OUT to SET, so the two cannot drift apart.

### Mark weaker evidence as weaker

Two of the values are domain bounds rather than pin specifications -- the
DP83867's absolute-maximum table lists MDI, the MAC interface, JTAG and XI and
**does not list the SGMII pins** -- and one rests on a pin name because the
vendor's datasheet was not obtainable. Each says so in its comment. A citation
that overstates its own strength is worse than none, because the next reader
cannot tell which numbers to re-check.


Check the ordering code against the package. `LTC2387CMS-18` was carried for
most of this project; `CMS` is the MSOP suffix and the part is a 32-lead QFN —
`LTC2387IUH-18`. A wrong suffix means a wrong footprint means a dead board.

Cross-check the lead count in the footprint against the row count in the pin
table. They must agree.

## 4. Transcribe to `vendor/pinouts/<key>.csv`

Columns are `pin,name,type,supply`; `type` uses the legacy KiCad letters
(`I O B T P W w C N U` — see `bdgen/library/kicad_legacy.ETYPE`). Include the
exposed pad as its own row. Record the source document in
`vendor/pinouts/README.md`.

Use the datasheet's own mnemonics verbatim — `CSB` not `CS_N`, `SDIN` not
`DIN`, `IN+` not `AIN_P`. Renaming to something tidier means the design's
`wire_named()` calls silently match nothing.

## 5. Define the part

`bdgen/library/discretes.py`, via `_native(...)`. `pinouts.apply()` runs
automatically on load and replaces the placeholder pins. Then:

- **rails**: every supply, with real min/max from the recommended operating
  conditions. The LTC2387-18 has three, not the two originally modelled, and
  its OVDD is 2.5 V only rather than 1.8–2.5 V.
- **input_levels**: if the datasheet gives fixed VIH/VIL rather than levels
  ratiometric to a supply, record them with the `pins` scope they apply to.
  This is what `si.logic_level` checks against.
- **footprint**: must resolve. `bdgen/library/footprints.py` validates against
  the installed KiCad libraries and anything under `references/**/*.pretty`.

## 6. Verify

```bash
python -m bdgen.cli references <design>      # exits 0 only when all verified
python -m bdgen.cli check <design>
python -m bdgen.cli export <design> --formats schematic,erc
python tests/test_bdgen.py
```

Expect the design to break when real names replace placeholders — that is the
procedure working. Fifty-one DDR pins were silently unconnected until real
names exposed it.

## 7. Update the record

```bash
python -m bdgen.cli references <design> --update REFERENCES.md
```

A test asserts the document matches the design, so a stale one fails CI.

## Provenance is not optional

Every part carries `pin_source`. The trust levels in `bdgen/references.py`:

| Source | Trust |
|---|---|
| `vendor-symbol:` — vendor symbol for the exact ordering code | verified |
| `datasheet:` — hand-transcribed | verified |
| `kicad:` — stock KiCad library | verified |
| `derived:` — inferred from a sibling part | **inferred** |
| `generated` | **placeholder** |

**Verified pin data is not an orderable part.** `references` measures whether a
library part has a real *pin table*, and nothing else. The ALPHA15 reports "39
verified, 0 inferred, 0 placeholder" while 366 of its 431 placements carry
`CAP`, `RES` or `IND` as their MPN and 98 of 108 BOM lines have no
manufacturer — nothing had ever asked whether a 0402 capacitor had an ordering
code, so nothing recorded one (D-035). Irrelevant to bare-board fabrication, a
hard blocker for assembly. Give every passive a real MPN and manufacturer at
intake, not when the BOM is first read by someone trying to buy from it.

**Inference is not a substitute for the part's own data.** The FCVG784 ball map
was derived from a sibling in the same package, on the evidence that all three
FCVG484 transcriptions agreed on every one of 484 balls. It was still wrong:
bank 9 has 60 I/O, not 84. Mark inferences as inferred and replace them.


## The footprint resolver substitutes silently, and it substituted wrongly

`library.footprints.resolve` falls back to "the closest installed footprint"
when the requested one is not an exact hit. That fallback matched
`Texas_DSG0008A_WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm` with
**`Texas_UQFN-8_1.5x1.5mm_P0.5mm`** — a different package, 1.5 mm square
instead of 2 mm, and **no thermal pad at all**, on an eFuse whose datasheet
says "the exposed pad must be connected to GND".

Three things had to line up, and all three did:

- `_features` took the **first token** as the package family, so the family of
  that name was `TEXAS` and it matched every other TI footprint in the library.
  Fixed with `_VENDOR_PREFIXES`; families now read `DSG0008A`, `UQFN`, `LQFN`.
- Pin count matched 8 against 8, because **an exposed pad is not in the name**.
  The part has 9 pins.
- The size test allows 4 mm of slack, so 2×2 against 1.5×1.5 passed.

Nothing reported it. It surfaced two stages later as `('U23', '9')` in
`LayoutContext.missing_pads` — an unbindable pin, three abstractions away from
the cause.

**So: after adding a part, assert its footprint is an *exact* index hit.**

```bash
python -c "
import sys; sys.path[:0]=['.']
from bdgen.library import footprints as F, standard_library
idx = F.index()
for k in ('my_new_part',):
    fp = standard_library().get(k).footprint
    print(k, fp, 'EXACT' if fp in idx else '*** WILL BE SUBSTITUTED ***')"
```

`apply_to_design` also returns the substitution list — `[c for c in changes if
c['resolved']]` should be empty for anything you just intaked.

## Check the library prefix; do not write it from memory

The above happened because I wrote `Package_DFN_QFN:` for a footprint that
lives in **`Package_SON:`**. A `find` across the whole footprint tree returns
the file and tells you nothing about which library it belongs to. Read the
directory name:

```bash
find "$KICAD/footprints" -name "<name>.kicad_mod"
# The library is the *.pretty directory the file sits in:
#   .../footprints/Package_SON.pretty/Texas_DSG0008A_WSON-8-...
#                  ^^^^^^^^^^^ this is the prefix
```

## Two members of one family can have different reference voltages

`LT8645S` regulates FB to **0.97 V**; `LT8610AC` regulates it to **0.800 V**,
and the datasheet says so in its opening paragraph — "a lower feedback voltage
of 800mV". Same vendor, same product line, adjacent part numbers. Assuming one
value would have put the wrong voltage on every rail computed from it.

Read the FB pin's own description for each part. Never carry a divider ratio
across from a sibling.

## Host notes, from another round of retrieval

Confirming and extending the table above:

| host | what happened |
|---|---|
| **TI** `ti.com/lit/ds/symlink/<part>.pdf` | worked first time, 49 pages |
| **Farnell** `farnell.com/datasheets/<id>.pdf` | worked twice for ADI parts where analog.com would not. Find the id through a search |
| **ADI** `analog.com` | timed out on every attempt, `curl` and WebFetch, product pages and `/media` PDFs alike |
| **Mouser** | served its **13,897-byte HTML error page** with HTTP 200, exactly the size recorded above. `file -b` said `HTML document` |
| **RS** | 403 |
| SnapEDA / ComponentSearchEngine / Ultra Librarian | 403 or account wall — ECAD models are not automatable |

**Delete a failed download.** The Mouser HTML page was left on disk as
`references/ADP5074.pdf` for an hour. Anything reading the directory listing
would conclude the datasheet had been obtained.


## The headline current in a part's own title may not be an output current

The LT3581's datasheet is titled **"3.3A Boost/Inverting DC/DC Converter"**.
3.3 A is the *combined switch* limit — a 1.9 A master plus a 1.4 A slave. What
it delivers as an inverting converter from 12 V is **1.5 A**, which is what
its typical application on page 32 is rated at.

`power.source_current_rating` parsed its rating out of the part description,
so it would have read 3300 mA and passed a 3 A rail on a part good for half
that — a false pass, the exact failure that rule exists to prevent.
`rated_ma` now prefers `attributes["iout_max_a"]`, the curated number, and
falls back to the description only when the library states none.

When entering a converter, record the **output** current for the topology you
are actually using, and record which topology that is. A boost part's boost
figure, a buck part's buck figure and an inverting part's inverting figure are
three different numbers on one datasheet.

## A two-pin part still has a pin order, and the footprint has no opinion

`Diode_SMD:D_SMB` has pads `"1"` and `"2"` and nothing that says which is the
cathode. Get it backwards and the diode is reversed in a switching loop —
which no rule on this board catches, because both pins are PASSIVE and both
nets exist.

Read it out of KiCad's own symbol library rather than from memory:

```bash
python - <<'PY'
import re
t = open(r"<kicad>/share/kicad/symbols/Device.kicad_sym", encoding="utf-8").read()
i = t.find('(symbol "D_Schottky"')
for m in re.finditer(r'\(pin.{0,300}?\(number "(\d)"', t[i:i+2500], re.S):
    nm = re.search(r'\(name "([^"]*)"', m.group(0))
    print("pin", m.group(1), nm.group(1))
PY
```

For `D_Schottky` the answer is **pin 1 = K, pin 2 = A**. It took ten seconds
and is the same class of check as reading the exposed-pad dimensions off the
package drawing instead of recognising the package by name.

## Read the datasheet for one reason and it will tell you about another

Sourcing working voltages for 60 capacitors -- a BOM-tier chore -- turned up
**three real defects that no rule was looking for**, in about an hour:

- The LTC2387-18 asks for *"10uF (X7R, **0805 size**)"* on REFBUF. The design's
  own comment quoted that sentence and dropped the case size, so the
  value-to-package table picked 0603 on both ADCs. MLCC capacitance falls with
  DC bias and falls further in a smaller case; this part supplies the
  per-conversion charge to an 18-bit 15 Msps reference.
- The DP83867IS says of XO: *"Must be left floating if a clock oscillator is
  used."* Y2 is a 4-pin oscillator driving XI, and the design hung 100 nF on
  XO. The USB PHY had the identical arrangement.

All three are the same failure -- **a fact present in the source document and
lost when the design was captured** -- and none was reachable from the netlist,
the rules or the board. Each needed somebody to open the PDF for an unrelated
question.

So when a chore sends you to a datasheet, read the pin's *whole* entry, not
just the field you came for. The paragraph around your number is where the
capture errors live.

### Removing a part is two edits, not one

Deleting the capacitor from XO left the pin wired to a one-pin net, which KiCad
reported as `isolated_pin_label`. **"Left floating" means absent from the
wiring map**, not connected to a net with nothing else on it. The test caught
the half-finished fix; nothing else would have.

### State what cannot be derived, do not teach the deriver to guess

`builder._working_voltage` returns `None` for a capacitor on a signal net and
says why: *"a voltage rating chosen from a guess is the failure this whole
module exists to avoid."* That is correct and was nearly "fixed". The real gap
was that the design had no way to **state** a voltage the rail table cannot
derive, so `b.capacitor(..., working_v=, footprint=)` now exist.

Put the citation at the call site, not in a table elsewhere -- the quoted
sentence beside the value is what makes it auditable later. And prefer a
derivation over a literal where one exists: the six LT3045 SET capacitors take
`d.rails[rail].voltage`, because the SET resistor is already sized `V x 10k`
and the part servos OUT to SET, so the two cannot drift apart.

### Mark weaker evidence as weaker

Two of the values are domain bounds rather than pin specifications -- the
DP83867's absolute-maximum table lists MDI, the MAC interface, JTAG and XI and
**does not list the SGMII pins** -- and one rests on a pin name because the
vendor's datasheet was not obtainable. Each says so in its comment. A citation
that overstates its own strength is worse than none, because the next reader
cannot tell which numbers to re-check.
