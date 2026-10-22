# Placement

- **The block placer is in the framework** (`bdgen/layout/blocks.py`). On a private design (808 parts,
  60 blocks, both sides) with the same floorplan and blocks as that design's own placer: 3 parts
  outside their block against 4, support part to served pin median 4.8 mm against 6.8 mm, parts over
  10 mm from their pin 182 against 239; 15 s, no pcbnew. *measured, 2026-10*
- **Decoupling under a BGA on the via grid** (`Block.under_bga`). On the same private design the
  framework placed the bottom decoupling of the SoC and three DRAMs with no pad near another net's
  fan-out via site, against 43 blocking parts in the design's own placement; 45 two-pad parts sit with a
  pad on a via site of their own net. Keeping the sites free costs room: four capacitors no longer fit
  their blocks, which says the blocks are too small, not that the rule is wrong. *measured, 2026-10*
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
