<!-- doc: title="Generating schematics from code" status=draft date=2026-12-01 owner=futureproofbear -->
# Generating schematics from code

- **The schematic must read like a person drew it: integrated, connected, organised by function.** A
  generated schematic is a review document first; if it looks machine-made, reviewers stop reading it and
  fabricators and customers lose trust in the design. *owner requirement, a private design, 2026-11*
  - **Plan the pages separately from the circuit code.** Circuit modules own parts and nets; a page plan
    assigns each circuit group to a page by function (power entry, each regulator, the processor's supply
    units, memory, clocks, each interface, the supervisor, connectors), with a heading and a one-line note.
    Standard page size (A3 landscape) and a block-diagram first page with page references.
  - **Draw each circuit the way its data sheet draws it** (a recipe per circuit kind: regulator with its
    input, output and feedback parts around it; driver with its termination; connector with its protection),
    and arrange generated IC symbols' pins by function (inputs left, outputs right, supplies top, ground
    bottom) so the wires run straight.
  - **Wires inside a page, labels only between pages.** A net that stays on one page is drawn as wire; a local
    label is allowed only where a wire would be unreasonably long; a global label only for a net that really
    crosses pages, with page references. Supplies are power symbols. Never leave a part as an island of
    labels.
  - **No sparse or overfull pages.** When parts are removed, merge the thin page into its neighbour; when a
    page overfills, split it by function. Connector symbols keep their pins in physical order with pairs
    adjacent and the net names on the wires.
  - **Check it by eye, every regeneration.** Export the PDF, render every page to an image and look at it:
    overlapping text, dangling labels, a part far from its circuit, a near-empty page. Report per page the
    part, wire and label counts and the generator's drawing-problem count; a page whose labels outnumber its
    wires is a candidate for re-drawing. ERC passing says nothing about readability.
  - *measured, a private design, 2026-11: 13 A1 sheets in the stub-and-label style were rejected by the
    owner as machine-made; a page plan with circuit recipes and pin styles gave 29 A3 pages, ERC 0, and the
    netlist compared equal pin-for-pin with the old one.*
- **Superseded: one script per sheet, a short wire stub and a net label on every pin.** Connectivity by net
  name works for ERC and the netlist, but the result reads as machine-made (see above). Keep connectivity by
  net name inside the circuit code; draw the page from the plan. *measured, a private design, 2026-10;
  superseded 2026-11* The engine that replaces it is `bdgen.readable` (see "The readable-schematic engine" below).
- **Two layout passes**: the first measures each group's height, the second lays the columns out so groups
  do not split across columns.
- **Every pin of a placed unit must get a net or an explicit no-connect**; fail the build otherwise. Unknown
  pin names fail too. This catches most transcription errors before ERC.
- **Symbols from the KiCad library when the exact part exists; otherwise generated from a pin table** with
  the datasheet cited in the symbol description. Repeated power-output pins (SW, VOUT): mark one as the
  driver and the rest passive, or ERC reports conflicts.
- **Deterministic UUIDs** (uuid5 of sheet, reference, unit, pin) so regenerating gives a clean diff.
- **Reference designators belong to the design model**, not to the placement. Taking them from a placed
  board ties the schematic to the placement order and makes the flow circular. *observed, a private design*
- **Keep a per-sheet build** (one sheet alone) for fast iteration on a sheet.
- **Bring an existing design into the framework through a bridge, not a rewrite.** Record what the
  design's own generator places (symbols, references, values, footprints, nets, sheets) into the
  framework model, and prove it by comparing netlists as sets of pins per net, with names compared
  separately (KiCad prefixes sheet-local nets with the sheet path). Equal netlists first, then run the
  rules. *measured, a private design, 2026-10: 808 parts, 519 nets equal on the first run*
