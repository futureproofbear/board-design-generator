<!-- doc: title="Routing practice: where signals run, what a finished route looks like, how to tidy it" status=draft date=2026-12-01 owner=futureproofbear -->
# Routing practice: where signals run, what a finished route looks like, how to tidy it

Rules for every net once the board is routed, and the scripted clean-up that gets an autorouted or
maze-routed board there. Learned on a private dense multilayer board with a fine-pitch BGA, 2026-11.
The checks are `tools/route_audit.py`, `tools/overlap_joints.py`, `tools/pair_together.py`,
`tools/prune_loops.py --list` and KiCad's DRC.

## Rules for all nets

- **Outer layers carry pads, fan-out and short links only.** A pad to its via (fan-out, up to about 2 mm)
  and links between neighbouring parts (up to about 5 mm) stay on the outer layers; longer signal runs go
  on inner layers between ground planes. Exceptions: power, ground, termination rails, and documented hops
  of a matched bus to terminations on the other side. Why: an inner track between two planes is a stripline
  (the field is contained, the impedance steady, crosstalk lower, it radiates and picks up less); a
  microstrip on the outside is not. The outer layers are needed for parts, decoupling ties and rework, and
  outer copper is exposed to handling and ESD. ECSS-Q-ST-70-12C 7.4.3 says tracks should not be on
  external layers ([pcb_standards.md](pcb_standards.md)). Check: `route_audit.py --outer F.Cu,B.Cu
  --outer-max 5` lists every signal run over the limit; KiCad's DRC cannot express a per-layer length
  limit. Fix: `tools/move_inside.py` (below). *reference: stripline vs microstrip practice; observed*
- **45 and 90 degree geometry, no grid stair steps.** Runs of segments under 0.1 mm (a maze router's grid
  drawn as a staircase) and segments at odd angles look unfinished, hide acute corners and confuse every
  tool that follows track ends. Mitre 90-degree corners where there is room. Check: `route_audit.py`
  ("tiny segment <0.1", "off-45 angle", "90 corner", "acute corner"). *observed: review practice*
- **Exact joints.** Every track end lies exactly on a pad, a via, another track's end or another track's
  centre line. Nothing is joined by overlapping copper only, and nothing dangles. KiCad counts an
  overlap as connected, so its DRC passes; but the next edit that shortens one piece opens the net with
  no visible gap, and tools that walk track ends disagree with KiCad there. Check:
  `tools/overlap_joints.py` (off-centre ends, and nets that split when joined exactly). Fix:
  `tidy_routes.py --passes snap`. *measured, 2026-11*
- **No copper loops on signal nets.** A loop is two paths between the same points: an antenna, a stub
  that reflects, extra length on a matched net, and a channel lost to other nets. Power and ground may
  mesh. Check: `prune_loops.py BOARD --list --exclude "GND*,+*"`. *observed: review practice*
- **Pairs that need no impedance still run side by side.** RS-422 lines and Kelvin sense pairs have no
  gap or impedance rule, so a tidy-up that treats them as single nets drifts them apart and loses their
  noise rejection. Tidy them as pairs (`tidy_routes.py --loose-pairs`) and check the share of each line
  within 0.5 mm of its partner (`tools/pair_together.py`). *observed*
- **A return via next to every layer change of a fast signal.** When a fast signal changes layer, its
  return current changes reference plane; a ground via (or a pair of them, for a pair) next to the signal
  via gives it a short path. Plan the sites with the fan-out, they are hard to add later. *reference:
  high-speed layout practice*
- **Edge distance.** Keep copper the edge clearance plus half the outline's line width inside the edge,
  and treat edge-cut circles (mounting holes) as edge too ([routing_completion.md](routing_completion.md)).
  The tidy and move tools check both.
- **Give the tidy-up the board's real clearances.** Its defaults are for a fine-pitch board; on a board with
  0.15 mm copper rules and a 0.2 mm rule to through-hole pads, the defaults pulled tracks 0.13 to 0.15 mm from
  test-point pads and onto the edge of an inner slot: 14 DRC errors and one net opened. Run it with the larger
  of the board and fabricator clearances (pad-to-track, hole, edge) plus a small margin, refill zones, run DRC
  under the fabricator's rules, and put back the original copper of any net the tidy broke (copy that net's
  tracks from the input board). With that it halved the jogs and cut right-angle corners by two thirds at no
  DRC cost. *measured, 2026-12 (4-layer power prototype)*
