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

