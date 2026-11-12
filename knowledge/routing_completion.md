# Closing the last open connections on a dense board

The last few hundred open connections of a dense, partly hand-routed board, after the critical nets are
routed and locked and an autorouter has done what it can. Learned on a private 14-layer BGA design,
2026-10/11, going from 310 to 147 open connections with no new DRC findings.

## Find out why each connection is open before routing it

- **Sort the opens by escape state first.** For each end, walk its copper island (pad plus the tracks
  touching it) and ask whether the island holds a via or a through hole. An end with none is stuck on its
  pin's layer: no maze router on the inner layers can reach it. On the private design most single-ended
  opens were of this kind (both ends stuck: 23, one end stuck: 33, both ends on inner layers: 7, of 73).
  *measured, 2026-11*
- **Sort by kind too**: differential pair halves and transceiver nets, plane nets, small rails,
  single-ended signals. Each kind needs a different tool, and a generic router must leave the pairs alone
  (routed one half at a time they lose their coupling and impedance). *measured: a router without that
  rule routed 9 pair halves single-ended*
- **When a stuck pin has no via site, find what blocks the sites**: another part's pad (a placement
  problem), fixed copper (plane vias, locked or critical routes, holes), or movable copper only (a rip-up
  problem). On the private design, of 240 stuck pins, 11 were blocked by other parts' pads, 91 by movable
  copper only, and 100 had a free site for the small via but not the standard one: mostly a via-size and
  routing problem, not placement. *measured, 2026-10*
- **A pin that keeps coming back stuck may not be an escape problem.** The fan-out puts a via there, the
  route onward fails, the cleanup removes the via and stub as dangling, and the pin reads as stuck again.
  Route such a net with the router's debug output: the area reachable from each end shows where the route
  is walled in. On the private design a bundle of slow signals from the BGA to a connector 45 mm away was
  walled in at the BGA's edge on every layer, while the connector end reached most of the board.
  *measured, 2026-11*

## Order of the passes

1. **Prune redundant plane-net ties** on the outer layers. Each SMD pad of a plane net keeps its shortest
   track path to a via that lands in its net's fill; ties near large pads stay (current); every take-up is
   checked against the connectivity count, in groups, bisected on failure. On the private design this took
   up 503 tracks with the open count unchanged and freed routing space. *measured*
2. **Fan out the stuck ends**: the small via at the nearest free site (a 0.05 mm grid out to about 1.2 mm),
   joined by a short straight stub on the pin's layer, clear of other copper on every layer, of every hole
   and of the board edge. Stuck ends include stub tracks left without their via by earlier runs, not only
   pads. *measured: 212 -> 164 open with pads, 156 -> 150 more with stub ends*
3. **Let the fan-out take up movable copper in the way**: thin unlocked plane and rail ties (re-tied by
   the next pass) and, as a second option, unlocked slow-signal tracks (routed again by the router). Score
   a site by its distance plus a cost per track taken up, and prefer sites that take up nothing.
4. **Route the open connections one at a time** with a maze router over the signal layers, through new
   small vias and the net's existing vias (a fan-out via is a ready-made layer change); then a rip-up pass
   for those still open, kept only where the board's open count falls.
5. **Take up what is left dangling**, then DRC and compare against the base board (below).

A bending escape (a maze from the pin to any via site within 3 mm, around neighbouring pads) added little
after the straight fan-out: an escape for 5 of 64 stuck pins on the private design. Most pins with no
straight site had no path within 3 mm at all. *measured, 2026-11*

## Rip-up

- **Rip up slow nets only.** Never take up a pair half, a transceiver net, a DDR net or a supply in a
  general rip-up pass.
- **A thin supply track may be taken up where it closes a loop**: its net stays joined without it, which
  the connectivity count after the take-up shows. Keep the change only if the open count falls; revert if
  the taken-up tracks leave other than two ends to reconnect.
- **Check every result per net, not just the total.** A fan-out that took up signal tracks closed three
  rails but left two signals open that it could not route again (net gain one); the same pass with only
  plane and rail tracks movable was the better result. *measured, 2026-11*