- **Teardrops last.** Add teardrops on pads and vias after the routing is final: every later edit has to
  work around them, and a tidy-up that moves a track end leaves the old teardrop behind. They are needed
  where the build standard relies on the 90-degree breakout allowance ([pcb_standards.md](pcb_standards.md)).
  *observed*

## Moving long runs inside

`tools/move_inside.py` takes connected runs of one net on an outer layer, longest first, with exactly
two ends. An end on a through via or a through-hole pad is already a layer change; an end on an SMD pad
gets a new via within 2 mm with a short stub. Each candidate inner layer gets a single-layer A* route
from via to via, kept if it is at most 1.5 times the old run plus 2 mm; then the old run goes. Runs with
no single-layer route can be lifted for a multi-layer router (`--rip`), and `tools/restore_runs.py` puts
back what that router does not close, so a run is never left half moved. Length-matched buses, pairs,
power and runs with more than two ends are left alone. *measured, a private design, 2026-11*

## The clean-up method

`tools/tidy_routes.py` redraws only the track between fixed points, and never moves a pad, a via or a
junction. Order:

1. `snap`: zero-length and duplicate tracks out; ends that only overlap their net's copper moved onto the
   pad centre, via, track end or centre line they touch.
2. `rm_dangling.py` on KiCad's DRC report, repeated until DRC reports nothing dangling.
3. `pull,chamfer`: each chain between anchors string-pulled into straight, 45/90-degree two-segment or
   three-segment runs; odd-angle hops squared; 90-degree corners mitred.
4. `rm_dangling.py` again; `prune_loops.py` on the signal nets that still have loops.
5. A last `snap`, then DRC, `route_audit.py`, `overlap_joints.py` and the design's length checks against
   the board before.

Guard rails, each one learned from a failure or a near miss:

- **Keep pads, vias and junctions.** Only the track between anchors is redrawn; an anchor is a pad, a via,
  a T-junction, a width change or a chain end. The connectivity cannot change that way.
- **Clear by a margin above the rule.** New runs keep a margin above the rule clearance (for example
  0.12 mm on a 0.10 mm rule, `--cl` and `--snapcl`); snap moves, which
  only straighten an existing end, are checked at the rule. A tidy-up that uses the rule exactly leaves
  copper that the next rule change or fab adjustment turns into findings.
- **The net's own copper is an obstacle**, except within 0.3 mm of the two anchors the run joins.
  Without that, a pulled run cuts across another branch of its own net and makes a new loop.
- **A length budget for matched nets.** A replacement on a length-matched net may change the run by a
  small step, and the net by a set budget in all (`--matched-step`, `--matched-budget`, defaults 0.1 and
  0.3 mm); matched nets are not chamfered. Straightening removes length, and the
  meanders are the length budget. Check with the design's length check afterwards.
- **Protect impedance pairs.** Pairs get the exact snap fixes only; redrawing one line of a pair alone
  breaks its coupling. A pair's stair steps need both lines redrawn together, which this tool does not
  do.
- **Trim dead ends by DRC, not by a rule of your own.** `rm_dangling.py` removes exactly what KiCad's
  DRC reports dangling, matched by kind, net, position and length.
- **Never trust a home-made connectivity test over KiCad's.** Compare the unconnected count and every net's
  open count before and after each step; a step that opens anything is undone.
- **High-speed and matched nets keep their distance.** New runs of a matched bus keep the distance the
  design's rules set from transceiver nets, and the reverse (`--hs`, `--matched`, `--hs-cl`).
- **No new crossings of a split plane.** On the signal layer next to a split power plane, a new run may
  not cross the plane's zone edges more often than the run it replaces.

## Lessons

- **A junction test that joins by overlap marks every stair-step corner as a branch.** When the grid step
  is shorter than the track width, each step's ends overlap the next-but-one piece, so a chain finder that treats
  "touching" as a junction sees a T at every corner and finds no chains to pull. Anchors must come from
  exact joints: shared end points, ends on a centre line, pads, vias. *measured, 2026-11*
