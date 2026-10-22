# Placement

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
