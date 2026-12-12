<!-- doc: title="Emitting a board" status=draft date=2026-12-01 owner=futureproofbear -->
---
name: pcb-emit
description: Generate or modify the .kicad_pcb board file and its project constraints — footprint placement, pad-to-net binding, stackup, net classes and design rules. Use when working on bdgen/backends/kicad_pcb.py, when DRC on a generated board reports violations, or when adding placement logic.
---

# Emitting a board

The generated board is unrouted, but everything else is set up: every footprint
placed, every pad on its net, the stackup defined, and net classes carrying the
impedance geometry. Routing is deliberately not attempted.

```bash
python -m bdgen.cli export alpha15_polarfire \
  --formats netlist,schematic,project,json,erc,bom,pdf,pcb,drc
```

## The prerequisite that makes this work

**Pad names must equal pin numbers.** Binding is a direct lookup — the pad
named `33` on a QFN-32-1EP gets whatever net pin `33` carries. Check before
building anything:

```python
from bdgen.library import footprints as fp
from bdgen import sexpr
def pads(path):
    n = sexpr.parse_one(open(path, encoding='utf-8').read())
    return {str(x[1]) for x in sexpr.walk(n) if sexpr.head(x)=='pad' and len(x)>1}
# for each instance: {p.number for p in part.pins} - pads(...) must be empty
```

Every part in the library agrees today. A new part that does not must be fixed at the
`part-intake` stage, not papered over with a mapping table. `write_pcb` reports
mismatches in `unbound_pads` rather than silently leaving pads floating.

## Layer ordinals are fixed

KiCad numbers copper `F.Cu = 0`, `B.Cu = 31`, inner layers `1..30`. Technical
layers sit at fixed ordinals above 31 (`Edge.Cuts = 44`, `F.CrtYd = 47`, and so
on) — see `TECH_LAYERS`. These are not free choices; getting one wrong makes
the file unreadable rather than merely wrong.

## The courtyard-offset trap

A footprint's courtyard is **not necessarily centred on its origin**. Placing
by the courtyard's bounding-box centre without correcting for that offset puts
asymmetric parts off-position, and they overlap their neighbours.

The measured cost on this board: a naive grid gave **677 DRC violations** —
clearance, shorting items, mask bridges, courtyards overlapping — which buries
every real finding. Correcting for the offset took it to **zero**.

`courtyard_extent()` returns `(w, h, cx, cy)`; `_ShelfPacker.place()` takes the
offset and positions the *origin* so the courtyard lands in the slot. If you
write new placement code, do the same.

## Two coordinate frames, and the errors that come from mixing them

The placer and the router work **board-relative**. The board file is on the
KiCad page, `BOARD_ORIGIN_MM = (25.0, 25.0)` further out on both axes. Every
coordinate *read back out of* a `.kicad_pcb` is in the page frame, 25 mm away
from every bound, region and outline the requirements file declares.

**`write_pcb` does not add the offset uniformly, and an earlier version of this
document said it did.** It adds it to the outline, the tracks, the vias, the
pours and the shelf-packed *unplaced* parts. It does **not** add it to placed
footprints: those are written at whatever coordinates the `placement` dict
carries, and the contract is that the caller has already converted them with
`pipeline.to_placement()`.

`agent.export` did not. It built the dict inline:

```python
placement = {ref: (p.x, p.y, p.rotation)          # WRONG - board-relative
             for ref, p in session.layout.placements.items()}
```

so every placed footprint landed 25 mm off its own board while the copper sat
correctly inside the outline. Nine hundred and sixty-three DRC violations —
199 `shorting_items`, 313 `clearance` — all of which read as router bugs
(D-056). `verify.frames()` now checks this before DRC runs.

The reason this document was wrong matters: "the emitter handles it" is the
kind of claim that is true of four call sites out of five, and the fifth is
where the bug lives. Say which call sites, or say nothing.

A uniform 25 mm slip is invisible to every placement metric, because
wirelength and overlap are translation-invariant. It surfaces only as KiCad
reporting most of the board hanging off its own outline, or — for tracks — as
copper a clean 25 mm from its pads, read as hundreds of unconnected items
rather than as an offset (D-025).

**State which frame a number is in before comparing it against anything.**
Frame- and coordinate-mixing is the most repeated bug class on this project:
D-030's Y1 false match, D-032's mirrored analogue chain, D-025's 25 mm slip
and D-056's, which is the same slip a second time in a different call site.
Hand placements off through `pipeline.to_placement()`, and convert explicitly
whenever a board file is read back.

