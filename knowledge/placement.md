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
- **A line's protection parts go at the connector pins, in a room along the pin field.** ESD, filters and
  terminations of a connector were placed in a room beside the connector instead of along its pins; they
  ended 17-27 mm from their pins, on both sides of it, with the transceivers in a third place, and the
  differential pairs through them could not be routed. A narrow room right along the pin field (the side
  facing the transceivers, on the other side of the board from the connector body) put each within a few
  mm of its pins. Count the room: ten SOT-23 need about 35 mm of strip, more than the pins of one 25-way
  connector span. *measured, a private design, 2026-10*
- **A through-hole part closes only its holes on the other side, not its courtyard.** Marking the whole
  courtyard of a through-hole connector on the other side left no room under it for the line ESD; the body
  is on one side and the other side between the pins is usable. *measured, same*
- **Swap identical parts afterwards (`swap_twins`).** Parts placed one by one, each nearest its target, take
  each other's spots: ten identical ESD parts along a connector ended under the wrong pins. Exchanging
  identical parts (same footprint, block and side) when that brings both nearer their connector pins fixes
  it without changing what is occupied. Limit it to parts on lines to a connector: applied to every
  identical part it traded each part's own target (the pin it serves) away, and slightly worsened the
  board-wide support-part distances; never under a BGA, where a pad may sit on a via site of its own net.
  *measured, same*
- **A room moved or resized ripples through the rest of the placement.** Parts of other blocks move with
  it (placement order, freed space); after a placement change, carry routed copper over only where the
  parts stayed (`transplant`-style: keep the old copper of parts that did not move, the new fan-out of the
  ones that did) and pin the parts of finished routes to their old places. *measured, same*
- **Series parts in a signal path go right after the IC, whatever the block's order.** AC coupling capacitors of
  a SerDes link sat between two ICs, had no owner, aimed at their block's centre and, in the largest-first
  order, were placed 156th; they ended 20 mm from the PHY's pins at the far end of the block. A two-terminal
  part with both ends on signal nets now aims at the block main part's pin on a net they share and is placed
  before everything but the actives, in every order. *measured, a private design, 2026-10*
- **The two series parts of a differential pair go together.** Aimed each at its own pin, the AC capacitors of
  a SerDes link ended 11 mm apart once the IC's surroundings had filled up (decoupling, the ring kept free
  around the IC), and the pair router could not leave them as a pair. The second of the two now aims at the
  first, placed right after it: 1.2 mm apart. *measured, a private design, 2026-10*
- **Give the main part a point when the floorplan decides where it goes.** A block's compass anchors put an
  Ethernet PHY at the north end of its block, under a buck regulator's QFN on the other side; both escaped
  through the same through-via sites (1 free site for 32 pins, measured on the routed board). An (x, y) anchor
  in the gap between the other side's ICs gave the PHY 28 sites and the regulator 25. Check the other side
  before choosing a block's anchor: fine-pitch ICs back to back share one via field. *measured, same*
- **Keep an escape band around a fine-pitch IC (`escape_ring_mm`, per block or per plan).** Placed each at
  the pin it serves, a QFN's decoupling and strap parts took every via site beside its pad rows; the PHY's pairs
  found no via. A band of 0.6 mm around the courtyard, free of every other part on its side, gave its pairs their
  vias. Set it per block: board-wide it pushed 45 parts out of their blocks. *measured, a private design, 2026-10*
- **The other side's pads block through vias whatever their pitch.** A QFN placed under a 1.27 mm SOIC on the
  other side lost the via sites under the SOIC's pin row and the tracks leaving it; "no fine-pitch IC back to
  back" is not enough. Score a main IC's position by the via sites left beside its pins, on the real board.
  *measured, same*
- **Give passives on long single-ended nets a via site per pin.** A row of 0402 pull-downs at 1.2 mm pitch on
  the bottom, between a connector and a logic part, left four of six pins with no via site within 1.2 mm, and
  their nets (a bundle to a connector 40 mm away) stayed open. A pull-up or pull-down may sit anywhere on its
  net: put it where the net has room to escape. *measured, a private design, 2026-11*
- **Setting parts go at their IC's pin.** Current-limit, timer, threshold and feedback-divider resistors
  placed 10 to 15 mm from their pins, in a group of their own, became most of the open connections of a
  dense power area on a private design: each cost a bus rerouted or a part moved or flipped. A setting part
  belongs to its IC's block, next to the pin it sets. *measured, 2026-11*
- **Nothing on the other side under an exposed pad or a large pad.** The pad's copper takes every via site
  at the pins below it, so a part placed there can only route on its own layer. Two resistors under a
  regulator's exposed pad and a large ground pad had to move. Treat the area under such a pad, on the
  other side, as closed to parts with signal pins. *measured, a private design, 2026-11*
- **Adding signals to a routed design: freeze the pin assignments that exist.** When a pin assigner runs
  again for a few new signals, give it the as-built pin map as fixed assignments and only the free pins as
  choices. Run from scratch, every later signal shifts by one pin and the routed board no longer matches
  the schematic. *measured, a private design, 2026-11*
- **Adding parts to a routed board: search spots with the real footprint.** Load the library footprint
  (not a box of its size) and test each spot: pads clear of other parts' pads, vias and holes; courtyard
  clear of other courtyards on its side; no through-hole or NPTH pad inside the courtyard; inside the edge
  and clear of mounting holes. Tracks under the new pads may be displaced and routed again, vias and pads
  may not. `tools/place_new.py` does this, then `tools/sync_netlist.py` carries the netlist over without
  losing copper. *measured, a private design, 2026-11*
- **One new BOM line per new part.** When parts are added late, give each new part its own BOM line (or a
  new reference range) instead of merging it into an existing line: ordered take-lists and pick-and-place
  files keyed by line then keep every existing reference in its place. *observed, 2026-11*
- **A mixed-rail open-drain line needs one driver per supply domain.** A line pulled low by circuits on two
  rails that can be powered separately needs a driver on each rail with Ioff (partial power-down)
  protection, so that neither side can assert the line, or load it, while it is unpowered. One driver
  powered from one rail holds the line low or leaks through its input clamps when that rail is off.
  *reference: logic vendors' Ioff notes; observed in a review, 2026-11*
- **On a through-via-only board every via costs a site on every layer.** On a private 14-layer board the
  last open connections were sealed at their ends by via-site shortage, while the fields between were only
  about 35% full. Reserve a via site per signal pin of every dense part at placement time, and keep a
  part's other-side neighbours off its pads, so an in-pad or dog-bone via stays possible. *measured, a
  private design, 2026-12*
