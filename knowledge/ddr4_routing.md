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

## Checks KiCad does not do

Per net: complete or not, layers used, extra vias, length from the controller to each DRAM, fly-by order,
layer-next-to-split, outer-layer use. Write them as a script next to the board and run it after every
routing step.