- **Deleting by a home-made connectivity rule removed live copper.** A dead-end trim that decided
  "touches nothing" by its own geometry removed tracks that joined by overlap only, and opened nets that
  KiCad had counted as routed. The trim now goes by KiCad's DRC report. *measured, 2026-11*
- **Trimming can leave overlap-only joints.** Removing a dead stub can leave the next piece joined to its
  neighbour only by overlap. Run the snap pass again after every trim, then `overlap_joints.py`.
  *measured, 2026-11*
- **A pruned loop can lengthen a net.** The pruning keeps the shortest path from the source pad to each
  other pad; when the loop's shorter branch is not on that path (it served a pad already reached), the
  longer branch stays. Check lengths of matched nets after pruning, and fix the source part per net
  (`--src-for`) for buses. *measured, 2026-11*
- **Loops that the pruning cannot trace stay.** A net whose pads are not all reached in the track graph
  (an overlap-only joint, a pad joined through a zone) is skipped, not pruned: pruning an incomplete graph
  removes live copper. Snap first, then prune. *observed*

## Lessons from a private 6-layer power prototype (2026-12)

- **A clean DRC is not a finished route.** The board passed DRC and bdgen's verify with 82 jogs, 12 odd angles and
  scattered bench routes. `tools/route_metrics.py` measures what DRC does not: jogs (a piece under 0.25 mm between
  two bends, not at a pad or via), odd angles, acute and unmitred corners. A 45-degree leg cutting a 90-degree
  corner between perpendicular runs is a mitre leg, not a jog: count it apart, or the target "0 unmitred corners"
  contradicts "0 jogs". *measured*
- **The tidy's `--cl` must be the fab's pad-to-track rule (plus 0.01), not the track rule.** At 0.12 or 0.16 the
  pull pass drew tracks 0.165-0.198 mm from plated test-point pads under a 0.20 mm pad rule. *measured*
- **The tidy used to move and remove locked copper in its snap pass** (8 locked segments of a copied cell), and
  could open a net by straightening a track that another track ended on in its middle (a router T). Both fixed in
  `tools/tidy_routes.py` 2026-12-12; check the locked census after every clean-up step anyway. *measured*
- **What the tidy leaves, a stricter re-draw clears.** The tidy's candidate runs allow 0.1 mm legs (themselves
  jogs) and do not constrain the turns where a window meets the rest of the chain. `tools/redraw45.py` (1-3 runs,
  45-degree turns only, legs of 0.3 mm or more, the boundary turns included) took 82 jogs to 7 on the first pass;
  after re-routing, 3 jogs, 2 acute and 3 unmitred corners were left, plus 15 odd angles that are almost all the
  last piece into a pad off the router's 0.1 mm grid. Those are a hand finish. *measured*
- **Layer directions make bundles.** A grid router with a cost on steps against each layer's direction (inner
  signal layer horizontal, bottom vertical) and on the top layer put related signals side by side. Raising the via
  cost from 10 to 30 cut vias 227 to 200 but boxed in one net; keep whichever result is complete. *measured*
- **Look at the copper.** Lone via pairs in open space and long diagonals across the board read as machine output
  and are found on a layer plot, not by any count. *observed*

## Lessons from finishing two prototype boards to the human-drawn metrics (2026-12-13)

- **Tidy passes can open a near-T junction.** `tidy_routes.py` (snap and pull) and `redraw45.py` both dropped a
  connection where a track ended close to, but not exactly on, another track of its net: the end was not taken as
  an anchor, the host track was redrawn, and the end was left in the air. Three nets on two boards (a
  compensation node, a supply and a blocking line). Run DRC with unconnected items after every tidy pass, not only
  at the end; `tools/tidy_pipeline.sh` prints the count per step. *measured*
- **What redraw45 leaves, moving the fixed points clears.** The last odd angles and jogs sat at vias and joints a
  fraction of a millimetre off the 45-degree lines, and at track ends on pads off the router's grid. Moving an
  unlocked via or joint by up to 0.35 mm, or sliding a track end inside its pad, with every move clearance-checked
  (`tools/angle_fix.py`), then re-routing whatever chain is still bad as a 0/45/90 A* path with legs of 0.25 mm or
  more (`tools/octi_reroute.py`, with short windows when the whole chain does not fit) took both boards to 0 jogs,
  0 odd angles, 0 acute and 0 unmitred corners. *measured*
