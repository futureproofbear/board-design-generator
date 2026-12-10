# Part verification: the right part, the right footprint, the right datasheet

A board can pass ERC, DRC and every routing check while a footprint is wrong for the part that will be
soldered to it. This note is what a full datasheet pass over a private design (about 120 part numbers,
800 placed parts) found, in generic form. Confidence: **measured** for findings 1-7 (each found and
confirmed against the manufacturer's drawing, numbers compared), **observed** for 8-9 (resolved by
independent sources, vendor confirmation pending). The tools are `tools/part_register.py` (a register with a gate)
and `tools/pad_coverage.py` (footprint pads that no symbol pin covers); the procedure is in the
`part-intake` skill.

## What "exact" must mean

A placement script that maps BOM package strings to library footprints will mark most parts "exact" because
the package name matched ("SOIC-14", "QFN-24 4 x 4"). That is a name match, not a check. Keep four bases
apart in the register:

| basis | meaning |
|---|---|
| custom-from-datasheet | footprint drawn from the manufacturer's land pattern, with document and page |
| library-from-datasheet | library footprint, compared number by number with the manufacturer's drawing |
| library-by-package-name | library footprint chosen by name only: **not verified** |
| approx | a stand-in (another vendor's part of similar size); always wrong until proven otherwise |

Only the first two count. Standard EIA chip passives (0402, 0603 ...) are the one exception: record them as
"n/a (EIA size)" and move on.

## Findings, in order of how often they bite

1. **Stand-in footprints from another vendor.** A power inductor sat on a similar-size inductor footprint
   from a different maker. The body was 1 mm longer, so the pads stopped short of the terminals: the solder
   would have wetted only their inner edge. Compare the terminal span (body length, terminal length) with
   the pad span, not just the body outline.
2. **The ordering code selects the package variant.** One letter pair in a memory part number meant the
   "small flag" DFN (exposed pad 2.0 mm square) instead of the standard DFN (4.0 mm); the library footprint
   was the standard one, so three quarters of the centre-pad paste would land on bare mould compound. Decode
   the whole part number against the ordering table before choosing the footprint, every time. The same
   decode finds grade (commercial vs automotive), flash type (MLC vs pSLC), plating and temperature range.
3. **Exposed pads: compare paste with package metal, not with the copper.** A regulator footprint copied
   from a vendor's own evaluation board had a tab land about twice the package's exposed metal, with full
   paste. Works on a bench board, gives solder balls and a floating part in production. The vendor's newer
   datasheet had a segmented land pattern; use it.
4. **Library footprints can be wrong for the current drawing.** A board-to-board socket's library footprint
   had its pad rows a few tenths of a millimetre inboard of the manufacturer's recommended layout; the tails
   would have overhung the pads. A vendor-named library footprint is still a transcription.
5. **Option letters that look like features.** In one connector part number the letter after the lead
   style was the plating code, not the latch option it resembled; the latch option sits in a different field.
   Read the ordering-code diagram, field by field.
6. **Low-ohm shunts.** A milliohm current-sense resistor on a generic 2512 footprint: the pads covered only
   part of each terminal and the gap was far wider than the maker's land, which changes the effective
   resistance and so the current threshold built on it. Use the maker's land for that resistance range and
   take the Kelvin sense from the inner pad edges.
7. **Pin tables that drop balls.** A 153-ball memory's pin table in the design omitted one of six core
   ground balls; the footprint had the pad, the netlist did not, so the pad floated. `pad_coverage.py`
   finds this class: footprint pads with no symbol pin.
8. **Vendors disagree on SOT-23 pin order, and so do family members in one datasheet.** A supervisor
   family's table had two columns with different pin orders. Confirm the column for the exact part, then
   check the netlist pin by pin.
9. **Datasheets contradict themselves.** A 2025 regulator datasheet's pin table put COMP on a pin its own
   top-view figure marked NC, and left three pins out of the table. Another land-pattern table gave a pad
   spacing that disagreed with its own drawing and clearance rule. Resolve with independent sources (the
   figure, an older revision, the vendor's evaluation board), record the conflict in the register, and
   ask the vendor when the pin carries something that matters (a compensation pin does).
12. **Never put a data line on a stack pin that another unit uses for a safety function.** One board took
   the standard header's radio UART pins for its radio while the shared stack ICD had given the same two pins
   to another unit's fire-enable and re-arm lines. A UART transmitter idles high and would have driven a
   fire-enable input. Check every connector pin against the system ICD, not the header standard's default
   names. Resolve the clash so no safety line shares a pin with anything else. Where the data line must keep
   the header standard's position (so bought boards plug in unmodified), move the safety line, preferably
   off the shared bus to the owning unit's internal connector. *observed, a private design, 2026-11*
11. **Read the manufacturer's use restrictions as well as the grade.** An AEC-Q200 inductor's datasheet
   disclaimer required case-by-case written authorisation, with a cross-waiver, for use in aircraft and
   satellites. Another part's "automotive" grade could not be confirmed from the maker's own pages. For a
   board that flies, record each part's aerospace or space-use clause in the register, and collect the
   authorisations before the flight BOM is frozen. *observed, a private design, 2026-11*
10. **Reference dimensions on land-pattern drawings: centre to centre or edge to edge?** A 4 x 4 mm QFN's
   example board layout gave "(3.7)" across the land rows. Read as the outer land edges, it put the 0.7 mm
   lands' inner ends exactly on the thermal pad's edge, and DRC shorted all 20 lands to the pad. Read as land
   centre to centre, the inner land end met the terminal's inner end on the package outline and left 0.35 mm
   to the pad (measured: found by DRC on a private design). After generating any QFN/DFN footprint, check
   three numbers against the package outline: the land's inner end against the terminal's inner end, the
   land-to-thermal-pad gap (at least 0.2 mm), and the outer land end just past the body.

## Where datasheets come from (and what is not one)

- Distributor "datasheet" links can serve a brochure or a company product overview; one parts site served
  the same 16-page overview for two different part numbers. Check that the document names the part and has
  a package drawing before recording it.
- A sister product's specification in the same JEDEC package (same MO number) can verify the package and
  ball map, but not the part's own electrical or temperature limits. Record it as such.
- IBIS models: a model for the same configuration in a different package is usable for the driver; the pin
  numbers are not.
- Keep the PDFs out of git (they are large and some are not redistributable); the register carries title,
  revision, URL and SHA-256 so anyone can fetch the same file and prove it is the same.

## The register and the gate

`tools/part_register.py` keeps one row per part number: manufacturer, refs, package, footprint, basis,
datasheet title and revision, URL, local file, SHA-256, land-pattern check (match / mismatch / not done /
n/a) and notes with the numbers compared. `gate` fails while any non-passive part is not "match", or a
recorded file is missing or has a different hash. Run it, and `pad_coverage.py`, before a board is sent out.