## Signals across a supply pour

- **A track across a pour can cut it in two, and the open count barely shows it.** On a layer shared by
  slow signals and supply pours, four signal runs (two from earlier routing, two grown in maze-router
  passes allowed onto that layer) cut two supplies' pours between the regulator and its loads. Each split
  added one open connection, among about 150; the board total even fell over the same passes. Moving the
  four runs to other layers rejoined both pours (islands of one supply with a via in them 7 -> 5, its
  opens 2 -> 1; the other's opens 3 -> 1) and routed three of the four again; the fourth found no path off
  that layer and went back on it on a path that leaves the pour whole. *measured, a private design, 2026-11*
- **Count a pour's islands, not only the opens.** Merge the fills of all zones of the net on the layer
  first (adjacent zones of one net are separate polygons: 40 "islands" unmerged, 7 merged), then count
  the islands that hold a via or pad of the net. A router allowed across a pour checks that count before
  and after its pass and takes up again the new copper of a net that raised it.
- **A supply tie across another supply's pour does the same.** A thin bias track on the power layer cut a
  regulator's own output pour (one island became two, the smaller piece without a via). Moving the tie to a
  signal layer left the pour whole. Check the islands of every pour the tie
  crosses, not only of the tie's net. *measured, a private design, 2026-11*
- **A connectivity bridge is not a feed.** Rejoining a split pour with a thin track and a few small vias
  makes the net count as connected, but a whole rail's current then flows through them. Take the
  splitting track off the layer instead.

## Cleanup after a pass

- **Removing dangling copper exposes the next piece of a chain.** One cleanup round takes off the dangling
  end; the piece behind it then dangles. Loop until DRC shows nothing new, or remove the whole new copper
  of a failed net at once by comparing item UUIDs with the base board. A fine-grid maze path drawn as a
  staircase of 0.035 mm pieces needed 20 rounds before it was removed whole. *measured*
- **Simplify maze paths before writing them**: merge collinear cells into segments, or the board fills with
  tiny tracks.

## Board edge and cut-outs

- **Cut-outs inside the outline are board edge too.** Mounting holes drawn as circles on the edge-cuts
  layer need the copper-to-edge clearance; a router that kept only to the outer box put copper too close to
  one. *measured*
- **The edge bounding box includes the outline's line width** (KiCad's `GetBoardEdgesBoundingBox`). Keep a
  new via's centre a via radius plus the edge clearance plus the line width inside it. An inset that went
  negative for the small via put one 0.45 mm from the edge. *measured*

## Verify before writing to the person's board

Every pass runs on a copy. Write the result to the board the person edits only when:

- the editor is closed (no KiCad process) and there is no lock file next to the project;
- the board's hash is the one recorded at the last write (the person has not saved in between);
- the copy's DRC against the base shows no new findings of any kind, and the open count fell;
- no net has more open connections than in the base (a total that falls can hide a supply that got worse),
  and no supply pour has more islands with a via or pad (above);
- no pair or transceiver track changed length (a per-net length diff);
- copper of other nets next to the high-speed routes has not grown beyond a set amount.

Record the new hash after the write.

## Autorouters on a dense, partly hand-routed board

- **Freerouting did not help at this stage.** Given the whole board it spent its 15-minute budget in the
  fan-out stage; given a region of it, it reported 4254 clearance violations already present in its model
  of the board, and each pass took about 10 minutes for one more connection. A maze router of your own,
  with every result checked against KiCad's own shapes and DRC, did better. *measured, 2026-11*
- **Pass Freerouting absolute paths** when its working directory is not where the DSN is; with a relative
  path it fails to read the input and writes no session.

## Placement lessons from routing

- **Leave a via site per pin for passives on long single-ended nets**; see [placement.md](placement.md).

## Reporting

- **Keep the tool's own advisories apart from DRC findings.** A routing guide that added its own warnings
  to the new DRC count reported 178 "new DRC errors" when DRC itself had none. An advisory such as "other
  nets on a high-speed layer" is worth showing only by distance to the high-speed traces, not by layer
  alone. *observed*
