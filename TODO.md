<!-- doc: title="TODO" status=draft date=2026-12-01 owner=futureproofbear -->
# TODO

Outstanding work only. Anything finished is deleted rather than ticked -- the
history is in git, and a list where most entries are done stops being read.

Every claim here has been checked against the code it describes. Where a number
appears it was measured, and the seed count is stated, because seed noise on
this board exceeds most effect sizes: quoting a single favourable seed as
representative has wasted real time once already. See the `pcb-place-route`
skill.

## Current state

    design       431 instances | 374 nets | 20 rails | 37 verified, 0 placeholder
    carrier      321 instances once the SoC island moves to a mezzanine
    graph        431 nodes | 537 edges | total weight 736.5 | U1-U7 is 123.5
    placement    hpwl 14913 mm | overlap 0.000 mm2 | outside 0.000 mm2
    carrier      hpwl 11171 mm | overlap 0.000 mm2
    mechanical   4 M3 standoffs | 3.4 mm chamfers | 6 shield cans, all enforced
    routing      51.7% complete | 7989 mm copper | 406 signal + 167 stitch vias
    clusters     53 by louvain | association 1.000 | 748 graph edges
    layout rules 0.7 errors mean over seeds 0/1/2, which were 1, 0 and 1
    electrical   0 errors on both builds | KiCad DRC 0 violations
    tests        71/71

Two of three seeds are now clean. The remaining failure is one
`matched_distance` on seed 2. That is down from 6.7 mean at the start of the
constraint-enforcement work, at a *lower* HPWL and an unchanged aux-to-parent
median -- so it was not bought by trading wirelength.

**What moved it, in order of contribution:** deriving net weights for frequency
sources (6.7 -> 0.3 together with the rest), the per-part position search in
`feasibility.enforce_parts`, treating shield cans as exclusive in that search,
giving connector-vs-device ownership ties to the connector, and fixing the
can/standoff conflict that made one matched set unrepairable.

## Constraint enforcement -- partly solved

`bdgen/layout/feasibility.py` now runs as stage 5 of the pipeline. It answers
two questions legalisation never asked.

**Feasibility.** `best_gap` computes the closest a part can get to a locked
anchor without overlapping locked geometry or leaving the board, and `check`
classifies each proximity constraint. It found `U4 -> J2` at 10 mm genuinely
infeasible -- 13.57 mm is the best available once the shield cans are enforced,
blockers named -- confirming independently what had been established by hand.

**Repair.** `enforce` moves a violated constraint's free part to its best
position and displaces whatever movable parts were in the way. Unlike the three
attempts before it, this uses an exact position search rather than a gradient,
and every move is gated on the **full layout ruleset reporting no new error of
any kind**. That gate is what makes it work: it accepts moving Y1 to 0.48 mm
against a 6 mm bound, displacing 24 of U5's decoupling caps, and refuses the U4
moves because they would push a part into a mounting hole.

Result: `Y1 -> J7` is 0.48 mm on every seed where it used to be 10.3 mm and
varying. Overlap and off-board stay at exactly 0.000 mm2.

- [x] **`between` and `matched_distance` are now enforced too**, by
      `enforce_parts`: a per-part position search over every constraint that part
      appears in, scored with the rules' own measurement functions. `between`
      failed every seed before and passes on all three now.
- [ ] `[!]` **Joint two-part moves.** The one-part-at-a-time search has hit its
      limit twice, in the same way, and the provenance names it precisely:

          Y1 -> J7   failed: would introduce layout.courtyard_overlap
          Y1         skipped: could not displace U5
          U5         skipped: would introduce layout.proximity

      Y1 needs the position adjacent to J7, U5 occupies it, and U5 cannot move
      without breaking its own proximity bound. `best_gap` says Y1 can reach
      0.48 mm against its 6 mm bound, so the constraint is satisfiable -- just
      not by moving either part alone. The gate refusing both moves is correct
      behaviour, not a bug: a repair that trades one error for another is not a
      repair.

      The same shape blocks the last `matched_distance`. What is needed is a
      search over the *pair*: move U5 outward and Y1 into its place, scored and
      gated together. The real board resolves this exact contention the same way
      -- the VCXO sits hard against the SMA column at x 6.1..15.1 and the clock
      generator further in -- so a swap is both the mechanism and the right
      answer.
- [ ] **The repair runs the whole ruleset per candidate move**, which costs
      seconds. Fine at three or four moves; it will not scale to fifty. Needs an
      incremental check that re-evaluates only the rules touching the moved refs.