## The via the file says is not the via the grid reserved

The router's via model is through-via: every layer legal, every layer claimed.
The emitter wrote the span as the two layers a path changed between, and KiCad
read `F.Cu–In2.Cu` as a blind via and `In2.Cu–In7.Cu` as a buried one — **791
of 1716 vias** on a board whose fab tier makes neither (D-080). No DRC run ever
flagged it, because `write_project` never sets `allow_blind_buried_vias` and
KiCad's default is to allow.

Every via is now emitted `F.Cu–B.Cu`. Two rules to carry:

- **Emit the via type the stackup declares, not the layers the path used.**
  Until a stackup says "blind L1–L3", the only honest via is a through via.
- **`references/*.kicad_dru` is applied only if it sits beside the board.**
  `agent.export` copies the file the escape plan names (`ESCAPE["dru"]`) to
  `<project>.kicad_dru` (D-083); before that, no DRC run on the shipped board
  had ever read it. A fab constraint that matters — via type, minimum drill,
  hole-to-track — has to be in the project settings *and* in that file.

## The escape plan names the fabricator, and four things read it

`examples/alpha15/alpha15_stackup.py:ESCAPE` carries `fab`, `hole_clearance_mm`,
`hole_to_hole_mm` and `dru` beside the via and trace geometry (D-083). Read by:

- the **router** (`agent.route` passes the hole rules; `via_keepout_mm` sizes
  the via keepout from the rule that binds — 3 cells under PCBWay's 0.254 mm,
  2 under JLCPCB's 0.20 mm, and that cell is a 0.8 mm BGA's channel);
- **`write_project`** — `min_hole_clearance`;
- **`agent.export`** — the `.kicad_dru` copied beside the project;
- the **plane-via stage**, through the grid's `hole_clearance_mm`.

