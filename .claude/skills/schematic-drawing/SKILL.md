---
name: schematic-drawing
description: Make a generated schematic read like a person drew it, and prove it with numbers. Use when changing a schematic generator's layout, before sending a schematic PDF to a reviewer, and whenever a review says the drawing is cluttered, overlapping or machine-made.
---

# Schematic drawing quality

A generated schematic is a review document. ERC passing says nothing about whether a person can read it.
Learnings and numbers: `knowledge/schematic_generation.md` ("Drawing quality, measured").

## The engine

Generated schematics are drawn by `bdgen.readable` (`python -m bdgen.readable --design <generator.py> --plan <plan.py>
--out <folder>`); a unit writes a page plan (interface: `bdgen/readable/run.py`), not its own drawing engine. A drawing
change that any unit could use goes into the engine (a recipe, a data-sheet pin arrangement in `styles.py`) with the
equivalence check below; a unit-only arrangement goes into the unit plan's `STYLES` (keyed by part key) or `RECIPES`.
Compare two generations with `PYTHONHASHSEED=0` on both sides; the engine is not stable across hash seeds on every
page.

## The rule for every drawing change

The netlist must come out identical: same parts, references, values and fields, same pins on every net,
no net renamed. ERC no worse. Change the generator, never the generated `.kicad_sch` files by hand.

## Every regeneration

1. Export the PDF and the netlist; compare the netlist with the one before the change.
2. Run both checks and report the counts per page:
   - text over text (PDF words whose boxes intersect, after dropping KiCad's duplicate text layer);
   - wires through text or symbol bodies, wire crossings not at a junction, collinear wires on top of each
     other, wires along block frames, text outside the page frame, labels or text within 0.5 mm of another
     net's pin end.
   Target 0 in every column.
3. Render the pages and look at the densest ones (processor I/O, memory, supervisor, connectors).

## How the drawing should be

- [ ] Text positions computed from measured KiCad text extents (KiCad centres field text on its anchor).
- [ ] Wires never cross; a connection that would cross uses labels at both ends.
- [ ] Global labels at the end of a short stub; power symbols turned away from wires and text.
- [ ] IC pin fields kept clear of other text and wires; symbols wide enough for both pin-name columns.
- [ ] Decoupling and pull banks at a pitch where each value is clear of its neighbour; wide groups wrap.
- [ ] Each decoupling capacitor next to the supply pin of the IC it serves, with a short wire from the pin.
      A one- or two-capacitor rail (a single-gate logic IC, a buffer) hangs off its VCC pin. Place the
      bank against the IC body, not at the corner of the block's bounding box: that rule put lone 100 nF
      capacitors 45 mm from their gates on a private design. *measured, 2026-12*
- [ ] No part joined to its circuit only through power symbols or net names far from the part it serves.
      Measure it on every regeneration: the distance from each rail-to-ground capacitor to the nearest
      supply pin on its rail, and parts with no wire except to power symbols.
- [ ] Callouts of 12 words or fewer, one fact each, next to the part they describe.
- [ ] No analysis summaries, repo paths, review or issue IDs on the drawing: they go, word for word, into a
      design-notes file with one section per sheet.
- [ ] No notes about deleted parts or removed connectors.
- [ ] No generator stamp on the sheets (provenance in the schematic README); every title block has a date,
      a revision and a clean title that fits the frame (shorten the title-block text, not the sheet name).
- [ ] Proofread; one spelling for each term in prose (eFuse, I²C); note text large enough that the stroke
      font does not misread at PDF zoom.
- [ ] Any note that makes a claim about the circuit (a line undriven, a part DNP) checked against the
      netlist before it stays.

## Standards and conventions reviewers expect

Formal references: graphic symbols IEEE 315 / ANSI Y32.2 or IEC 60617 (pick one, KiCad's library is mostly
IEC); reference designators IEEE 200 / ASME Y14.44; document structure, title blocks and cross-references
IEC 61082-1.

- [ ] One symbol convention throughout (IEC: rectangle resistors; no mixed IEEE zigzags).
- [ ] Standard reference prefixes (R, C, L, D, Q, U, J, TP, FB, Y ...).
- [ ] Signal flow left to right, higher voltage at the top, ground at the bottom; one function per sheet.
- [ ] A junction dot on every T; no four-way junctions (stagger into two T's); no dangling wire ends;
      wires on the 1.27 mm grid.
- [ ] Off-sheet signals as labels with sheet cross-references; supplies as power symbols; every unused
      pin marked no-connect.
- [ ] Each part with reference, value, the rating that matters (voltage, tolerance, dielectric) and DNP
      status; decoupling grouped at its IC's supply pins; pull-ups at the pin they serve.
- [ ] Meaningful net names; active-low marked one way (`_N`); pairs `_P`/`_N` and only real pairs.
- [ ] Title block on every sheet: title, "sheet N of M", revision, date, drawn by, checked by (left for the
      reviewer); a revision table on the first sheet.
- [ ] Review aids: block diagram first, power tree, reset and clock overview, connector pin-out tables,
      build-options (fitted or DNP per build) table, test points shown.

## Generator tells: vendors read these as machine-made

Fabricators and layout vendors read the schematic too, and judge the design by it. Before any PDF goes out,
sweep for artefacts a human designer would not leave:

- [ ] Power flags (PWR_FLAG) on the rail's wire where the rail is sourced (eFuse, switch or regulator
      output, ferrite, connector pin), never in a separate "ERC flags" block; no flag on a net that
      already has a driver.
- [ ] No helper or bookkeeping blocks, no generator stamp, no review IDs or repo paths, no changelog notes.
- [ ] No part drawn as an island of label stubs; no auto net names (Net-(...)) shown.
- [ ] No lone capacitor between a rail symbol and ground, far from any IC: the reader cannot tell what it
      decouples.
- [ ] Spacing follows the circuit, not one rigid grid; callouts say something the value does not.
- [ ] No note repeated on many pages; no-connect markers on genuinely unused pins only.
- [ ] Reference numbers run in reading order within a page where the board allows renumbering.