- [ ] **Displacing 24 decoupling caps is legal but not obviously good.** Overlap
      and rule errors say it is fine; nothing measures what it did to the
      aux-to-parent distances of the caps that moved. Measure before trusting.

## Layout rule failures, every seed

- [ ] **`layout.matched_distance` x1-2.** U46-J2 is 10.00 mm and U47-J3 is
      6.82 mm against a 1 mm tolerance, so the two DAC channels do not match.
      Much closer than it was -- 3.18 mm out against 8.42 and 16.80 mm before the
      anchors were retargeted from U4 to the output buffers that actually drive
      the SMAs -- but still failing. The legaliser problem above.
- [ ] **`layout.between` x1.** T1 sits 17.1 mm off the U5-U2 line against 15 mm,
      down from 32.5 mm. Two causes and both need fixing: the legaliser, and the
      fact that the constraint is not obstacle-aware -- the shield cans occupy
      the segment, so the requirement as written cannot be met even by a perfect
      legaliser.
- [ ] `[!]` **`test_placement_is_legal_and_inside_the_board` is marginal on part
      count.** It fails at 433 parts -- the legaliser leaves a part in
      `still_overlapping` even though final overlap is 0 -- and passes at 431.
      The margin is two 0402s wide. Either the legaliser's fallback needs to
      stop giving up, or that test needs to stop being a proxy for it.
- [x] **`Y1 -> J7` was called infeasible. It is not, and that mattered.**
      The hand analysis reasoned that J7's courtyard ends at x 3.99 while U5
      fills x 4.15-14.35, leaving Y1 nothing closer than 10.4 mm. It took U5's
      position as fixed when U5 is free to move. `feasibility.best_gap` puts the
      closest feasible position at **0.48 mm** against the 6 mm bound, and
      `feasibility.enforce` now puts Y1 there on every seed.

      Worth keeping as a note rather than deleting, because the wrong diagnosis
      cost more than the bug. "Infeasible" and "satisfiable but unmet" demand
      opposite responses -- rewrite the requirement, or fix the optimiser -- and
      several hours went into chasing seed variance as though it were noise. The
      variance was the symptom of a constraint the placer could satisfy and
      didn't, and Y1's total graph edge weight of 4.67 against 123.5 for U1-U7
      is why nothing else held it in place.

- [ ] **`layout.domain_separation` fires for real.** Analogue and power come
      within 0.2 mm (R32/R67) against a 15 mm target. Warning, not error, but it
      is a genuine finding rather than a threshold to relax.

## Analog front end

Captured this pass (D-018): six amplifiers, the tapped 1 M-ohm input attenuator,
DAC output stages with terminated complements. The topology is read off the
Koheron drawings; every part and every component value is ours.

- [ ] `[!]` **No anti-alias or charge-kickback filter** between the ADA4940 and
      the LTC2387-18. Standard practice and asked for in the ADC datasheet. The
      reference does not show one, so it was deliberately not invented -- but the
      converter still needs it.
- [ ] **The front end gives up 1.5 dB of ADC full scale.** The ADA4940 swings
      +-3.48 V of the converter's +-4.096 V, because its 7 V absolute-maximum
      supply forbids +5/-3.3 V and on 5 V/0 V with VOCM at 2.048 V the swing caps
      at +-3.56 V. Recovering it needs a different differential amplifier.
- [ ] **`RF_ADCn_EN` polarity is unverifiable.** It drives the ADA4940 `DISABLE`
      and the LTC2387 `PD`, both drawn active-low, but `ltc2387_18` carries no
      pin polarity so no rule can confirm the sense. The model needs polarity
      before this can be checked at all.
- [ ] **Confirm the DAC output is meant to be unipolar** -- 0 to +1.0 V into
      50 ohm with a +0.5 V mid-code offset. A current-steering DAC only sources
      one way and the reference shows neither AC coupling nor a transformer, so
      this follows from the drawing; it is still worth confirming against the
      instrument's published output spec.


## Card edge and the outline

- [ ] `[!]` **The card edge needs edge plating and a chamfer, and neither is
      emitted.** J10's 58 fingers now run onto the outline by design, which is
      what a card edge is; a board fabricated without plated, chamfered edge
      fingers there does not mate. The fab output has no way to say this.
- [x] **The 18 `copper_edge_clearance` DRC errors are gone.** KiCad 10 reports
      **0 violations** on the current emit. They were never diagnosed; the
      footprint-derived flush setback and the card-edge work between them
      resolved it. Recorded rather than deleted because an undiagnosed fix is
      not the same as a fix -- if they return, the cause is still unknown.

