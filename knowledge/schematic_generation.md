# Generating schematics from code

- **One script per sheet, a short wire stub and a net label on every pin.** Connectivity by net name (local
  label within a sheet, global label when the net appears on more than one sheet). It reads well enough for
  review, ERC works, and the netlist loads into the board. *measured, a private design, 2026-10*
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