- **A second design flushes out the framework's assumptions.** The first rule run on a design built
  from stock KiCad symbols found framework bugs, not board defects: capacitors recognised only by the
  framework's own library key, values with ratings ("10 µF 25 V X7R") not parsed, no way to declare a
  deliberate no-connect per placement, one bulk threshold for every kind of rail. Expect it, and fix
  the framework before reading the findings as design errors. *measured, same*
- **Pass deliberate no-connects across with their reason.** Without them, every spare FPGA ball and
  unused channel shows up as an error and the real ones drown.
- **A support part generated per device must not land on a shared line once per device.** A loop over five
  identical devices gave their wired-AND status line five pull-ups in parallel (a fifth of the value). ERC
  sees nothing wrong. Generate shared-line parts outside the loop; the `erc.parallel_pullup` rule flags two or
  more resistors from one signal net to the same rail. It also found a duplicated pull-up in this
  framework's own example. *measured, a private design, 2026-11*

## A pin typed "no connect" never reaches the board

KiCad drops pins of electrical type *no connect* from the exported netlist, even when a wire joins them
to a net, and ERC only reports `no_connect_connected`. A datasheet that says "float, or connect to the
anode" (a shunt reference's third pin) therefore needs a symbol with that pin typed passive; with the stock
symbol the tie is drawn but the pad stays unconnected on the PCB. Compare the netlist KiCad exports with the
design's own netlist pin by pin after every generation: that check found it, ERC did not. **measured**

Regenerating the schematics to check that the committed files are current shows every file as changed even
when nothing is: date stamps, the KiCad version written into the ERC report, ERC UUIDs, and the absolute
library paths in the generated library tables (a git worktree has another path) all move. Compare with those
normalised (or look only at netlist connectivity and symbol content), and restore the committed copies after
a check run so the metadata does not end up in a commit. **measured** (a private design, 2026-11: 120 files
"changed", none in content)


## A net label on every pin is correct and unreadable: draw for the reader, check against the netlist

A generated sheet that connects every pin through a label passes ERC and netlist checks and still cannot be
reviewed: nobody can follow a circuit through 200 labels. For a review document, place every part by hand
(coordinates in code), wire each support part to the pin it serves, keep the power path left to right, and use
a label only where a wire would cross another or the net leaves the sheet. Then make two checks run on every
generation: KiCad's exported netlist must equal the design netlist net by net (as pin sets), and a drawing
check (wire crossings, wires through part, label and text boxes, box overlaps) must report nothing. The
drawing check is what makes a hand layout converge; without it each fix moved a clash somewhere else.
**measured** (a private design, 2026-11: one 84-part power channel; first pass 39 drawing findings and one short through a
label, final 0 and 0)

KiCad turns a symbol's fields with the symbol. For horizontal reference and value text, write the field
angle 0 on a symbol at 0 or 180 degrees and 90 on one at 90 or 270 degrees; the displayed justification is
mirrored on symbols at 90 and 180 degrees (so write the opposite of what you want there). Field positions
are absolute sheet coordinates. **measured** (KiCad 10.0.6 PDF export, all four rotations x both angles)


## Drawing quality, measured

Learned on a private 40-page A3 schematic, 2026-12, which an owner review found cluttered: overlapping
text, wires through labels, notes full of internal references.

- **Measure where KiCad puts text; do not assume it.** The generator assumed reference and value text sits
  on its anchor line; KiCad centres it, so every field landed about 1 mm lower than planned. Label and power
  name heights, character widths and the offset of global-label page lists were also off. Measured against
  a PDF export and corrected, that alone removed about two thirds of the overlaps. *measured*
- **Check the drawing with numbers, every regeneration.** Two checks, both run on the exported PDF and the
  `.kicad_sch` files:
  - text over text: words from the PDF whose boxes intersect (drop KiCad's duplicate text layer first:
    the same word at the same place twice);
  - wires: a wire through a text box or a symbol body, a wire crossing not at a junction, collinear wires
    on top of each other, a wire running along a block frame, text outside the page frame, and a label or
    text within 0.5 mm of another net's pin end.
  Before the fixes: 189 text overlaps, 245 wires through text, 26 crossings, 41 wires along frames. After:
  0 in every column. *measured*