## Mezzanine partition

`examples/alpha15/alpha15_carrier.py` builds the carrier by transforming the monolithic
design: 112 parts move, 143 nets cross, two FX10A-120S carry them in 225 of 240
positions.

- [x] **`power.rail_parent_matches_wiring` written and registered.** Compares
      every rail's declared `parent` against the nets on its regulator's input
      pins. Zero false positives on both builds; fires on all four rails when
      the original defect is reintroduced. It immediately found two more: U20's
      LDO outputs `VDD_0V6_VTT` and `VDD_XCVR_VREF` declared parents of
      `VDD_1V2_DDR` and `VDD_1V8`, but both LDOs are supplied from the PMIC's
      own `LVIN` pin on 3.3 V. Reparented.

      One design note for whoever extends it: the first version matched input
      pins by substring including a bare `IN`, and reported the MCP16502's
      `nINTO` interrupt *output* as a power input. Prefix matching now, with an
      explicit not-input list.
- [ ] `[!]` **Keepouts are all exclusive; some should be height-restricted.**
      The SO-DIMM footprint's courtyard is 68.60 x 27.91 mm = 1914 mm2, and most
      of that depth is the *module envelope* rather than the socket. A SO-DIMM
      clips down parallel to the board a few millimetres above it, so
      low-profile parts can sit under it -- but every keepout the framework
      knows about is exclusive, so 1914 mm2 of board is reserved for nothing.
      .
      With the socket footprint corrected to the socket *body* -- 518 mm2
      rather than the module-side footprint's 1915 -- the carrier measures 25%
      less wirelength than the monolithic board, so this is no longer distorting
      the comparison. It is still unmodelled: nothing stops a 10 mm electrolytic
      being placed under a module with 4 mm of clearance. `Keepout` needs a
      `max_height_mm`, and parts need a height.
- [ ] **The mezzanine card itself is not modelled.** Only the carrier is. The
      far side of those 143 nets is a board nobody has drawn.
- [ ] `[!]` **The mezzanine socket is a 50% oversized substitution.** The part
      class is now right -- a Samtec MECF card-edge socket, a module standing in
      it, which is what the render shows and what "looks like a mini PCI-E"
      means. But MECF-70 is **94.02 mm** long and the measured strip is
      **62.5 mm**. At 1.27 mm pitch that is about 2x49 = 98 positions, not the
      140 MECF-70 provides.
      .
      Two consequences, both live. The 94 mm part is 92% of the board width, so
      it fights for space that the real 62.5 mm part would not -- it is what
      collided with the expansion card edge. And 140 positions understates the
      shortfall: against 98 the partition is short by more than the 53 currently
      reported.
      .
      Generate the measured footprint, the way the expansion card edge was
      generated: 2x49 at 1.27 mm, 62.5 mm of contacts. Then the geometry matches
      the render, the board is less crowded, and
      `layout.interface_capacity` reports the true shortfall instead of a
      flattering one.

## Routing

Gates proposed after a board passed "DRC" with fab-rule violations and an unfinished look (2026-12):

- [ ] `drc_gate.py` counts warnings by default, not only errors (the fab-blocking warning classes already fail
      `verify_board`; the gate should agree).
- [ ] Refuse a verdict when the board has no fab rule file beside it or the project's silk clearance is 0
      (KiCad then skips silk checks).
- [ ] Check every footprint's side against its pads' layers (a footprint declared on F.Cu with B.Cu pads is
      invisible to DRC and lands on the wrong side of the position file).
- [ ] Treat a schematic-parity net conflict as a failure, not a warning.
- [ ] Stub removal that checks connectivity after each deletion (blind deletion of dangling stubs opened a net).
- [ ] `route_metrics.py` targets (0 jogs, odd angles, acute and unmitred corners) as a routing-stage gate.
- [ ] `fab_outputs.py --vendor jlc`: a rotation-correction table for packages whose zero rotation in JLC's library
      differs from KiCad's (checked by hand in their DFM preview today).
- [ ] `fab_ready.py`: local fiducials near the finest-pitch parts, and paste-aperture checks for bare die and
      bottom-terminated parts (today only the global fiducial count is checked).
- [ ] Power-stage parasitic extraction as a tool (loop inductance from the routed copper into an ngspice deck);
      the `post-layout-analysis` skill describes it, nothing automates it.