- **Run DRC on a board saved with refilled zones.** A DRC run straight on a board whose tracks moved, without a
  zone refill, reports the stale fills as clearance errors against the new copper (one tidy round on a 4-layer
  board: 10 errors, all gone after a refill). Refill (`ZONE_FILLER`) and save, or use `kicad-cli pcb drc
  --refill-zones` (refills in memory, does not save). *measured*

## Lessons from tidying a 14-layer flight board (a private design, 2026-12-14)

- **KiCad measures the two pad exits of a fine-pitch pair as a coupled section.** On a 0.5 mm-pitch clock output
  both lines left their pads straight and parallel; KiCad 10's differential-pair check reported the exits as a
  coupled section with a 0.41 mm gap, against a 0.10-0.14 mm pair rule. Start one exit at 45 degrees from inside its
  pad, so no segment of one line runs parallel to the other line's exit, then couple the pair at the rule gap. Also
  check the pair is in the right rule's name list: KiCad resolves pair rules by net name, and a pair missing from the
  outer-layer list was checked against the inner-layer gap. *measured, KiCad 10*
- **Guards a route tidier needs beyond clearance.** A tidy pipeline (`tidy_routes`, `redraw45`, `angle_fix`,
  `octi_reroute`) run on a dense flight board proposed 741 edit groups; a guard in front of the apply step passed
  402 and the apply step still reverted 4. Check every edit group, and refuse it when it:
  - changes any net's connectivity (compare each net's connected-item groups before and after the group, revert on
    any change; the 4 reverted groups were near-T openings, see the lesson above);
  - makes power copper longer or narrower (the first run without this guard raised a rail's DC drop by 0.75 mV);
  - pushes copper into another net's pour, or cuts a pour;
  - makes a corner sharper or adds a U-turn (an audit counts them; a "tidy" that adds them is not tidier);
  - touches a chain that ends on nothing (a stub): leave it for an explicit dead-end step, do not redraw it;
  - puts a via (a stitching or fill via above all) inside, or within the fab's mask clearance of, a board-level
    solder-mask opening (exposed rim, test land): keep the fab's opening clearance plus a margin (0.09 + 0.05 mm
    on one fab's rules), else the mask between via and opening is a sliver or a bridge;
  - leaves a leg shorter than the audit's own jog threshold (use the audit's number, not a new one).
  Then run the DC-drop and current checks of the rails touched, not only DRC. *measured* The same holds for a
  single dead-end stub deleted on a power net: one deletion beside a waived current-check spot moved that spot's
  analysed current (one waiver fewer, one new finding). Run the current check after every deletion on a power net,
  and re-read which spots the waivers still cover. *measured*
- **`route_audit.py` counted ends as dangling by their centre point.** A track end whose centre lies just outside
  its pad, or just short of another track, but whose round end overlaps it by the track width, is connected for
  KiCad and was counted as a dangling end by the audit. On a 14-layer board 64 dangling ends were left after a
  clean-up; with the round end tested (the tool now does), 4 remained. Fixing the board instead means extending
  each such end into its pad along its own direction, which a guard must still check. *measured, KiCad 10,
  2026-12-14*
- **GND stitching pitch: λ/20 at the highest frequency of concern.** bdgen had no pitch rule; one board used the
  owner's 2-3 mm. A common rule of thumb for a ground via fence or pour stitching is a pitch under λ/20 of the
  highest significant frequency (λ/10 at most), with λ the guided wavelength in the dielectric:
  λ = c / (f √εr,eff). For εr,eff about 4: 1 GHz gives 7.5 mm, 5 GHz 1.5 mm. Take f from the fastest edge
  (f ≈ 0.35 / t_rise) or the highest clock harmonic that matters for EMC, and check the result against the fab's
  via-to-via minimum. It is a rule of thumb, not a standard: some vendors leave the spacing to the design.
  *reference: Altium, "Everything you need to know about stitching vias"
  (https://resources.altium.com/p/everything-you-need-know-about-stitching-vias); Sierra Circuits PCB glossary,
  "Stitching vias" (https://sierraconnect.protoexpress.com/t/pcb-glossary-stitching-vias/4115), λ/20 to λ/10*
