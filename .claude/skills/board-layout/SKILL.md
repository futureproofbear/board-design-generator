---
name: board-layout
description: The end-to-end sequence for placing and routing any board with bdgen until it passes the fab checks and reads as drawn by a person, with the tools for each step and the traps that make a clean check meaningless. Use at the start of placement or routing work on any board, before re-placing or re-routing part of a board, and before calling a layout finished.
---

# Board layout, from placed netlist to a fab-ready board that looks drawn by hand

This skill puts the other layout skills in order. Detail lives in `pcb-place-route` (block-first placement,
routing flow), `placement-practice` (what good placement means and what bdgen can express), `pcb-emit` and
`design-check` (DRC done properly), and the knowledge files named below. Learned on a private 6-layer power
prototype, 2026-12. Its first layout passed every check, yet:

- it read as machine output;
- it had a mounting hole in a power pour;
- a clean-up tool had removed locked copper.

Every step below exists because one of these happened.

A layout is finished when all of these hold:

1. **Fab checks:** DRC at all severities with 0 errors and 0 unconnected, against the fab's own rule file
   beside the board. Schematic parity is 0. `bdgen.verify.verify_board` reports no failures and no
   fabrication-blocking or cosmetic warnings.
2. **Locked copper:** every change to it is one you meant, and is listed.
3. **Routing metrics:** `tools/route_metrics.py` shows 0 jogs, 0 odd angles, 0 acute and 0 unmitred corners on
   the copper you own.
4. **A person's look:** you looked at plots of every copper layer and a 3D render, and the placement and routes
   read as drawn by a person.

## 0. Set up so every number means something

- **Rule files.** Put the board's `.kicad_pro` and the fab's `.kicad_dru` (`references/`) beside every board
  file, including scratch copies; the project's silk clearance should be 0.15 mm, not 0. KiCad checks a board
  without its project file against its own defaults, and saving such a board writes those defaults into the
  output's project file.
  - bdgen's board-writing tools refuse an input without its `.kicad_pro` (`tidy_routes.py`), or carry the
    input's files across (`_boardgeo.save`).
  - Your own scripts must do the same.
- **Locked copper.** Take a census of the locked copper (`uuid net start end` per item) before the first edit.
  On a prototype the locked copper is usually a copy of a flight cell: what is measured on the bench must be the
  flight geometry.
- **Which parts are fixed comes from the design brief, not from a script.** A part tied to locked copper by a
  track looks fixed. A power-stage part joined only by pours looks free, and is not.
- **Schematic parity first.** A part you add goes into the design and the drawing at the end of its block, so
  no designator moves.
- **Every footprint has its reference.** An emitter can drop one and leave `REF**` (a TPS12111 on a 2026-12
  prototype): parity then reports one difference that looks like a schematic fault. Restore the reference from the
  netlist before anything else.

## 1. Placement (`pcb-place-route`, `placement-practice`, `knowledge/placement.md`)

1. **Edges first:**
   - terminals along the power flow, input and output on opposite edges;
   - signal connectors together on one edge;
   - then the fixed cells, then the mounting holes.
2. **Functional groups, each beside what it serves.** Bulk capacitors go at the terminal they serve, and filter
   capacitors at the pin, on its side.
3. **Test points:**
   - grouped by test phase;
   - reachable from the top;
   - each beside what it measures;
   - a ground pad within 2-2.5 mm of every fast switching node.
4. **Rows:** same orientation and pitch in a row of like parts.
5. **Mounting holes:** a copper keep-out on all layers round every hole (`tools/hole_keepout.py`, 3.2 mm radius
   for M3), with spots found by `tools/hole_spot.py`. A spot clear of tracks can still sit in a pour.
6. **Size:** cut the margins the placement does not need (move parts in with spots from `tools/clear_spot.py`).
   Price follows the bounding rectangle, but on multilayer boards most of it is fixed, so a 40 % smaller board
   costs much less than 40 % less.
