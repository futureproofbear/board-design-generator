<!-- doc: title="Placement" status=draft date=2026-12-01 owner=futureproofbear -->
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
  *measured with real footprints at every angle, 2026-10* An asymmetric part breaks a hand model: a 3-pin
  SOT-323 flipped to the bottom at 180 degrees in KiCad had its pin 3 on the opposite side from a model that
  mirrors x. Place the part, read its pads back from the board, and route from those. *observed, KiCad 10,
  a private design, 2026-12*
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
- **Budget the edge length before placing, when connectors must sit on the edge.** Add up the connector
  lengths per edge (body, jackscrew or latch flanges, clearance) and compare with each edge's length between
  the mounting-hole keep-outs. On a 96 x 90 mm stack board the harness set took 60 of 72, 67 of 69.5 and 71 of
  79 mm on three edges, and a stack connector that had been put along one of those edges had to move inward.
  The edge, not the area, decided where things went.
  *measured, a private design, 2026-11*
- **A feasibility floorplan must close the other side under every BGA, or area density will say "fits" when
  it does not.** A block-level study by block area against board area per side put six 16 x 20 mm BGA drives, a
  standoff-mounted M.2 card, a SoC and three DRAMs on one 96 x 90 mm board at about 69 % / 57 % density and
  called it a fit. With each BGA's ball field closed on the other side to everything but its own decoupling, a
  clamshell partner on the same bus or a card standing above the board, four of the six drives had no site; even
  without the card, two had none. Parts on independent links (one PCIe link per drive) cannot clamshell, so they
  cost their area on both sides. From the first sketch: draw each BGA's ball field as a keep-out on the other
  side, let only same-bus parts back to back (mirrored pin-out), and use the bottom under a standoff-mounted card
  (free, since the card stands above the top) for bottom BGAs. *observed (block-level study, not routed), a
  private design, 2026-12*
- **Placeholder connectors understate area; do not count real parts as relief.** Screw-locked fine-pitch
  connectors are no smaller than 2.54 mm headers. The flanges and the horizontal body depth (6-9 mm) cancel the
  finer pitch. Replacing 2.54 mm placeholders with the chosen parts added 500 mm² of top courtyard and
  345 mm² of pins and screw heads on the other side. Use the vendor drawing's body, flange and pin rows from the
  start. *measured, same*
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

## Floorplan scripts (lessons from a dense power board, 2026-11)

- **Break every "most common" tie by name.** Test points sent to "the block they share most nets with"
  used `Counter.most_common`; ties fell to set order, which changes between Python processes (hash
  randomisation), so one floorplan placed in one run and failed in the next ("no box for ..."). Break ties
  deterministically, and only consider blocks that have parts to place (a block of fixed parts has no box).
  *measured, a private design, 2026-11*
- **A sliced zone box can be thinner than its largest part.** Cutting a 26 mm-wide zone in proportion to
  area gave a 3.3 mm strip to a small block holding a SOT-23 (about 3.5 mm courtyard): that part was left
  unplaced. Compare each box's smaller side with the block's largest courtyard, and nest small blocks so
  they are cut the other way. *measured, same*
- **Before calling a support part "far from its pin", check which block it was drawn in.** The worst
  distances on a power board (up to 93 mm) were ADC input filters drawn in the block of the signal source;
  the placer put them with the source. Reassigning support parts that sit on an ADC pin net, with no active
  part of their own block on it, to the ADC's block took the source blocks' 90th percentile from 54-71 mm to
  24-30 mm. Fix the grouping before tuning the placement. *measured, same*
