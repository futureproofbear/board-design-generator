<!-- doc: title="Vendor package for turnkey design and assembly" status=current date=2026-12-12 owner=futureproofbear -->
# Vendor package for turnkey design and assembly

For a direct order of a finished board from a board house (you send Gerbers, BOM and placement), use the
`fab-release` skill instead; this file is for contracting the layout, fabrication and assembly together.

How to build the package a supplier quotes from and designs to, when the PCB layout, fabrication, part
sourcing and assembly are bought turnkey. Learned on a processor board whose first package was built too early
and had to be rebuilt after review.

## 1. When: gate it

Build the package only after stages 0-4 pass (requirements and interfaces, part selection and intake, schematic,
pre-layout analysis). A package built on a schematic whose analyses still fail is rebuilt within days: the analyses
change parts.

- The package builder runs the design's stage gates itself (`tools/stage_gate.py status --all`, heavy gates included)
  and refuses to build while any stage 0-4 gate fails.
- A gate may be waived for the package only by the owner, one line per gate, in a waiver file
  (`docs/release/package_waivers.md`): `- <gate name>: <reason> (owner, YYYY-MM-DD)`. An agent never writes a waiver
  in the owner's name; it drafts the proposal and the owner adds the line.
- Typical package waivers: fabrication decisions the supplier's quote will close; other units' interface agreement
  with a stated update path; internal documents (the design document) not sent to the supplier.

## 2. Checks the builder enforces (hard failures)

1. **Part-by-part check** of the package netlist against the part register and the placement list, for every
   reference: exactly one orderable part number; the same part number in schematic, BOM and placement list; the
   footprint equal to the register's footprint for that part number; the symbol name not naming a different ordering
   code than the BOM (a symbol named after the commercial grade while the BOM orders the automotive grade is a
   defect). "A / B" or "A, B" part-number lists in a BOM row (divider pairs) are resolved per part by value at
   generation time, or the generator stops.
2. **Connectivity**: the package netlist's node sets equal the design's; names differ only by the package rename table.
3. **Neutrality scan** of every generated file (PDF text, schematic, netlist, footprints, reference board, CSVs):
   - hard words (project, organisation, person, programme context) fail the build;
   - context words are listed for review, and matched inside identifiers too: in `SECRET_CS1_N` or `SECRET_EN_J` (with SECRET a context word) the
     underscore is a separator, so `\b` word boundaries miss them (use `(?<![A-Za-z0-9])` / `(?![A-Za-z0-9])`);
   - context-revealing net names are renamed in the package copy only, stem-aware (a suffix such as `_J` or `_S`
     still renames); the rename map stays with the owner and is never sent.
4. **First-issue scan**: no revision letters, design-pass labels, "since", "removed <date>" or other history wording
   when the package is a first issue.
5. **Register coverage**: every part number in the package has a register row with a checked data sheet.

## 3. Before release: an independent review