7. **Check by eye:** render it and look before routing. A part alone in an empty area needs a reason.

## 2. Routing (`pcb-place-route`, `knowledge/routing_flow.md`, `knowledge/routing_practice.md`)

1. **Order:**
   1. power and high current: pours, and widths for the current each track really carries;
   2. Kelvin and other sensitive pairs, as pairs on one layer at a fixed pitch;
   3. feedback and compensation nodes, short and away from switch nodes;
   4. the remaining signals, longest first;
   5. the ground and supply pads of SMD parts, each with its own stub and via to the plane
      (`tools/stitch_pads.py`). Routers treat a plane under a pad as joined.
2. **Style:**
   - a direction per signal layer, so related signals run in parallel bundles;
   - the top layer for short runs only;
   - 0/45/90 degrees only, every corner mitred;
   - no piece under 0.25 mm between bends;
   - as few vias as the net needs, and never a via pair to hop one track in open space;
   - one width per net class;
   - more than the minimum clearance where there is room.
3. **Automation:**
   - Route net by net at the net-class width, with the clearance halo wide first and the fab minimum second.
   - pcb-router (observed, 2026-12): it reads net classes from the project's net-class *patterns* only, so a
     class assigned per net elsewhere routes at the default width; and it runs signal tracks through power pours
     on signal layers. Rip gate-drive and control tracks that cross a high-current pour and re-route them outside
     a moat of about 1.2 mm.
   - Refill the zones before every net.
   - A net that fails is boxed in by nets routed before it: rip those, route it first, route them again.
   - Where a dense cell's escapes are tighter than the router can reproduce at the fab rules, keep the proven
     routes (`tools/copy_net_copper.py`) and restore them before anything else.

## 3. Clean-up, with a DRC and the locked census after every step

1. `tools/tidy_routes.py IN OUT --cl <pad-to-track rule + 0.01> --hole-cl <hole rule + margin> --slack 0.6`,
   repeated until it removes no vertices.
   - It splits tracks at mid-segment T-junctions and never moves or removes locked copper. Both were measured
     failures before 2026-12-12.
   - At the default `--cl` it pulls tracks into the fab's pad rule.
2. `tools/redraw45.py IN OUT --pylib DIR`, repeated until it re-draws nothing. It re-draws what is left as 1-3
   runs with 45-degree turns and legs of 0.3 mm or more, clearance-checked.
   - Then `tools/angle_fix.py` (moves unlocked vias and joints up to 0.35 mm, slides pad ends inside the pad,
     mitres right angles, collapses jogs) and `tools/octi_reroute.py` (re-routes a chain still bad as a 0/45/90
     A* path with legs of 0.25 mm or more, or short windows of it when the whole chain does not fit).
   - `tools/tidy_pipeline.sh BOARD [WORKDIR]` runs the tidy once and three rounds of redraw45, angle_fix and
     octi_reroute, printing the unconnected count, the DRC errors and the route metrics after every step. On two
     prototype boards it took the human-drawn metrics to 0.
   - **Every tidy pass can open a near-T junction** (a track that ends close to, but not exactly on, another
     track of its net). Run DRC with unconnected items after each pass, not only at the end; if the count rises,
     take the board from the step before for that net.
   - **On a dense or analysed board, put a guard in front of the apply step** (`knowledge/routing_practice.md`,
     "Guards a route tidier needs"): per edit group, refuse a connectivity change, longer or narrower power copper,
     copper into another net's pour, a sharper corner or new U-turn, a redrawn stub, a via near a board-level mask
     opening; then re-run the DC-drop and current checks of the rails touched, also after a single stub deletion
     on a power net.
   - **Dead-end clean-up:** delete a one-layer via with its stub back to the first joint, and re-run
     `route_audit.py`; its dangling-end test now joins by the round end, as KiCad does
     (`knowledge/routing_practice.md`). Read a bottom-side asymmetric part's pads back from the board before
     routing to it (`knowledge/placement.md`).
   - **Fine-pitch pair exits:** start one line's exit at 45 degrees inside its pad, or KiCad measures the two
     parallel exits as a coupled section with a wide gap.
   - **GND stitching** at a pitch under λ/20 of the highest frequency of concern (`knowledge/routing_practice.md`).