Changing the fabricator is one dict and one rule file. Doing it for the
ALPHA15 was a measured decision, not a preference: PCBWay publishes no
10-layer hole-to-copper number and its advanced tier's fails a 0.8 mm BGA by
4 µm; JLCPCB's published 0.20 mm passes with 0.10 mm to spare. The rule file
`references/JLCPCB_ALPHA15.kicad_dru` marks each value JLC (theirs) or CARRY
(PCBWay's, kept where JLCPCB publishes nothing stricter).

## A pad is a rectangle, and a via has a radius

Two geometry tests in the emitter compared a *point* to a *circle of the pad's
half-size*, and both were wrong in both directions: too strict for a via
sitting in a pad it does not centre on (via-in-pad, always), too generous for
an elongated pad, where `max(w, h)/2` describes a circle far wider than the
land. Test copper against copper — distance from the via centre to the pad's
rectangle, at the pad's own rotation inside the footprint plus the
footprint's, against the via's own pad radius. The 14 µm this got wrong
deleted real connections (D-085); see `design-check` for the rule that
follows.

## The emitted width must be the width the router cleared for

`_segments` splits a run where it crosses a fine-pitch ball field, so the
necked stretch is emitted at the grid's trace width and the rest at the net's.
It put the boundary cell in **both** pieces — and the wide piece then covered
a cell the router had cleared under the neck's rule, which spends one cell
less against a via. One 0.3347 mm trace ended 0.0474 mm from a GND plane via
against a 0.09 mm rule. The boundary cell belongs to the narrow piece; the
narrow piece starts at the wide piece's last cell, so the two share a point
and the trace stays continuous. **A rule about cells implemented as a rule
about runs of cells differs at exactly one cell, which is the whole margin.**

## A footprint on the back, and the flip that must match the router's

`_place_footprint(side="bottom")` mirrors the footprint's stored geometry in
local **y**, negates its rotation, and swaps every `F.*` layer for its `B.*`
counterpart. That is not a choice — it is exactly what
`geo.transform(..., flipped=True)` does to the pad position the grid reserves,
and if the two disagree by a sign the emitted pad is not under the trace the
router drew to it. Neither artefact can see that on its own; both are
self-consistent. `test_a_back_side_footprint_lands_where_the_router_reserved_it`
reads the board back, recomputes each pad's absolute position the way a KiCad
reader does, and requires it to equal the router's — at 90°, where a sign
error cannot hide (0° and 180° survive one).

Three things that go with it:

- **The placement contract is `(x, y, rotation, side)`.** It was three fields
  and `to_placement` raised on a bottom-side part rather than drop the side.
  A three-field tuple is still accepted, as "top".
- **Text on the back needs `(justify mirror)`** or it reads backwards through
  the board. KiCad says so as `nonmirrored_text_on_back_layer`, 136 times the
  first time this ran.
- **A pad's own layers still decide its face.** An edge-launch SMA has a
  back-side ground tab on a front-side footprint; a check that assumes "front
  footprint ⇒ front pads" reports 151 false mismatches on this board.

## Emit copper where the grid holds its keepout

The fanout stage emitted escape vias at the ball's exact centre and kept the
grid's keepout on the nearest cell, 59 µm apart at worst. Under a keepout
sized to the rule that was three real `clearance` errors, 6–12 µm short
(D-083). Escape vias and in-pad plane vias are now emitted at the cell
centre; a dogbone that is legal only at the exact diagonal keeps the exact
position and a one-cell-wider keepout (`place_via_copper(extra=1)`), the rule
the plane-via stage already used for off-grid stubs.

## Via technology lives on the stackup, and three things read it

`Stackup.via_technology` is a tuple of signal-layer-name pairs the fabricator
will drill blind or buried — empty for every standard multilayer tier. It is
read by:

- the **router** (`route(via_types=stack.via_types())`) — what it may drill;
- the **emitter** — which span each `Via` is written with;
- **`write_project`** — `allow_blind_buried_vias` follows it, so KiCad's DRC
  rejects any span not declared.

`test_every_emitted_via_is_a_through_via` asserts the three agree on the
shipping board. When they disagreed (D-080) the file said 791 blind/buried
vias, the model said through, and DRC — never told — said nothing. Declaring
blind vias on the ALPHA15 (D-081) means an HDI fab tier and a rule file this
board has *not* yet been checked against; get that file into `references/`
and re-verify before anyone orders.

## Net classes must carry the real geometry

Trace width and gap come from `examples/alpha15/alpha15_stackup.py:impedance_plan()` —
the same solve that produced the stackup. That way the layout tool enforces the
impedance the design was checked against, rather than a default that looks
plausible.

Two things that are easy to get wrong:

- **Solve differentially for a differential target.** Solving the single-ended
  value and letting the pair fall where it may gave 86 Ω against a 100 Ω target;
  edge coupling pulls it down. `stackup.solve_diff()` exists for this.
- **Power must not inherit the escape-width floor.** 0.09 mm is a minimum for
  signal escape under a BGA, not a sensible width for a 3.8 A rail. `power`
  gets 0.5 mm, and a test pins it.

Design rules (`min_track_width`, `min_clearance`, via geometry) come from
`ESCAPE` in the stackup module, so they match what the BGA escape actually
needs.

## Reading DRC

```bash
python -c "
from bdgen.backends import kicad_pcb
print(kicad_pcb.drc('out/<design>/<design>.kicad_pcb',
                    schematic='out/<design>/<design>.kicad_sch')['stdout'])"
```

| Key | Expected | Meaning if not |
|---|---|---|
| `violations` | **0** | a generator bug, usually placement overlap |
| `schematic_parity` | **0** | the board's netlist disagrees with the schematic — the most serious failure this backend can produce |
| `unconnected_items` | **499 = capped** | KiCad stops reporting at 499; the real figures are 1688 / 1145 / 780 for monolith / carrier / mezzanine. Not a progress signal |

Do not filter `unconnected_items` away by relaxing severity — it is the honest
signal that routing has not happened.

Also available headless: `kicad_pcb.render()` for a PNG and
`kicad_pcb.export_step()` for a mechanical model.

## Generating a manufacturing package

Assembled for the first time in D-035, from the placed-and-routed board via
`kicad-cli`. A complete package is:

```
gerbers/   one file per copper layer, plus mask/silk/paste/adhesive/outline —
           RS-274X with X2 attributes and the `.gbrjob` job file
drill/     Excellon, PTH and NPTH in separate files, drill maps, drill report
assembly/  bom.csv, pick-and-place.csv
docs/      schematic.pdf, netlist.net, fab drawing, STEP, the vendor
           `.kicad_dru` actually used, drc-report.json, erc-report.json
```

**Layer names become Gerber filenames verbatim, so they must not contain
whitespace.** The stackup's `L1  TOP` — double-spaced to align a column in the
Python source — emitted `alpha15-L1  TOP.gtl`, and whitespace in a filename is
friction at fab intake. Renaming the files afterwards *broke the package*: the
`.gbrjob`'s internal `Path` entries still named the old files, so all 25
declared layers pointed at names that no longer existed, and a modern fab reads
the job file in preference to parsing filenames. If files are renamed, rewrite
the job file and assert every declared path resolves on disk. The real fix is
upstream — a layer name is data, not presentation.

Two gaps that only appear when the package is actually assembled (D-035):

- **The BOM is not orderable.** 366 of 431 placements carry `CAP`, `RES` or
  `IND` as their MPN and 98 of 108 lines have no manufacturer. This does not
  contradict `references` reporting 0 placeholders — that measures pin tables,
  not ordering codes. Irrelevant to bare-board fab, a hard blocker for assembly.
- **The card edge has no fab instructions.** `J10` is the board's own gold
  fingers, not a component, so it is correctly absent from pick-and-place and
  will read as a BOM/CPL discrepancy. Nothing in the package specifies hard
  gold plating or an insertion bevel; built as submitted the fingers arrive as
  soft ENIG with a square edge.

Whether the package is *acceptable* is three separate gates — see the
`design-check` skill.

## Copper plane pours

Every layer whose `bdgen.stackup.Layer` declares a `pour` net is poured, and
that declaration is the only place the net comes from — never the prose
`purpose`. `Stackup.check()` reports a plane that declares nothing, and
`prov.board_planes` reports a *board file* whose plane layers carry no fill.
Six of the ALPHA15's ten layers shipped bare and no check anywhere compared
"the stack says plane" against "something poured it" (D-045).

**The zones must be filled, and the fill must be in the file.** An unfilled
zone plots nothing: 20 441 bytes of Gerber and zero `G36` region fills against
439 685 bytes and a region fill for the same zone once filled. `write_pcb`
fills by default, through `fill_zones()` → KiCad's own `ZONE_FILLER` in KiCad's
Python. Do not compute `filled_polygon` geometry by hand — a polygon with no
clearance subtraction plots happily and cost 660 DRC errors against 71 — and
do not rely on `kicad-cli ... --check-zones`, which fills only inside that one
exporter run and leaves the artefact empty.

Three things that bite:

- **Every zone on a layer needs a distinct `priority`**, including two of the
  same net. `zones_intersect` fires on touching outlines; adjacent split
  islands at one priority gave 275 errors.
- **A split layer's regions come from where the rails' pads landed** — a
  nearest-pad partition, so every pad falls inside its own net's region. The
  strip split tried first orphaned over half of each rail.
- **A pad the plane cannot relieve gets a solid connection**, and so does any
  `pad_prop_heatsink` thermal via. Without those, 26 `starved_thermal`.

Read the numbers back with `inspect_pcb`: `zones` vs `filled_zones`, and
`plane_layers` vs `bare_planes`.

## A pour connects nothing on its own

Filling the planes is half the job. A pour on `In1.Cu` does not reach an SMD
pad on `F.Cu`, and the plane nets are excluded from the router on the grounds
that "they are poured" — so nothing routes them and nothing else joins them
either. Measured on the freshly-poured board: **21 pads** board-wide were
electrically joined to any pour, `VDD_1V05` — a 3.8 A core rail — had **zero
vias**, and 617 SMD `GND` pads had nothing reaching them.

`bdgen.layout.planevia` (D-046) closes it, and the policy was chosen by
measurement rather than preference: offer **every** pad a via inside its own
land first (zero stub, so zero added loop for a decap), then offer what
remains a via outside the pad with a short trace back. Applied globally in
those two tiers it joins **752 of 966** pads with 737 vias; interleaving the
tiers per pad instead gives 673 vias and 688 joined. Uncapped unconnected
items fall 1396 → 671.

Two consequences worth knowing: KiCad's default island removal deletes plane
fragments containing no via, so adding the vias is also what makes a split
plane reach its pads (`VDD_3V3` 47 → 91 of 91); and **re-fill the pours after
adding vias**, or the copper in the file is stale.

## What this stage does not do

No routing and no length tuning. The length-matched groups exist in the
netlist (`group:ddr4_dq0`, `group:adc0`, …) but are not yet carried into
KiCad's tuning patterns.
