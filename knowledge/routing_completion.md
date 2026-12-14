<!-- doc: title="Closing the last open connections on a dense board" status=draft date=2026-12-01 owner=futureproofbear -->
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

- **Name the blocker at the site before choosing a fix.** `tools/via_site.py BOARD NET X,Y` lists what
  blocks a via there, by layer: another part's pad, a hole, locked copper, movable copper, the edge (a
  pour of another net refills and is listed apart). With `--search R` it lists the nearest clear sites and
  the nearest sites blocked by movable copper only, with what would have to move. Each blocked pin in a
  dense power area of a private design got its fix from that one list. *measured, 2026-11*
- **A pin under a large pad on the other side cannot take a signal via.** Two setting resistors on the
  bottom of a private design sat under a regulator's exposed pad and a large ground pad on the top; every
  via site at their pins hit the pad. No routing fixes that: move the part (below). *measured, 2026-11*

## Boxed-in pins: the order of fixes

For a pin with no via site and no path on its own layer, try in this order, each on a copy and checked
with DRC, and keep the first that closes the pin without a new finding. On a private design this order
took a dense power area from 37 to 26 open connections. *measured, 2026-11*

1. **The small via** (0.35/0.15 mm where the rules allow it), at the nearest site `via_site.py` finds.
   Shrink a via of the net that is in the way with `board_edit.py viasize:...`.
2. **Make the pocket bigger.** When two vias must share one gap, look at what runs through it, not at the
   pins: a supply bus or trunk passing through can often move 0.3 mm (`board_edit.py movept:...` moves a
   via with every track end on it). Moving one bus made room for two vias on a private design, where
   rerouting the pins had failed. *measured*
3. **Move the part**, or **flip it to the other side** (`board_edit.py flip:REF:x,y:rot`). A pull-up or a
   setting resistor can sit anywhere on its net; `tools/fit_part.py BOARD --ref REF --side F|B --win ...`
   lists the sites where it fits with each pad clear of other nets' copper. One flipped resistor closed a
   connection that had no via site on its side. *measured*
4. **Remove the part** if the design allows it (a duplicate pull-up, a dropped option):
   `tools/part_remove.py` removes it and lists the copper that only served it as `board_edit.py`
   operations, to read before applying. *measured: four parallel pull-ups removed with their copper, one
   open connection less, no dangling copper left*
5. **Swap the pin** when the end is a programmable-logic or processor I/O ball inside a walled pocket:
   move the signal to a free ball of a compatible bank whose escape is open, on a copy of the board (old
   ball to no-connect, its U-side stub removed, new ball to the net), then route. Before proposing one:
   - check that the I/O constraint file (PDC, XDC, QSF) matches the pin map and the routed board's pads.
     Generated constraints lag the schematic: on a private design six signals had moved and six had been
     removed on the board while the constraint file still had the old pins; *measured, 2026-12*;
   - prove every swap legal in the vendor tool (a pin-placement build with the moved constraints), not by
     reading the package table;
   - a moved ball can free a neighbour's exit, so test the swaps together as well as one at a time.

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
  staircase of 0.035 mm pieces needed 20 rounds before it was removed whole. *measured* Deleting a via that
  joins only one layer does the same: its track then dangles. Delete the via together with its stub back to the
  first joint, and re-run the audit. *observed, a private design, 2026-12*
- **Simplify maze paths before writing them**: merge collinear cells into segments, or the board fills with
  tiny tracks.

- **Routers and earlier passes leave dead loops and duplicate copies of a run.** A loop that ends at
  nothing, or two parallel copies of one connection, fills a channel another net needs; a rule set with
  the dangling-track check turned off does not show them. Look for copper of a net that reaches no pad on
  one side, and remove a "redundant" copy only when the open count after removing it is unchanged: one
  that looked redundant on a private design was the only link (the count rose by one). *measured*

## Board edge and cut-outs

- **Cut-outs inside the outline are board edge too.** Mounting holes drawn as circles on the edge-cuts
  layer need the copper-to-edge clearance; a router that kept only to the outer box put copper too close to
  one. *measured*
