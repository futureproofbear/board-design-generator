<!-- doc: title="DDR4 routing" status=draft date=2026-12-01 owner=futureproofbear -->
# DDR4 routing

## Placement decides most of it

- **Place the DRAMs in fly-by order and number them in that order.** The address/command/clock bus visits
  them in sequence and ends at the VTT terminations; a reference order matching the route makes every
  report and review easier. *observed, a private design, 2026-10*
- **The first DRAM close to the controller, with a routing gap in between.** A 2 mm gap between the SoC
  and the first DRAM was the smallest that let the fly-by leave both BGAs; less and the fan-out vias of
  the two parts compete for the same channels. *measured, a private design, 2026-10*
- **Clamshell (DRAMs on both sides) needs address mirroring** (JEDEC pairs swapped on the second side, and
  controller support for it). Without mirroring, an offset clamshell ran out of via sites. Check the
  controller before planning it. *measured, a private design, 2026-10*

## Plan layers before routing

- **One layer per byte lane** (DQ, DM, DQS of a lane on the same layer, same via count), and **at most
  two inner layers per address/command net**. No DDR on the outer layers; no DDR on a layer next to a split
  plane between controller and memory. *reference: vendor DDR4 layout guides (Microchip MCUG, AMD UG863)*
- **Plan the bus as bundles before routing it.** Project each net's two ends across the bus, give each
  layer the longest set of nets that keep their order (longest increasing subsequence), and give the rest
  a layer change. Nets on one layer that must cross cannot be routed, whatever the router. *measured,
  a private design, 2026-10: planning first took a stuck hop set to completion*
- **Inside a 0.8 mm BGA, one trace per ball row per layer** fits between the dog-bone via rows. A route
  that leaves its row takes another net's channel: count channels per row before assigning layers.
  *measured, a private design, 2026-10*
- **DQ bit swap within a byte lane** (bit 0 straight) shortens and uncrosses the lane; vendors allow it for
  most controllers; confirm with the controller vendor and record it in the schematic. *reference + measured*

## Order of work, as measured on a second board

- **Couple the DQS and CK pairs right after the fan-out, before any other escape or routing.** Routed after
  the byte lanes, or even after the generic BGA escape stubs, a pair finds its way out of the controller
  taken ("no escape", "no centre line"); routed on the fan-out board alone, all five DQS pairs and the clock
  coupled on their lane layers with P/N within 0.15 mm (the clock 0.35 mm at the second DRAM). The price:
  the single-ended bits around them spread over more layers. *measured, a private design, 2026-10*
- **Tell the router about the reference plane split.** A grid router that does not know where the power
  islands under its layer end will cross the split freely; close a band (0.3 mm each side) along every
  boundary between two different plane nets to tracks on the layer next to it, and leave vias free. With
  it: 0 crossings and no loss of completion. A checker that samples the plane fill must ignore points with
  no copper (via clearance holes), or every track between BGA vias reads as crossing. *measured, same*
- **When every routing order and the negotiation level off, the limit is channels inside the BGA fields,
  not room between the parts.** With 0.45/0.20 mm dog-bone vias a 0.8 mm field has one 0.10 mm channel per
  row and layer (0.35 mm gap); widening the gaps between the DRAMs or between controller and DRAM changed
  which nets stayed open, not how many (81 of 92 each time). Through-hole via-in-pad does not help the
  inner layers: the via lattice is the same, only shifted. Small vias do: 0.30/0.15 mm with 0.15 mm hole
  clearance (a laser / HDI process) leave 0.50 mm, two channels. Under the three DRAMs: 81 -> 85 of 92;
  under the controller as well: 87, and 88 with a relaxed-layer finish (open hops 21 -> 5), all DQS and
  CK pairs still coupled. The hole clearance matters as much as the drill: at 0.25 mm the small via keeps
  copper 0.325 mm from its centre and the second channel is gone. *measured, a private design, 2026-10*
- **A projection-based bus planner assumes a straight bus.** Where the bus turns a corner (a DRAM beside
  the controller, the others below it), the order across the bus is not the same at both ends and the
  plan routes worse than a plain maze router. *measured, same: 69 against 84 of 92 nets*

## Order of work

1. DRAM-to-DRAM hops first (they are short and fixed by the ball rows), then controller-to-first-DRAM,
   then terminations. Routing controller-to-DRAM first used the channels the DRAM hops needed.
   *measured, a private design, 2026-10*
2. CK pair first of the address/command group, as a coupled pair; it sets the length target.
3. Length tuning last, and only where the skew check says so.

## Routing style the reviewer accepts

- **Shortest routes; move a neighbour only when a connection has no way through at all**, then by the
  smallest step that frees it. A router that detours freely or reshapes everything fails review.
  *observed: a person reviewing scripted routes, a private design, 2026-10*
- **No length-matching bumps on the way.** Match by choosing the route; meander only at the tuning step,
  in one place. *observed, same*
- **Respect space a person has cleared.** When the person opens a corridor on a layer for a net, route it
  there on that layer. *observed, same*

## VTT termination and its regulator

- **Put VTT on a wide island at the end of the fly-by**, under or beside the termination resistors, with
  about one 0.1 µF per four resistors among them. *reference: NXP AN5097, AMD UG863, Intel Agilex 5 EMIF
  guide*
- **Check that every VTT pad is on one island.** Fly-by tracks on the same outer layer cut a surface VTT
  pour into pieces. Each piece needs its own tie (a via into an inner VTT plane), or the resistors on it
  terminate nothing. The open count shows such a piece as one open among many; list the islands of the
  VTT net and the pads on each. On a private design, two termination resistors were fenced in by their
  own bus tracks and one VTT via beside them closed it. *measured, a private design, 2026-11*
- **Tie the VTT regulator's pins by their role**, not just to the right net:
  - its power input to the VDDQ plane on its own path, not through the track to the VDDQ reference pin.
    Load current on the reference track shifts VTT;
  - its bias supply (about 1 mA) by a thin track; on a plane layer it can split another supply's pour, so
    put it on a signal layer;
  - its output to the VTT island by a short, wide loop. The load is the terminations' current (about 8 mA
    each), so a few tenths of a millimetre is enough.
  *measured, a private design, 2026-11*
- **Keep the regulator's vias off the transceiver side.** A via next to a high-speed pair cuts the pair's
  reference plane with its anti-pads (and may break a separation rule between the pair and DDR4 copper).
  Route the tie round the other side, even if it is longer. *observed, same*

## Checks KiCad does not do

Per net: complete or not, layers used, extra vias, length from the controller to each DRAM, fly-by order,
layer-next-to-split, outer-layer use. Write them as a script next to the board and run it after every
routing step.
