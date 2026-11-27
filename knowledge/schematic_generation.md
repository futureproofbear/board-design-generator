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
  superseded 2026-11*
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