- **The edge bounding box includes the outline's line width** (KiCad's `GetBoardEdgesBoundingBox`). Keep a
  new via's centre a via radius plus the edge clearance plus the line width inside it. An inset that went
  negative for the small via put one 0.45 mm from the edge. *measured*

- **Two thin tracks fit along the edge** where pads start 0.75 mm in: 0.3 mm edge clearance, two 0.1 mm
  tracks with 0.1 mm gaps. A free channel when the inside is full. *measured, a private design*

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
- **Setting parts go at their IC**, and no part goes under another part's exposed pad on the other side;
  see [placement.md](placement.md).

## Tooling traps

- **A router wrapper that copies its input to its output when it finds no route** leaves a "result" file
  that looks like success, and a stale one from an earlier run looks the same. Check the run's own success
  line (or delete the output first), never whether the file exists. Missed twice on a private design.
  *measured*
- **Build router masks and run KiCad scripts one at a time.** Several KiCad Python processes building masks
  of the same board at once deadlocked; one at a time, each with a timeout, did not. *observed, KiCad 10*

## Reporting

- **Keep the tool's own advisories apart from DRC findings.** A routing guide that added its own warnings
  to the new DRC count reported 178 "new DRC errors" when DRC itself had none. An advisory such as "other
  nets on a high-speed layer" is worth showing only by distance to the high-speed traces, not by layer
  alone. *observed*

## The last twenty: lessons from the final rounds

Learned on a private 14-layer, through-via-only board with about 880 parts, 2026-12, going from 171 to 17
open connections over about 25 rounds. Most rounds that stalled did so because of a tool defect or a wrong
diagnosis, not because the board was full.

### Diagnose before routing

- **Measure how full the field is before blaming congestion.** The field the last opens crossed was about
  35% full on each layer; every open was sealed at an *end* (no via site next to the pad or ball), not
  blocked in the middle. Region rip-ups aimed at "congestion" failed for five rounds; per-end escape work
  closed nets in the next two. Count fill per layer in the field and via sites within 1 mm of each end
  first. *measured, a private design, 2026-12*
- **A router's search box can report a wall that is not there.** A router that searches the ends' bounding
  box plus 3 mm said "no path" for nets that had to leave round the end of a connector's pin row or around a
  part. With the box widened, or a corridor search over the whole board, most "walled" nets in two areas had
  paths. Run the uncapped two-ended reach check (see the routing skill) on the whole board, not the box.
  *measured*
- **Start and goal nodes are the net's whole copper island on every layer.** A router that started only from
  the pad, on the pad's layer, reported a pin as sealed (719 reachable cells) when the net's existing through
  via next to it reached the field. Treat every same-net via and through-hole pad as a start or goal on all
  layers. *measured: two nets closed as soon as the router started from their vias*
- **Do not detect differential pairs by name suffix.** The tools treated every net ending in `_N` as a pair
  half: active-low single-ended nets (chip selects, resets) got the large pair via and could never be ripped
  up. One BGA "pocket" reported as sealed had a free small-via site in the pad all along. A pair is a net
  whose `_P`/`_N` partner exists (or a KiCad diff-pair class), nothing else. *measured: fixing it closed a
  net with no copper moved*
- **A pin between pads with a sub-trace gap leaves only round the row ends.** A 1.25 mm pitch through-hole
  header with 0.95 mm pads leaves 0.30 mm between pads: no 0.12/0.10 mm track passes on any layer, so its
  inner-row pins must exit at the row ends or through a 0.09 mm neck under the same rule as a BGA neck-down.
  *measured, a private design, 2026-12*

### Router defects that look like a full board

- **Own-net pins must be hard obstacles in rip-up.** A rip-up router that treated the victim's own pins as
  soft walked over the same end on every retry and failed with "pinned-out". Fixes: pins hard; a 0.3 mm
  escape keep-out at each crowded victim end (dropped once if it seals the target); re-lay victims tightest
  end first; count a T-junction on a victim as a chain end. *measured: no run failed "pinned-out" after*
