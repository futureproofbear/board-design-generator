# Placement

- **The block placer is in the framework** (`bdgen/layout/blocks.py`). On a private design (808 parts,
  60 blocks, both sides) with the same floorplan and blocks as that design's own placer: 3 parts
  outside their block against 4, support part to served pin median 4.8 mm against 6.8 mm, parts over
  10 mm from their pin 182 against 239; 15 s, no pcbnew. *measured, 2026-10*
- **Decoupling under a BGA on the via grid** (`Block.under_bga`). On the same private design the
  framework placed the bottom decoupling of the SoC and three DRAMs with no pad near another net's
  fan-out via site, as the design's own placer does; 45 two-pad parts sit with a pad on a via site of
  their own net. Keeping the sites free costs room: four capacitors did not fit blocks drawn to the BGA
  outlines; 1.5 to 2 mm more per block fixed it. *measured, 2026-10*
- **Keep pads off a via site by the larger of the copper and the hole limit.** Via copper radius plus
  copper clearance (0.225 + 0.10 mm) is not the binding one with a 0.25 mm hole clearance: drill/2 +
  0.25 = 0.35 mm is. With the copper limit only, two capacitors sat exactly 0.35 mm from a via site and
  the fan-out could not place the via; with both limits every ball of the SoC and three DRAMs got its
  dog-bone (651 of 651, against 638 with the design's own placement). *measured, 2026-10*
- **Bottom-side rotation differs between KiCad's file and bdgen.** KiCad flips a footprint left-right
  and keeps its orientation; bdgen mirrors y and negates the angle. Same pads at 0 and 180 degrees, swapped
  at 90 and 270. Convert at every boundary (CSV, another placer's output): bdgen = -KiCad on the bottom.
  Reading a KiCad placement without it made a correct placement look like it blocked 43 via sites.
  *measured with real footprints at every angle, 2026-10*
- **Assign a shared-rail capacitor to a part in its own block.** Balancing rail capacitors over every
  part on the rail sends a capacitor the floorplan put at the regulator to a load across the board, and
  the target and the measure follow it. Restricting the choice to the block's parts (a support block
  counting as part of the block it serves) cut the median distance by a third. *measured, same*
- **Height-limited keep-outs, not special cases.** An area under a card or a shield is a keep-out with
  a maximum height; a low-profile block is a block with one. *observed, same*
- **Block-first.** A floorplan of functional blocks (each with its main part, anchor edge and side),
  reviewed as a picture by a person, then deterministic placement of each block's parts inside its block.
  It gave sensible placements on the first pass where a global optimiser with good metrics did not
  (`RETROSPECTIVE.md`). *measured: one open and one private design, 2026*
- **Inside a block, place support parts next to the pin they serve**: power-stage capacitors and inductors
  first, then decoupling (smallest value nearest), then pull-ups and terminations, then test points.
  Target = the free position nearest the IC pin on the same net (ground ignored). *measured, a private
  design, 2026-10*
- **Decoupling of a BGA goes on the bottom under the BGA**, in the via field; give the bottom block the BGA's
  outline. Shared decoupling blocks under two adjacent parts (two DRAMs) work. *measured, same*
- **Report each block's fill and overflow; an overflowing block is a floorplan finding, not a placer
  failure.** Parts that do not fit go to the nearest free area outside every block and are listed.
- **Iterate the floorplan, not the placer.** Most placement improvements came from moving or resizing
  blocks (and keepouts for routing corridors) and re-running the placement, which takes seconds.
- **Height classes matter for stacked boards**: record part heights and check them against the keep-in
  height per side.