- [ ] A generic, brief-driven practice review (current against width, hot and gate loops, switch-node area,
      Kelvin pairs, decoupling distance, test-point access); exists only as a design-specific script.

`bdgen/layout/route.py` exists -- A* over a multi-layer grid, rip-up and reroute,
via stitching, reference-plane awareness, net ordering by criticality. 51.7%
complete on this board.

- [ ] `[!]` **Not wired into the pipeline.** `pipeline.py` still ends at
      legalisation and its docstring says routing is unimplemented. Routing runs
      only if called directly.
- [ ] `[!]` **Fine-pitch BGA escape is the biggest failure cause.** The escape
      plan leaves 0.08 mm between via pads and a 0.18 mm grid cannot represent
      it. Wants a dogbone fanout generator on the package lattice, not a general
      router.
- [ ] **No differential-pair routing and no length matching.** `EXP_IOA/IOB` are
      properly `diff_pair`-tagged and the router ignores it. 62 LVDS pairs and
      the DDR4 byte lanes both need matched length; nothing does serpentines.
- [ ] **Every trace is 0.09 mm** where the impedance plan calls for
      0.13-0.19 mm.
- [ ] **`ddr4_addr` routes 0 of 27** because 58 LVDS nets take the board first.
      Decide whether LVDS really outranks a DDR4 address bus.
- [x] **Copper plane pours** -- done, D-045. Six plane layers, 55 365 mm2 of
      copper, `G36` region fills in every plane Gerber, DRC unmoved at 71.
- [x] **Pad-to-plane connection vias** -- done, D-046. 737 vias, 560 in pad and
      177 on a short stub; pads electrically joined to their own pour go 21 ->
      752 of 966, KiCad's uncapped unconnected count 1396 -> 671, `VDD_3V3`
      reach 47 -> 91 of 91, DRC unmoved at 71, completion unmoved at 57.7%
      because the stage runs after the last search.
- [ ] **169 plane-net pads still have no via**, and 82 of them are one part
      and one inequality: a 0.10 mm trace may sit 0.34 mm from a 0.40 mm ball's
      centre and a 0.20 mm drill needs 0.404 mm from a track, so U1's own
      escape traces forbid the via in the ball they pass (D-046). Fixing it
      means the fanout knowing about plane balls, or the router knowing a ball
      it routes past still needs a via -- and either trades against completion.
- [ ] **Nothing checks plane-via *ampacity*.** 43 vias on a 3.8 A rail is a
      connectivity result, not a current-density one.
- [ ] **The router's via-to-via spacing is 111 um under the vendor rule.**
      `route.RouteGrid.via_pitch_cells` and `fanout` both read PCBWay's
      `hole to hole clearance (different nets)` 0.5 mm as centre-to-centre;
      KiCad measures it **edge to edge**, so two 0.20 mm drills need 0.70 mm
      and both use 0.589 mm. `kicad-cli pcb drc --severity-all` reports **168
      `hole_to_hole` findings on the shipped board, all via-to-via**, at down
      to 0.57 mm between centres -- invisible to the `--severity-error` run
      every count in DECISIONS comes from. Found while measuring D-046, which
      enforces the correct number and adds none of its own. Fixing the router
      changes its via lattice and therefore every completion figure in D-044.
- [ ] **No 3W rule in the router.**
- [ ] **Pair stair steps are not tidied.** `tools/tidy_routes.py` gives impedance
      pairs the exact snap fixes only; redrawing a pair's grid steps needs both
      lines string-pulled together at their gap (knowledge/routing_practice.md).
- [ ] **The routing-practice checks are not rules.** Outer-layer run length,
      stair steps, overlap-only joints and loops on signal nets are measured by
      `tools/route_audit.py`, `tools/overlap_joints.py` and
      `tools/prune_loops.py --list`, not by the rule engine; wire them into
      `design-check` with the limits as rule parameters.
- [ ] **The tidy and move tools have no tests.** Run them on alpha15's routed
      board in `tests/` (counts before and after, DRC unchanged).
- [ ] **No teardrop step.** Teardrops are added by hand in KiCad as the last
      step; a scripted pass would make them part of the flow
      (knowledge/pcb_standards.md).

## Missing rules

- [ ] `layout.decap_distance`, `layout.decap_wrong_side` -- an assigned
      decoupling cap too far from its pin, or on the far face directly under it.
- [ ] `layout.switcher_loop_area` -- input-cap loop area on each DC-DC.
- [ ] `layout.diff_pair_skew`, `layout.return_path`, `layout.unrouted`.
- [ ] **`layout.trace_ampacity` is noisy.** 11 errors because power rails will
      be pours, not tracks. It must skip plane-served nets.