Run a supplier-eye review by a reviewer that did not build the package (a fresh agent with the package path and
the neutrality rule, not the builder's conclusions). It found, on a package that passed every automatic check:
a too-small land under a part changed late, 51 resistors with two part numbers, stale symbol codes, a "shared lands"
note that could not be built, placement blocks over full, missing differential pairs, history wording, and
neutrality leaks the scanner missed. Fix, rebuild, re-run the review on the final build.

## 4. Contents

| Document | Content and lessons |
|---|---|
| README | scope (layout, fabrication, sourcing, assembly, inspection), deliverables back, what the supplier's quotation must state (price per quantity, design once, lead time with the longest-lead parts, proposed stack-up, capability for the via aspect ratio and plating class, exceptions); no quotation form: the supplier quotes in its own format |
| Schematic | PDF as the reference; native project; netlists in the formats other tools import (Allegro, PADS, OrCAD, Cadstar) and a CSV pin list. Most suppliers re-capture in their own tool: the re-captured netlist is returned and compared with the supplied one before layout starts |
| BOM | one part number per line, manufacturer, package, grade, fit/DNP; assembly variants as a fit table with a part number per variant; codes that contain commas quoted and explained |
| Mechanical | outline and keep-outs with explicit relative dimensions: each connector to the nearest edges and the nearest mounting hole, hole-to-hole, connector-to-connector; a dimension table from the same data; height map; enclosure contact areas; gap-pad compression limits |
| Stack-up and routing rules | the stack-up is a target: the fabricator proposes its standard stack-up with the same layer count and roles meeting the impedance targets, the customer approves it, the layout follows it; via drill and aspect ratio limits; pair, length and spacing rules without internal contradictions |
| Placement | block rectangles with an explicit part-to-block list (CSV) and a fill figure from real courtyards; guidance for temperature-sensitive parts; the reference layout lists the parts whose footprint changed since it was made and leaves them out |
| Critical nets | every differential and Kelvin pair, including segments added late (connector-side filter segments, isolation paths) |
| Build and assembly | IPC class (minimum and target), finish, vias tented both sides except bare pads (test points, mounting pads, exposed rims), plugged vias in exposed-pad footprints, bare-board flying-probe test of 100 % of nets, X-ray of BGAs and bottom-terminated parts, DNP and must-fit lists, fit-option rules ("links or filter, never both"), fiducials, records |
| Data sheets | every non-passive part and every passive on a custom land |

Commercial terms the owner sets and the package states: turnkey or consigned key parts, quantities, finish and
solder process, conformal coating, functional test and programming.

## 5. How the builder is made

One script, read-only on the design sources, writes the package folder from scratch:

1. release gate (section 1);
2. copy the schematic, neutralise title blocks and texts, rename nets in the copy, export PDF and netlists;
3. part check and connectivity check (section 2);
4. footprints, 3D models, the reference layout cut from the hand board (KiCad python, parts with changed footprints
   left out);
5. documents as HTML printed to PDF (headless browser with its own profile; delete the old PDF first and fail if no
   new one appears: a stale PDF passed for a fresh one more than once);
6. scans (neutrality, first issue, revision strings) and the review PNGs;
7. a change notice against the previous issue, for the owner's records, outside the package.

Run it under the memory cap, in UTF-8 mode (`python -I -X utf8`), and keep the rename map, change notice and scan
report beside the package folder, never inside it.

## 6. Assembler part numbers (LCSC for JLCPCB)

- **Look parts up in a full catalogue snapshot, not a search endpoint.** The jlcparts project publishes JLC's whole
  catalogue as a split zip (`cache.zip`, `cache.z01`..) holding one SQLite file (about 3.7 GB unpacked; table
  `jlc_components`: lcsc, mfr, manufacturer, package, stock, library_type, description). Join the parts with `cat
  z01..zNN zip`, then extract with Python's zipfile after setting the member's `header_offset` to 4 (the split-archive
  marker), since `unzip` refuses it and 7z may not be installed. One full-table scan matches every BOM part number exactly.
  A community search API returned nothing for about a third of parts JLC does stock (e.g. a common 0402 MLCC), with no
  error. How sure: observed (2026-12-12, 199 BOM lines).
- **Take an alternate only under the BOM's own rule column**, and check stock against the order quantity (references x
  boards), not just stock > 0: several exact matches had 1 to 14 pieces. A catalogue entry with stock 0 is still worth
  its LCSC number (Global Sourcing or pre-order); entries numbered from C99000.. are Global Sourcing placeholders.
- **Keep the numbers in a per-reference part map** passed to the vendor-package tool, with a reason per row, so the
  turnkey BOM keeps the design parts and a regeneration does not lose them. How sure: observed.
- **Fabricator option names change.** A stack-up named in fab notes (JLC "JLC06161H-3313") was renamed in the order
  form ("JLC061611-3313A".."G"). Name the property that matters (here the L1-L2 prepreg) as well as the code. How sure:
  observed.

## 7. Checking stock and price before a quote (2026-12)

- **What to do:** run `tools/fab_stock.py` on the vendor BOM the day you quote, and keep its snapshot with the
  package; fix every FAIL (or name an approved alternate) before asking for the quote.
- **Why:** on a 4-layer power prototype that had passed every layout check, the first run found one resistor
  value with no stock anywhere (lead 16-24 weeks), one IC the assembler had 5 of for a 5-board order, and nine
  lines the assembler did not stock at all. By hand, the same check had taken an afternoon per board.
- **Traps measured on the first runs:** the assembler's library can return a model name that is the part number
  followed by a description, so compare by prefix, not equality; Mouser prices come in the account's currency,
  not the request's, so never add them to USD totals; a vendor BOM can split one part over several lines (one per
  test point), so merge by part number before looking it up; DigiKey returns stock as null, not 0, for a part
  with none.
- **Freshness by hash, not by file time:** `fab_ready.py --outputs` judges outputs by modification time, so a fresh
  clone or checkout calls every committed output "stale". Regenerating is the cure (on a Gerber set made the day
  before, only the generator's date and version lines changed). The release record therefore names the board's
  commit and file hash and a manifest of file hashes, which survive a clone.
- **How sure:** measured (three runs on two boards, 2026-12).