3. **Dead ends.** A dangling report is copper going nowhere. A locked piece that dangles after a re-route is
   usually a branch of the copied cell whose continuation you moved. Remove it explicitly, list it, and check
   that the next segment does not dangle in turn.
4. **Designators** re-placed, clear of pads and each other on their own side. Designators that fit nowhere stay
   on the Fab layer and are listed.
5. **Route metrics** (`tools/route_metrics.py`). What the scripts cannot clear, typically 20 or so places,
   mostly pad exits off the router's grid, is finished by hand in KiCad's interactive router.

## 4. Check, by tool and by eye

- **Tools:** DRC at all severities with parity, under each candidate fab's rule file; `verify_board`; the
  locked census.
- **Eyes:** a copper-layer plot (`kicad-cli pcb export svg --mode-single --layers ...`) and a 3D render
  (`kicad-cli pcb render`). The pour under a screw head, lone via pairs and scattered parts were all found this
  way, with every check passing.
- **Practice, not only rules:** compare the layout with its brief and with common practice. Check:
  - current against width;
  - hot loop and gate loops;
  - switch-node area and what runs near it;
  - Kelvin pairs;
  - decoupling distance to the pin;
  - ground fill under the power stage;
  - high-current pads joined to their pour solid, not by thermal spokes: a bus ground return on 0.35 mm spokes
    carried about 3 A of its 15 A (2026-12 prototype);
  - test-point access.

  Check what each measure counts before trusting a zero: a probe that matches nothing reports a clean result.

## 5. Hand-over

State:

- the rule files and severities every number was measured with;
- the locked-copper changes, with coordinates for whoever owns the copied cell;
- the route metrics and the places left for hand finishing;
- the hidden designators;
- what the board house must confirm (relaxed rules, via-in-pad filling).

## 6. After layout

- **Simulations and analyses on the copper** (stage 7): the `post-layout-analysis` skill. It chooses the items
  that apply: power-stage parasitics and the switching edge for every converter, thermal, copper current,
  switch-node coupling, and signal and power integrity only where there are fast edges.
- **The order to a board house** (stage 8): the `fab-release` skill, with `tools/fab_ready.py` and
  `tools/fab_outputs.py`. It covers fiducials, orderable part numbers, the vendor's file formats, what the quote
  must confirm, and the export check.

## Tools named here

| tool | what it does |
|---|---|
| `tools/tidy_routes.py` | string-pull, mitre, merge; splits mid-segment tees; never touches locked copper |
| `tools/redraw45.py` | re-draws what the tidy leaves as 45-degree runs (shapely) |
| `tools/route_metrics.py` | jogs, odd angles, acute and unmitred corners, mitre legs counted apart |
| `tools/angle_fix.py` | moves vias and joints, slides pad ends, mitres right angles, collapses jogs (shapely) |
| `tools/octi_reroute.py` | re-routes bad chains, or short windows of them, as 0/45/90 paths (shapely, numpy) |
| `tools/tidy_pipeline.sh` | tidy, then rounds of redraw45, angle_fix, octi_reroute, with opens and metrics per step |
| `tools/stitch_pads.py` | stub and via to the plane for SMD pads on plane nets (shapely) |
| `tools/copy_net_copper.py` | keep a net's proven route from another version of the board |
| `tools/clear_spot.py` | clear spots for a via or a moved footprint (shapely) |
| `tools/hole_spot.py`, `tools/hole_keepout.py` | mounting-hole spots, copper keep-outs round the holes |

The tools marked shapely need it inside KiCad's Python: `--pylib DIR` or `BDGEN_PYLIB`, see
`tools/_boardgeo.py`.