- **Never route a wire across another; use labels.** A connection that would need a crossing gets a net
  label at both ends. Global labels sit at the end of a short stub, never across a wire. Power symbols turn
  away from wires and nearby text, and a second copy of the same rail on one wire run is dropped.
  *measured*
- **Keep the pin field clear.** Reserve the area of an IC's pins with their numbers and names, so no other
  text or wire enters it; make generated symbols wide enough that left and right pin names on one row do
  not collide.
- **Give banks room.** Decoupling and pull-resistor banks at a pitch where each value is clear of the next
  part; wrap a bank or an IC group wider than the page onto a second row. A symbol with a 2.54 mm pin pitch
  (a DRAM) limits how far its labels can spread: stagger them on two columns of stubs.
- **The drawing carries only what a reviewer needs at that spot.** Short callouts (one fact, 12 words or
  fewer) next to the part: rail voltage or current limit, default pull state, "DNP", connector key notes.
  Move analysis summaries, timing and threshold explanations, repo paths and review or issue IDs to a
  design-notes file with one section per sheet, word for word, so nothing is lost. *owner review*
- **No generator stamp on the sheets; fill the title block.** Put the build provenance in the schematic
  README; give every sheet a date, a revision and a clean title. A title too long for the title block runs
  past the frame: shorten the title-block text, not the sheet name (renaming a sheet renames its local nets).
- **Remove history from the drawing.** Notes about deleted parts and removed connectors read as a changelog;
  the drawing shows the current design only. Net names that carry history stay unless the netlist may change.
- **Proofread, and check the font.** Reviewers misread KiCad's thin stroke font at PDF zoom ("rails" as
  "ralls", "I²C" as "12C"); a slightly larger note size helps. Write terms one way everywhere (eFuse, I²C in
  prose; net names unchanged).
- **A drawing change must leave the netlist identical.** Compare parts, references, values, fields and the
  pins of every net before and after; references must not change, because the board depends on them. ERC
  no worse. *measured: three drawing rounds, netlist identical each time*
- **Check a note's claim against the circuit before keeping it.** A note that said a reset line was undriven
  while another page showed a driver was checked by tracing every driver, pull and power-up state; the note
  was right (open-drain drivers only, a defined default). Keep the note as a part note and put the trace in
  the design notes.


## The readable-schematic engine (`bdgen.readable`)

One engine for every unit: a bdgen design drawn page by page from the unit's page plan (`python -m bdgen.readable
--design <generator.py> --plan <plan.py> --out <folder>`; plan interface in `bdgen/readable/run.py`). It writes the
KiCad project, then checks KiCad's exported netlist against the design pin by pin, runs ERC and the drawing check.
Unit-specific things stay in the unit's plan: pages, placement overrides, styles of its own parts, symbol units, the
library and project names and the title block. Keep a unit's drawing changes in the engine only when they are generic
(a recipe for a circuit kind, a data-sheet pin arrangement of a public part). *measured, a private design, 2026-12:
moved from two design repos, the same 30 pages byte for byte, netlist 0 wrong pins, ERC 0*

- **Fix the hash seed when comparing two generations.** The engine's results depend on set iteration order on a few
  pages, so two runs of the same code can differ (`PYTHONHASHSEED` differs per process). Compare with
  `PYTHONHASHSEED=0` on both sides, or compare the netlist (`python -m bdgen.readable.netcompare`), not the files.
  *measured, 2026-12: 2 of 30 pages differed between two runs of one generator; identical with a fixed seed*
- **Key a part's style so that it survives an MPN change.** Styles keyed by the generated symbol's name (the
  sanitised MPN) are dropped without a word when the MPN changes, and the page overflows (a private design: 7 drawing
  problems became 80 after one ordering-code change). Key the unit's own styles by the bdgen part key where you can;
  the engine also reports every unit style entry that matched no drawn part. *measured, 2026-12*