- **Re-lay a many-pad victim whole.** Splitting a bus-like victim (SPI clock, I²C) into chains failed as
  "complex victim"; re-laying the whole net (never a plane or GND net) worked. *measured*
- **An edit set built over several opens must remove its own earlier copper.** An applier that removes only
  copper already on the board leaves a victim laid earlier in the same run under its own re-lay: 23 shorts,
  12 crossings and 10 clearance errors in one region. Reconcile the edit set (net out adds and removes)
  before applying. *measured*
- **Keep a net's BGA fan-out when re-laying it.** Taking the fan-out up with the net left the ball with no
  legal via site at all; rip the net but keep its escape via, then route on fixed copper without moving
  other nets. That re-laid a safety line 1.70x -> 1.39x where rip-up of other nets had failed. *measured*

### What worked and what did not

- **Region rip-up is net-negative in a field that carries length-capped lines.** Three region runs (a full
  box, half boxes, a pre-pass for the capped lines) all ended worse (21 -> 30 open). With each cut capped line
  held to its original length, the shortening the uncapped run had shown went away. *measured, 2026-12*
- **A corridor search beats rip-up for the last nets.** Find the path that crosses the fewest movable items
  (a cost per item, uncapped), turn it into waypoints, and route between them with the ordinary router. It
  closed two opens and shortened four length-capped lines (3.33x -> 1.84x, 1.88x -> 1.45x, 1.82x -> 1.42x,
  1.63x -> 1.40x) with no part moved, after placement moves had been planned for the same area. *measured*
- **A route inside a pour is a slot, not a notch.** Before allowing a signal across a supply pour, run a
  least-pour path (a cost per cell inside the pour) and measure the length inside: 39 mm inside two rails'
  pours split both (four new power opens). A notch is a few millimetres at an escape; anything longer needs
  a different layer or the pours re-planned. *measured*
- **An in-pad via on a passive needs the other layers checked, not just the pad.** A plan to move a ground
  via into a 0402 capacitor's pad failed because another part's pin sat over the pad on the top side and two
  tracks crossed it on inner layers. *measured*

### Length-capped lines

- **A length cap turns every line it applies to into a wall.** Lines that may not get longer cannot move out
  of another net's way. Decide the deviation policy before the last rounds: count the lines already over
  the cap, then judge a new near-limit route against them. On the private board about 20 carried lines were
  over 1.5x (worst 3.6x) while new routes at 1.61x and 1.64x were being refused; the owner accepted the two
  as recorded deviations, with a rule to shorten every line over 2x before fabrication. An open net blocks
  the build; a line 10% over its cap usually does not. *decision, 2026-12*

### Parallel work and tools

- **Work in parallel copies, merge by edit set.** Separate worktrees per area, each producing an edit set
  (tracks, vias, removals, part moves), merged into the main board in order with a gate after each set. Never
  transplant a plane or GND net whole; name the vias and stubs. On a conflict keep the newer copper and
  re-route the transplanted net locally. *measured, about 20 transplants, none lost*
- **Judge a third-party autorouter on the same measure and the same start.** An open-source router given a
  region with all signal copper taken up reported 140 unconnected items against the board's 21; the measure
  was the same (KiCad unconnected items) but its start was hundreds of items, it was stopped before its
  finishing rounds, and a failed five-pin net counts up to four items. In nets it was about 38 against 20.
  It modelled the board at a 0.05 mm grid on every layer and needed more than 4 GB per process for its
  finishing steps, knew one via size only (so it could not use the small-via escapes the sealed ends
  needed), and its pin-swap stage crashed. Record such a result scoped to its limits. *measured, 2026-12*
- **Cap memory per process and per job,** and never kill processes with a filter on a path: one matched the
  shell running it and killed it. Stop processes by process ID. *observed*
- **Give every agent its own scratch folder.** Agents sharing one overwrote each other's boards. *observed*