- [ ] **`power.bulk_capacitance` is one threshold for every rail** (4.7 uF). On
      a second design (2026-10) 10 of 26 rails failed it, nearly all correctly
      sized: LDO outputs (the LDO data sheet sets the minimum, often 0.47-1 uF),
      a VDDQ/2 reference, RC-filtered regulator signal inputs. Take the minimum
      from the source part (`Part.attributes`, cited) and by rail kind (ldo,
      reference, filtered input, load switch), 4.7 uF only as the fallback for
      switching regulator outputs.
- [ ] **Rail sources through series parts.** A rail fed through a current-sense
      shunt, an RC filter, a ferrite or a 0 ohm link has no power output pin on
      its own net, so `power.rail_source` cannot find its regulator. A design
      bridge solved it by walking through two-pin parts of 10 ohm or less, and
      inductors and ferrites; move that walk into the framework.
- [ ] **Output-pin types in imported symbols.** Regulator outputs typed
      `output` or `passive` instead of `power_out` (common in generated and
      vendor symbols) hide the power tree; the walk above uses pin names
      (VOUT, SW, LX) as the fallback.

## Reachability

- [ ] **No layout agent tools.** `bdgen/agent.py` exposes design and check
      tools; `cluster`, `place`, `legalize`, `route` are Python-only.
- [ ] **No layout CLI subcommands.** `bdgen place`, `bdgen route`,
      `bdgen layout`.
- [ ] **The emitter placement contract has no `side`.** Bottom-side placement
      cannot be expressed, let alone emitted.
- [ ] **The requirements file is not reachable from the CLI or agent tools.**

## Placement engines

- [ ] **Block placer: overflow targets.** A part whose owner is a balanced
      choice on a rail (a test point) can be sent far from its block when it
      overflows; target the block instead.
- [ ] **Block placer: a 2-board comparison as a test.** The private design's
      comparison (same floorplan, same blocks, same footprints) is the best
      evidence the placer works; an open example board with a declared
      floorplan should carry the same test here.

- [ ] **Orientation is optimised per component, independently.** A part's best
      angle depends on its neighbours' angles, which this cannot see.
- [ ] **The floorplan does not read the FPGA bank locations.** `floorplan.py`
      (D-048) gives every declared block a region and places the regions by
      inter-block cut weight and locked anchors, which is most of what was
      missing here. What it still ignores is that the SoC's bank geometry fixes
      *which side of the package* a block's nets come out of, so a block whose
      whole interface lands on bank 2 should sit on that side. The bank data is
      in the library and unused by the placer.
- [ ] **The floorplan cannot express an L-shaped block, or reserve a channel
      between two regions.** It is a slicing floorplan, so every region is a
      rectangle, and adjacency between heavily-connected blocks is achieved by
      minimising the cut rather than by leaving room for the wires to cross.
- [ ] **The floorplan is undone downstream, and only partly.** Region overhang
      on seed 0 goes 133 mm after global placement to 363 mm after legalisation
      and 557 mm after constraint repair, over 80 of 310 assigned parts. The
      free-space search now scores region overhang alongside distance and the
      legaliser's constraint step carries the term, which is what took it from
      405 mm to 363 mm; the rest is stage 5 moving parts to satisfy declared
      bounds, and some of that is correct rather than damage.
- [ ] **`graph.infer_domains()` has no `high_speed` domain.**
- [ ] **`legalize` can report a false `still_overlapping`.** Final overlap is
      0.000 and KiCad agrees, but `_free_space_search` can fail mid-flow for a
      part a later stage resolves, and nothing re-checks.
- [ ] **`utilisation_report.occupied_fraction` can exceed 1** because it counts
      end-launch bodies hanging off the edge. Cosmetic; exclude locked flush
      parts.

## Calibration against human boards

`bdgen/layout/benchmark.py` reads any `.kicad_pcb` into a `Layout`. Two boards
wired up, CF-Chef and HadesMicro.

- [ ] **Reconsider gating on `overlap == 0`.** HadesMicro, a shipped board, has
      29.24 mm2 of courtyard overlap from its library courtyards. Our gate is
      stricter than manufactured reality.
- [ ] **`routed / HPWL` is 1.40-1.63** on those boards. Use that, not a guess,
      when converting an HPWL estimate to copper length.
- [ ] **Two boards is not a validation set.** Every tuned constant is fitted to
      one design.

## Closed in the constraint-enforcement pass

