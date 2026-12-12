<!-- doc: title="Routing flow: critical by hand, the rest by autorouter, then cleanup" status=draft date=2026-12-01 owner=futureproofbear -->
# Routing flow: critical by hand, the rest by autorouter, then cleanup

- **Three steps** (practice from the person running the boards, adopted 2026-10 as the framework's
  default; FRAMEWORK.md step 5):
  1. pre-route the critical paths by hand and lock them: high-frequency and differential lines, clocks,
     analog and sensor traces, primary power;
  2. let Freerouting route the remaining GPIO, buses and general passive connections;
  3. re-import the session and spend 15 to 30 minutes fixing bad angles, removing needless vias and
     cleaning up the look.
  *reference: working practice*
- **Classify critical nets by topology, not by name.** On a private design, names gave false hits on
  active-low `_N` signals (taken for pair halves), on module buses named `ADCS_*` (taken for ADC inputs)
  and on SPI `SCLK` (taken for a clock). Topology gets them right: a pair needs both halves; a clock is an
  oscillator output or crystal terminal, not the oscillator's enable; a pair into a current-sense
  amplifier's IN+/IN- is a Kelvin sense pair; the nets on either side of a shunt are the power path.
  *measured, a private design, 2026-10: 231 of 519 nets, every one with its reason*
- **Locked copper is the hand-over between person and autorouter.** Anything a person routed and locked
  must never be reopened by the autorouter, including by a "reroute the neighbours of a stuck net"
  option. Exclude nets with any locked copper, not only locked items. *observed, same*
- **The autorouter does not finish a dense board.** What is left after it (a few hundred connections on a
  14-layer BGA board) needs its own passes, in order: prune redundant plane ties, fan out the stuck pins,
  maze-route with rip-up, take up the dangling leftovers, verify. See
  [routing_completion.md](routing_completion.md). *measured, a private design, 2026-11*
- **Clean up by script only what is plainly redundant**, on unlocked copper, and check every change
  against KiCad's connectivity; leave angles and via choices to the person, with a list and coordinates.
  *observed, same*

## Running Freerouting from a script

- **Run it headless** (`java -Djava.awt.headless=true -jar ...`; `tools/freeroute.py` does since 2026-11).
  With the GUI active, an exception inside Freerouting opens a modal dialog that nobody sees; the process
  waits on it until the timeout and writes no session file. On a 377-part board that was one hour lost
  with nothing to show. Headless, the same exception is printed and the run ends. *measured, a private
  design, 2026-11*
- **Probe for a few minutes before a long run**: a 4-minute run with `-mp 1`, then read Freerouting's own
  log for warnings and for how long a pass takes. On a 377-part, 8-layer board the two fan-out passes alone
  took 1 and 2.5 minutes, so a 1,000-part board needs hours, not minutes. *measured, same*
- **One net per plane layer.** Two nets poured on one layer as a split plane gave regions that overlap
  where their pads interleave; KiCad resolves that by zone priority, Freerouting does not and rejects the
  layer ("Power-plane validation failed: ... overlapping conduction areas"). For an autorouter run give
  each plane net its own layer, or make the split regions disjoint before export. *measured, same*
- **Read completion and DRC from the routed board file** (`bdgen verify`), never from the router's report,
  and write a `.kicad_pro` beside the board: without one `verify` rightly refuses a verdict, because KiCad
  would check against its own default rules. *measured, same*
- **Re-fill the planes before checking an imported route.** The session import keeps the plane fills
  computed before routing, so every new via sits in copper of another net: about 700 clearance and
  hole-clearance errors on a 377-part board, 2 after `fill_zones`. A DRC count on an unfilled imported board
  measures the stale fill, not the route. *measured, same*
- **Freerouting narrows tracks where they enter small pads** (0.15 mm rule, 0.112 mm at fine-pitch pins:
  161 track-width findings on one board). Read them as the router's neck-down, set the fabricator's real
  minimum as the rule, and do not count them as routing failures in a routability screen. *measured, same*
- **Watch the fan-out passes and stop when they plateau.** On an 885-part, 8-layer board at 0.15 mm / 0.3-0.6 mm
  vias, Freerouting spent its whole 4-hour budget in the fan-out stage (14 passes of 13-25 minutes each). It
  stalled from pass 7 at about 1,370 of 2,824 SMD pins without a via escape, never started routing and wrote no
  session file. Read the log as it runs. When "not routed" stops falling for two or three passes, kill the run
  and treat the stall count as the result: that share of pins cannot get a via at those rules (density or via
  size), and the routing passes would not fix it. *measured, a private design, 2026-11*
- **Ground pins need a via each to reach the plane, and that is routing too.** After two passes, most of the
  open connections on a sparse board were ground pins with no plane via yet (120 of 189). Report plane-net
  and signal-net open connections separately; both say something about the board. *measured, same*
