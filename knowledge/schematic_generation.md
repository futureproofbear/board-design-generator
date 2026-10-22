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