Kept as one-liners because each is a class of defect, not a one-off, and the
class is what is worth remembering.

- [x] **`power.rail_parent_matches_wiring`** -- compares a rail's declared parent
      against the nets on its regulator's input pins. Found the 1650 mA
      misattribution, and two more on its first run.
- [x] **`layout.can_clears_mechanical`** -- a shield can may not sit over a
      standoff. The 0.900 mm2 overlap it catches was presenting as an unfixable
      3.18 mm channel mismatch two stages downstream.
- [x] **Connector-vs-device ownership ties go to the connector**, because the
      connector cannot move. Recovered R14/C137 and R21/C154 -- the 249k + 20 pF
      first tap of the 1 Mohm input attenuator, which sat on the SMA node owned
      by nothing.
- [x] **Frequency-source net weights are derived**, not enumerated. The output
      nets of any oscillator get 25.0 against the `default` 1.0 two of them had.
      Weight 25 and not the 80 first tried: the detuning argument behind 80 is
      right for a bare crystal and wrong for the oscillator *modules* this board
      uses, and a test caught it by 0.9% because the 80 was dragging a 784-ball
      BGA toward a 3.2 mm part.
- [x] **`feasibility.check`** -- decides infeasible against satisfiable-but-unmet
      for proximity. Contradicted a hand diagnosis on its first run.

## Reliability -- reducing the manual intervention

Sorted by what actually went wrong, not by what sounds important. Four of the
five classes below are mechanically checkable; only the fifth needs judgement.

- [ ] `[!]` **Invariant rules over facts stored twice.** Every bug that cost a
      manual investigation was two representations disagreeing while each looked
      fine alone: `Rail.parent` against the regulator input nets; placer
      board-relative against emitter page origin (77 DRC errors); rotation sense
      against KiCad transpose; courtyard offsets subtracted unrotated. Each needs
      a rule that compares the pair.
- [ ] `[!]` **A round-trip test.** `benchmark.py` already reads a `.kicad_pcb`
      back into a `Layout`. Emit, read back, assert equality within tolerance.
      That one test catches the rotation sense, the origin offset, the pad
      rotation and the courtyard offset -- four separate bugs, every one of which
      was found by a person instead.
- [x] **Feasibility analysis before optimisation** -- done for proximity, in
      `bdgen/layout/feasibility.py`, reported in `layout.provenance["feasibility"]`
      and in the pipeline summary. It earned its keep on the first run by
      contradicting a hand diagnosis: `Y1 -> J7` had been declared infeasible and
      is satisfiable at 0.48 mm. `between` and `matched_distance` are still
      undecided, because both depend on where unlocked parts end up.
- [ ] **Property-based tests over synthetic designs.** Every correct-by-luck bug
      was exposed by changing the data, never by the golden design: the
      largest-device anchor with no occupancy check, the connector fallback
      spreading centres instead of packing by width. Generate designs varying the
      largest part size, connector count and courtyard aspect, and assert the
      invariants -- no locked-locked overlap, everything inside the outline, every
      constraint either met or reported infeasible.
- [ ] **A metrics API that cannot report a single seed, and that reads its
      numbers from the rules.** Both measurement errors in this project came from
      a diagnostic recomputing something a rule already computes: a single
      favourable seed quoted as representative, and origin-to-origin distance
      reported as though it were the courtyard gap `layout.proximity` checks.

## Decisions to record in `examples/alpha15/DECISIONS.md`

- [ ] **D-010 and D-017 are stale.** D-010's title still says 113 x 108 mm; the
      board is 102 x 99 mm, measured from the STEP model. D-017 describes the
      expansion connector as a 2x29 header; it is a card edge.
- [ ] **The expansion connector is a card edge**, with the geometry measured off
      the assembly render, and what that implies for the outline.
- [ ] **Y1 is an ABLNO-V with pins 1 and 2 as Vc and GND**, not the reverse, and
      the footprint is the Abracon package, not the Fordahl one.
- [ ] **The mezzanine partition** -- which four roots move, why U20 goes with
      them, and why the shared rails are exported back rather than duplicated.
- [ ] **`spread0 = 0.0005`** in the global placer -- the one constant tuned
      rather than derived. Record the sweep.
- [ ] **Clustering defaults to `auto`** -- run Louvain and Leiden, keep the
      better modularity.

## Not in scope, stated so it is not rediscovered

Thermal simulation, signal-integrity simulation, panelisation, assembly
documentation, and any attempt to route the DDR4 interface to a timing budget.