- **Under a power stage on a double-sided dense board, through vias are the wall, not the router.** Hand-routing
  one MPPT channel (84 parts, a controller with GaN FETs) on an 8-layer board at 69 % density per side: with through vias
  only, 39 of about 100 connections inside the channel stayed open; with microvias (L1-L3, L8-L6), buried vias
  (L3-L6) and ground microvias into the planes (L1-L2, L8-L7), 10 did. Plane vias dropped by hand under the half
  bridge and in the output FET's tab shorted to 14 pads of other blocks on the bottom. Decide HDI, or keep the bottom
  under the power stages free, before routing. *measured, a private design, 2026-11*
- **Freerouting's fan-out count overstates the via wall.** Its fan-out asks a via of every SMD pin; a pin wired on
  its own layer to the part beside it needs none. Screen what needs a via instead (ground and bus pads, nets with pads
  on both sides, larger one-side nets; same-net vias shared): on two 8-layer, double-sided boards at 66-69 % per
  side, 10-15 % of those requests found no through-via site, against 44-49 % of pins stalled in Freerouting's
  fan-out. Judge by local density, not the board average: escape failed for 0-3 % of requests up to 120 % combined
  (top + bottom courtyard in a 5 mm window), 13-26 % above 140 %. *measured, a private design, 2026-11*
- **With fan-out off, Freerouting's "unrouted" count is mostly plane pins.** Freerouting 2.3 accepts
  `--router.fanout.enabled=false` (the wrapper passes `BDGEN_FREEROUTING_ARGS`) and then goes straight to routing,
  but it places almost no plane vias (271 on a 1,060-part, 6-layer board). Its log said 1,376 of 2,650 unrouted;
  the board file had 1,386 open (455 plane, 931 signal) by KiCad's `GetConnectivity().GetUnconnectedCount()`.
  **Do not take completion from the DRC JSON**: it stops listing unconnected items at 499, and a per-net count over
  it doubles each item (both ends); read as 832 plane / 166 signal, it suggested the signals nearly routed, which
  was false and was reported before the true count was taken. Count with the connectivity API or a union-find over
  the copper (they matched exactly). Scripted stitching and a grid router then closed plane opens to 57 but left
  695 signal opens: only about 12 % of the board had room for a through via. *measured, a private design, 2026-11*
- **Via-in-pad in Freerouting is one DSN switch.** KiCad's Specctra export writes every via padstack with
  `(attach off)` and no `via_at_smd` control, so Freerouting never puts a via in an SMD pad. For a filled and
  capped via-in-pad build set `(attach on)` on the via padstacks and add `(control (via_at_smd on))` to the
  structure (`tools/freeroute.py --via-in-pad`). *measured, a private design, 2026-11*
- **Route block by block, with the router that rips up.** On one MPPT channel (79 parts, 6 layers, via-in-pad):
  plane pins by script, a via in each pad, 55 of 55 closed. Signals then went to 34 open with a greedy grid router
  (no rip-up; early nets looped round the cluster and walled off later ones) and 17 with Freerouting on the same
  copper. A smaller via (0.25/0.5 against 0.3/0.6) changed nothing: what was left sat round the controller QFN,
  whose support parts were placed on the other side directly under it, so its pins had no via site. Fix that
  in placement, not routing. *measured, same*
- **A plane via that may sit in a pad must still be placed when the path has length zero.** With via-in-pad the
  island's own pad cell is a valid via site, the search ends where it starts, and code that adds a plane via only
  at a path end that is not a pad anchor places none: "55 routed", 10 vias, 43 still open. *measured, same*
- **Cutting a block out by stripping other parts' nets turns same-net contacts into false shorts.** Its plane
  vias that touch another part's GND pad are legal on the full board and read as shorts to `<no net>` on the cut.
  Check every short on a cut board against the full board's nets before counting it. *measured, same*
- **Pads from a bdgen-written board carry the board origin offset.** Positions read from the `.kicad_pcb` were
  25 mm off the placer's frame; a screen on a grid sized to the board counted every pad past the offset as failing
  (a sparse board read 28 % failed, 2.5 % once corrected). Subtract the Edge.Cuts origin when reading pads back.
  *measured, same*
- **A grid router: clip every rectangle to the grid before slicing.** A pad just outside the window gave a
  negative end index, numpy read it from the far end, and one ground pin painted most of the map as ground: every
  QFN pin then looked blocked. Clip, and test with one pad outside the window. *measured, same*