- **Keep redundant halves apart by connectivity, then by floorplan.** To separate two bus segments (and the
  two converters of each 1+1 rail, fed from different segments), split each block into "A", "B" and
  "shared" by following its signal nets out from seed nets (each segment's power and logic rails), then
  give the halves different zones. Courtyard pairs closer than 1 mm between the segments fell from 24 to 3
  and from 14 to 2 on two boards. Name-based classification did not work: `_A`/`_B` in net names meant
  channel letters as often as segments. *measured, same*
- **A clamp sits by its connector only in a block of its own.** Moving input TVS diodes into the shared
  connector block left them 20-50 mm from their connectors (the placer stacked all connectors, then all
  clamps); one block per connector holding the connector and its clamps put each clamp beside it.
  2.54 mm placeholder headers dominate such blocks (a 1x7 header courtyard is about 19 mm long): arrange
  the inlets 2 x 2 rather than in one column. *measured, same*
- **Repeat identical channels with `copy_of`, not by hoping the placer does it.** Placed block by block, four
  identical converter channels came out with parts a median 7 mm apart from one channel to the next (up to
  18 mm). Declaring the copies (`Block.copy_of`, or `copy_of:` in a plan) puts each matched part at its
  template partner's place, shifted by the offset between the boxes: 74 of 74 parts identical in the copies
  that had room, 71-72 of 73 on another board. Parts are matched by connectivity (`match_copy`), so channel
  names need not follow a pattern; parts with no partner, or whose spot is taken (a mounting hole near one
  channel only), are placed as usual and listed in the report. Two conditions: the boxes must be the same
  size, so give the members of a group equal shares of their zone; and when a channel has parts on both
  sides, the top and bottom zones must have the same pitch, or each copy is shifted by the difference
  (0.73 mm per channel on a board whose bottom zone was 3 mm shorter). *measured, a private design, 2026-11*
- **Density above the limit does not become routable by rearranging.** Moving zones, splitting blocks and
  rebalancing sides changed a 72 % side by less than one point; only taking area off the board does
  (fewer or smaller parts, connectors to the real part, blocks to another board). Decide the area budget
  before floorplan work. *measured, same*

- **Support parts far from their pins on a dense board are a density symptom, not a placer defect.** The same block
  placer put the median resistor or capacitor 2.4-2.7 mm from the pin it serves on a board at 38 / 20 % per side and
  about 11 mm on two boards at 66-69 %, where blocks are packed to 56-87 % of their boxes: the spots at the pins are
  gone before the small parts are placed. `swap_supports` (identical footprints, same side, within 30 mm, kept only
  when the summed cost of every part it affects falls, so it ends) cut the summed connection length 37 % and the
  spanning-tree wiring 9 %; capacitors before other passives moved the median from 11.0 to 10.5 mm. Neither brings
  decoupling to the pin: lower the density. *measured, a private design, 2026-11*
- **A swap pass must count every part whose cost the swap changes.** Pairwise costs (the two swapped parts only)
  are not monotone when a part's cost is measured to other movable parts, and the loop cycled for 7 hours. Summing
  over the two parts and the other parts on their small nets makes the total fall with every kept swap.
  *measured, same*
- **Keep the other side clear under a fine-pitch controller, and check the keep-out really held.** One MPPT channel
  (a 0.5 mm-pitch QFN controller, its passives on the bottom under it), routed alone with via-in-pad: 17 open with
  the bottom under the QFN full, 24 with its passives moved to the top beside it (the top ran out of room, 62.8 to
  67.2 %), **7 open and no conflicts** with an 8 x 9 mm bottom keep-out under the QFN and nothing else changed.
  The first keep-out run still had 1-10 parts in each box: the block placer opened a part's own block box for
  overflow placement and that erased the keep-outs inside it, and a keep-out of height 0 let through every part of
  unknown height (read as 0.0). Both fixed in `layout/blocks.py` with tests that fail on the old code. After
  declaring a keep-out, list the parts whose centre lies in it. *measured, a private design, 2026-11*
- **A swap pass inherits illegal positions.** Exchanging identical parts keeps occupancy, so it keeps legality only
  if every starting position was legal: three 0402s were swapped into a keep-out that one illegally placed 0402
  already sat in. *measured, same*
- **Place a switching power stage by hand; the placer cannot express the hot loop.** For a GaN buck the placer put
  the two half-bridge FETs 10.8 mm apart, the input capacitors 7-15 mm from them and the output ideal-diode FET
  between the controller and the half-bridge: every net connected, nothing buildable. A hand-placed cell (FETs side
  by side, input caps bridging the drain and source pours, gate drive under 2.5 mm, inductor, sense resistor and
  output caps in the current's direction) fixed by reference and repeated for the copies of the channel, with the
  placer filling in the small parts round it. Keep small parts out of the switch-node pour (a keep-out): one cut the
  pour in two, and its ground pad could not reach the plane. *measured, a private design, 2026-11*
- **Fix the controller's own decoupling and timing parts at its pins.** Left to the placer on a crowded board, the
  boost capacitor ended 8.5 mm away and the VIN bypass 10 mm away, on the other side. *measured, same*
- **A pour beside a fine-pitch package must leave an escape band.** A supply pour 0.5 mm from a QFN's pin row left
  that row no via site (0.6 mm vias do not fit between 0.5 mm-pitch pins); pulling the pour back 1 mm gave it one.
  *measured, same*

### A hand-placed cell must take every part that serves its ICs' pins

An ideal-diode controller's charge-pump capacitor was left out of a hand-placed power cell. The placer
put it 28 mm away, beside the controller, and the routing then failed on that one net after every other
connection had closed. Its nets are a two-pin signal net and the channel output, which the placer
weights like any other net, so nothing pulled it back. Before routing a cell, list every two- or three-pin
part with a pin on a net that also reaches a fixed cell IC, and check that each one is in the cell or
deliberately left to the placer. Finding this by routing cost a full routing run.

- **On a through-via-only board every via costs a site on every layer.** On a private 14-layer board the
  last open connections were sealed at their ends by via-site shortage, while the fields between were only
  about 35% full. Reserve a via site per signal pin of every dense part at placement time, and keep a
  part's other-side neighbours off its pads, so an in-pad or dog-bone via stays possible. *measured, a
  private design, 2026-12*

## Support and bench parts by function (a private 6-layer power prototype, 2026-12)

- **Each group beside what it serves.** The bench parts had been placed where room was: pull-ups 20 mm from their
  header, a local regulator by the input terminal, test points in empty areas. Moved into groups (the pull-up row
  above its header, the regulator between the amplifier it feeds and the DAQ header, each test point beside the
  connector or block it measures), the routes shortened by themselves: 529 to 480 track pieces, every net
  routed. *measured*
- **Bulk capacitors at the terminal they serve.** The output bulk capacitor sat by the input terminal; the design
  notes put it at the output terminal for the bench leads. *observed*
- **A filter capacitor at the pin, on the pin's side.** A 1 nF filter on a comparator input sat 4 mm away on the
  other side: it filtered the trace, not the pin. Moved to 0.46 mm on the same side. *measured*
- **A ground pad 2-2.5 mm from every fast switching node's test pad** (tip-and-barrel adapter or ground spring);
  the nearest ground loop had been 5.2 mm away, too far for either. *measured*
- **Mounting holes need a copper keep-out, not only a placement keep-out.** A hole spot checked against pads,
  tracks and courtyards still sat in the solar-input pour, under the screw head; found only on the copper plot.
  `tools/hole_keepout.py` (3.2 mm radius for M3, all layers). *observed*
- **Which parts are fixed comes from the brief.** On a board with a copied, locked cell, "tied to locked copper"
  classified pour-joined power parts as free and bench parts with locked stitching vias as fixed. *measured*
- **Cutting the outline.** 96 x 90 to 86 x 60 mm (40 % less area) by moving the outliers in; on a 6-layer board
  with ENIG and filled vias most of the price is fixed, so the saving is well under 40 %. *observed*