- **With via-in-pad on, Freerouting routes other nets over pads of plane nets.** On one channel it left tracks and
  vias of REF, DIS, VSET and IDEN across GND pads of SOT-23 parts in three runs out of three (it appears to treat a
  plane net's SMD pad as part of the plane). DRC the imported board, delete every track or via in a conflict between
  different nets, and reroute those connections with a router that checks exact copper. *measured, a private design,
  2026-11*
- **Refill before every DRC, also after a script that says it refills.** A board saved by an apply-and-refill script
  still showed 90 via-to-plane clearance findings; one more explicit fill and there were none. Read a via-to-plane
  finding on a freshly edited board as a stale fill until a refill has shown otherwise. *measured, same*
- **Cut a block out to route it, then check that the cut did not delete the connections it needs.** A stub of a
  controller pin and the inner-layer track under it met at one point without a via: Freerouting left it unrouted.
  Count open connections per copper group, not per net. *measured, same*

### Hand copper next to router copper: read the joint from the board

A hand track that joins a routed track must end on that track's exact endpoint, read back from the board. A joint
typed from rounded coordinates (0.01 mm) landed 3 um off the routed line and DRC measured 0.1468 mm against a 0.15 mm
rule. The routed copper had been placed at the limit, so there was no slack for the rounding. Use the routed width
too: a 0.2 mm hand track joining 0.15 mm routing puts a wider end cap at the joint, nearer the neighbour.

### Via-in-pad needs a pad at least as wide as the via plus clearance to the next pin

A 0.6 mm via in a 0.5 mm wide pad on a 0.65 mm pitch (TSSOP, MSOP) comes within 0.1 mm of the next pin. On such
packages, put the via just past the pad end with a short stub. Check pitch, pad width and via size before placing a via
in a pad: the check is pad pitch >= via diameter / 2 + clearance + next pad's half-width.

## A Kelvin sense line on the power net is not Kelvin after routing: make it its own net

A current-sense input wired to the same nets as the shunt (SENSE+ on SNSP, SENSE- on VO) is routed like any other
connection: the router joins it to the nearest copper of that net, which is usually a pour some millimetres from the
resistor. On one power channel the SENSE- line reached the output net 40 mm away on an inner layer, so it read the shunt plus the pour's drop
(about 4 mV at 3.9 A against a 50 mV current-limit threshold). Routing it "as a pair" by hand does not fix that, and
the router may still hang other loads of the net on the sense track. The robust fix is in the netlist: a net tie
(KiCad `NetTie_2`, footprint `NetTie-2_SMD_Pad0.5mm`, which carries `net_tie_pad_groups`) at the inner edge of each
shunt pad, pin 1 on the pad and pin 2 in the gap under the body, and the sense pins on the new nets. Then
no router can join the sense line to the pour anywhere but at the tap. Mark the part `no_bom` (bdgen honours it) and
list it as copper in the BOM tool. **measured** (a private design, 2026-11-29: routed 0 open / 0 conflicts)

When a part is added at a pin that other pins escaped past, check the neighbours' escapes before routing: a filter
placed at one controller pin closed the only top-layer way out of two neighbouring pins, and the grid router
then reported `nopath` for that island. A clearance search over every layer found a via and a 0.3 mm inner stub.

## Lessons from a dense power board (2026-12-01)

- **Check the first block's log before letting a block run continue.** Freerouting timed out at its cap on every
  block of a dense power board, even a 20-part block; every gain came from the grid router in the last minute.
  Start dense boards with Freerouting off and the grid router only.
- **A Freerouting failure must fall through to the next stage, not skip the block.** A timeout that raises skips
  the grid router too, so the block is never routed.
- **A router that ignores KiCad rule areas will route through them.** The dump carried the rule areas but the grid
  router never read them: 232 outer-layer tracks landed in a keep-out rim. Paint rule areas into the obstacle grid
  (free cells only, so a pad already there keeps its net) and treat an outer-layer track keep-out as a via keep-out.
- **A clean-up classifier must know every conflict type it should clear.** Copper in a keep-out (KiCad
  `items_not_allowed`) has a rule area, not a second net, as its other item, so a "two different nets" test skips it.
- **Mated halves of a board link are a two-artefact check.** A bottom-side footprint is mirrored in y with its
  rotation negated: a mezzanine plug placed at rot 0 under its socket at rot 0 ran off the board, and a power-header
  socket mated pin 1 to pin 4 (a bus blade on a return). Compare the emitted pad positions of both halves, pin by pin, on every
  placement; rot 180 on the bottom half closed every pair to 0.03 mm.
- **A rendered map finds what per-board checks miss.** The off-board connector, a part 80 mm from its channel and
  the empty half of the board were all found by looking at a coloured block map, not by any metric.

## Re-routing the bench part of a board around a copied, locked cell (a private prototype, 2026-12)

- **Keep the proven escapes.** Five nets left pads inside a dense copied cell more tightly than a 0.1 mm grid
  router could reproduce at the fab clearances (no path at any halo that meets the 0.20 mm pad rule), although
  their existing routes passed DRC. Restore those routes first (`tools/copy_net_copper.py`), then route the rest
  around them; restoring them after the other nets collided with 6 of them. *measured*
- **A failing net is boxed in.** Route ground and supply first, then longest first; when one fails, rip the nets
  next to it, route it first and route them again. *measured*
- **Refill zones before each net.** On stale fills the router treated pads as joined to copper that was gone.
  *measured*
- **SMD pads on a plane net need their own stub and via.** The router counted the plane under a pad as a
  connection and placed none; DRC reported 10 open. `tools/stitch_pads.py`. *measured*
- **Dead ends of the copied cell.** Where a locked branch only led to the old bench route, re-routing left it
  dangling (twice: 6 and 2 segments). Remove it explicitly, list it for the cell's owner, and check the next
  segment does not dangle in turn. *measured*
