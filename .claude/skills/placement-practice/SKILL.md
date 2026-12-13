---
name: placement-practice
description: The checklist of standard PCB placement practice, with what bdgen can and cannot express for each item. Use before trusting a placement, when adding a layout rule or net weight, or when deciding whether a placement problem is a defect or a missing capability.
---

# Placement practice, and what this framework covers

## Even density is what a good board looks like, not what makes it route

Koheron's ALPHA15 assembly drawing shows parts covering essentially the whole
board with no bare regions; ours has visible gaps. The natural inference — our
congestion comes from uneven density — is reasonable, and measured on this
board it is wrong.

`Schedule.spread0` is the handle, and `pipeline.run` already exposes it:

| `spread0` | completion | density CV | bare bins |
|---|---:|---:|---:|
| **0.0005** (default) | **55.53%** | 0.52 | 4 |
| 0.08 | 49.74% | 0.49 | 2 |
| 0.30 | 47.89% | **0.48** | **2** |

Spreading works — CV falls, bare bins halve — and **completion falls
monotonically with it, 7.6 points** (D-073). Spreading buys even density by
making nets longer; routing demand rises faster than the extra room supplies
it.

Koheron's even density is an *outcome* of hand placement where each part sits
beside the one it serves, not a cause of routability. Copying the appearance
without the functional grouping copies the wrong half.

**Measure the placement stage you think you are measuring.** The first density
map read CV 1.21 with 11 bare bins and was computed with `stop_after="seed"` —
the seed placement, before global placement and legalisation. The real figure
is CV 0.52 with 4. Everything derived from the first map, including a
density-vs-failure correlation, was void.

## Why this exists

The optimiser was built objective-first. It implements the literature well --
weighted-average wirelength and a net-separation margin from Cheng, Ho & Holtz;
Louvain and Leiden clustering; RL_PCB-style local refinement; a PESA2
multi-objective placer. Those papers optimise *global* quantities and treat local
adjacency as constraints somebody else supplies.

Nobody supplied them. The result was a capable optimiser with an empty rulebook,
and it stayed empty for three reasons worth understanding, because they are the
reasons any framework like this will have the same hole:

1. **`DEFAULT_NET_WEIGHTS` is a net-*class* taxonomy, not a practice taxonomy.**
   `analog`, `rf`, `clock`, `ddr4_data`, `lvds`, `sgmii`, `default`, `power`.
   Nothing in that shape can say "this net joins an oscillator to the device it
   clocks" or "this net leaves the board through a connector". The failures below
   were pre-ordained by the table's shape, not by any bug.
2. **No reported metric could complain.** HPWL, overlap, density and net
   separation are all indifferent to whether a crystal sits 2 mm or 26 mm from
   its PHY. The board measured clean the entire time.
3. **Rules got added reactively, one per observed defect.** A checklist assembled
   that way is the union of what somebody happened to notice. Four separate
   adjacency classes were found in one afternoon, each by a person looking at a
   picture and asking why a part was over there.

So: work from this list, not from what looks wrong in the render. Anything marked
**missing** is a known hole, not an oversight to rediscover.

## How to read the status column

- **rule** -- a `bdgen/rules/` check reports it; a violation is an error or warning
- **derived** -- computed from the netlist and applied automatically, no
  declaration needed
- **declared** -- expressible in `examples/alpha15/*_layout.yaml`, but only if somebody
  writes it down for that board
- **missing** -- the framework cannot express it at all

---

## 0. Floorplan

The one item that is not a *practice* so much as the frame the practices sit in:
before any of the adjacencies below can be judged, each functional block has to
own a part of the board.

| Practice | Status | Where |
|---|---|---|
| Each functional block occupies a region of the board | derived + rule | `bdgen.layout.floorplan`, `layout.block_region`; blocks come from `metadata["schematic_blocks"]` expanded by recorded ownership (D-009, D-041), regions from recursive bipartition of the board |
| Heavily interconnected blocks adjacent | derived | inter-block edge weight is the bipartition's cut objective |
| Block cohesion measured and printed every run | rule + report | `provenance["block_cohesion"]`, `summary()["worst_block_radius_mm"]` |
| A part in no declared block | reported | `FloorPlan.unassigned`; placed unconstrained rather than given an invented home |
| Each BGA's ball field closed on the other side, except to its own decoupling, a clamshell partner on the same bus or a card standing above the board; feasibility judged by sites, not area density | rule | a `Keepout` (`bdgen/layout/blocks.py`) on the other side per BGA field, `Block.under_bga` for the decoupling; `knowledge/placement.md` |
| **Blocks placed to suit the routing channels between them** | **missing** | the cut objective makes them adjacent; nothing reserves a channel |
| **Region shapes other than rectangles** | **missing** | slicing floorplan, so L-shaped blocks are not expressible |
| Repeated channels placed identically | declared | `Block.copy_of` (block placer): matched by connectivity (`match_copy`), same-size boxes; see `knowledge/placement.md` |
| **Repeated channels routed identically** | **missing** | route the template's critical nets, then copy its copper: not built yet (KiCad's multichannel repeat-layout can do it by hand) |

**Why no netlist objective could have done this.** `graph.build(ignore_power=
True)` drops rail and plane nets, so a regulator and its output capacitor -- who
share only a rail -- and every one of the 329 owned support parts have no edge
at all in the graph both clustering and `cost.cohesion_cost` read. The `power`
block spanned 98 x 91 mm of a 102 x 99 mm board and every reported metric was
clean. See D-048.

## 1. Connectors and mechanical

| Practice | Status | Where |
|---|---|---|
| Every connector on the edge the enclosure expects | declared + rule | `edge_groups`, `layout.edge_assignment` |
| Opposed groups really opposite | rule | `layout.edge_groups_opposite` |
| Edge group fits the edge it claims | rule | `layout.edge_group_fit` |
| End-launch pads set back from the outline | derived | `constraints._flush_setback` |
| Card-edge fingers reach the outline | derived | same, inverted for `card_edge` parts |
| Standoff and mounting-hole clearance | rule | `layout.keepout` |
| Declared areas do not overlap each other | rule | `layout.declared_features_disjoint` |
| Shield cans clear of mechanical features | rule | `layout.can_clears_mechanical` |
| Interface has enough contacts for its nets | rule | `layout.interface_capacity` |
| Mating and insertion volume above a connector | partly derivable | `enclosure_height_mm - height_mm`; no dedicated per-connector rule yet, only the flat ceiling check |
| **Cable bend radius and strain relief** | **missing** | |
| Fiducials | rule | `layout.fiducial_coverage`, see section 7 |
| **Tooling holes, panel rails** | **missing** | |

## 2. Power

| Practice | Status | Where |
|---|---|---|
| Input-stage regulators at the power entry | declared | `U21/U22/U31 -> J1`; **not derivable**, see below |
| LDO/linear regulator near the load(s) it serves | declared (auto) | `constraints.auto_load_proximity()`; **not derivable**, see below |
| Decoupling at the pin it serves | derived | ownership + the association cost term |
| Decoupling loop distance checked, not just placed | rule | `power.decap_distance`; pad-to-pad against a generic per-role guideline, explicitly **not swept or fitted** -- see the rule's own constant for why that distinction is stated rather than hidden |
| Aux stays with its parent through legalisation, not just global placement | rule + partial | `legalize._pull_to_parents`; found via the carrier build specifically -- U28's own decoupling group stayed within 2 mm of it at global placement, then legalisation evicted U28 alone 73 mm across the board to resolve overlap and left the aux behind, capped at a **25 mm** pull-back radius that could never reach that far. Radius now defaults to the board diagonal. Fixed the general case (carrier's worst-bucket aux count 18 -> 11, median 8.04 -> 7.29 mm); **U28's own group is still stuck at ~90 mm** even with an unbounded radius, because no legal spot exists for it within reach of wherever U28 landed -- the real defect is that the eviction search moved the *parent*, not the small aux parts around it, and moving the parent that far is a much bigger position change than the problem needed. That eviction-quality question is not fixed here. |
| Rail parent matches the wiring | rule | `power.rail_parent_matches_wiring` |
| Declared rail *kind* matches the part that sources it | rule | `power.rail_kind_matches_source`; six ALPHA15 rails declared `dcdc` while sourced by an ADP7118 **LDO**, which silently exempted them from `rail_tree`'s dropout check *and* from `auto_load_proximity` -- the check only runs for `ldo`/`linear`, so mislabelling a linear part as a converter turns two other checks off |
| Large supply rails poured, not left to the router | rule | `power.rail_copper_path`; see D-052 |
| Declared loads fit each rail's budget | rule | `power.budget` |
| Track width carries the declared current | rule | `layout.trace_ampacity` (noisy: see TODO) |
| **Switcher input-loop area** | **missing** | the highest-value missing power rule |
| **Bulk capacitor before the switch, not after** | **missing** | |
| **Thermal spreading of dissipating parts** | **missing** | no power-dissipation field |
| **Feedback node kept away from the switch node** | **missing** | |

**Why the input stage is declared and not derived.** A power-input net is a
star: `VIN_12V` touches the jack, three converters and their input capacitors.
Weight is the wrong instrument for a star, because it pulls a dozen parts in
contradictory directions. The point-to-point supplies *are* derivable precisely
because they are not stars -- at most four active members.

**Why LDO-to-load is declared too, for a different reason.** This one *was*
tried as a derived net weight first (`cost.supply_nets()`, still in the file,
deliberately unapplied) and withdrawn: U33 (`VDD_1V0_PHY`) stayed 62-72 mm from
its load across three weight settings, and U28 (`VDD_3V3_DAC`) got *worse* when
the weight was raised. Not a star-net problem this time -- these rails have one
or two members, same shape as the input stage -- but a shared-graph problem:
`graph.build()` reads the same `net_weights` table clustering runs on, so
raising the edge also raises the cohesion of the 28-part power cluster it sits
inside, and one edge cannot outvote the cluster its own members belong to.

Declaring it sidesteps the mechanism that defeated the weight, because
`feasibility.enforce()` searches *position*, not cluster membership, after
clustering has already happened. `constraints.auto_load_proximity()` reads
`design.rails`/`design.loads` and generates the declaration automatically, so
it is derived in content and declared in mechanism -- and it works: on this
board, every rail with 1-4 declared loads now measures under its bound,
verified by `layout.proximity` rather than a one-off script.

**Where the boundary sits.** Only regulators on the *input* rail belong at the
entry. Everything downstream belongs at its load. A rule pulling every regulator
to the jack would place the low-noise LDOs as far as possible from the converters
they exist to keep quiet.

**This paragraph used to end by saying `VDD_5V0_ADC` "feeds ten parts and is
correctly left alone". That was wrong, and it was the most expensive sentence
in this file.** Measured on the shipped placement: its LT3045 sat **72.6 mm**
from its loads (max 87.2) and the rail's pads spanned **54% of the board**. An
LT3045 is bought for ultrahigh PSRR *at the point of use*; 72 mm of copper
after it puts back what it removed, on the supply feeding a 15-bit ADC's front
end. Three things that generalise:

- **A count is the wrong discriminator; one anchor cannot contradict itself.**
  The objection behind `AUTO_LOAD_MAX_ACTIVE` -- "a proximity bound would pull
  one regulator toward contradictory positions" -- is about emitting a bound to
  *every* load, which is what the few-load path does. The many-load case needs
  a different **shape**, not exclusion: one bound, to the largest load by pin
  count. `constraints._cohesive_anchor` does that, guarded by how many
  functional blocks the loads span (`MAX_ANCHOR_BLOCKS`, 4) rather than by how
  many loads there are. Requiring *one* block was tried first and rejected the
  very case it exists for: `VDD_5V0_ADC`'s ten loads sit in `adc_ch0`,
  `adc_ch1` and `reference`, which together *are* the analogue front end.

- **A point-of-use regulator inherits its input stage's position.** U26 was at
  the power inlet because it is fed from `VDD_6V0` (U31), which is correctly
  declared within 15 mm of J1. So the whole 12V -> 6V -> 5V_ADC chain finished
  at the entry and the *cleaned* rail travelled 72 mm. When you anchor an input
  stage, check what it drags with it -- the constraint you wrote is on one part
  and the consequence is on the chain.

- **Anchor to something small.** Declaring `U24 -> J10` moved
  `VDD_N3V3_EXP`'s median only 70.8 -> 67.3 mm, because J10 is a 90 mm edge
  connector and "within 16 mm of J10" localises nothing. An anchor whose own
  extent exceeds the bound is not an anchor.

Measured as a controlled A/B, `MAX_ANCHOR_BLOCKS` 0 against 4, same seed:

| rail | anchor off | anchor on |
|---|---:|---:|
| `VDD_5V0_ADC` | 72.6 mm, 54.1% of board | **18.0 mm, 13.4%** |
| `VDD_2V5_ADC` | 17.5 mm, 7.9% | **7.9 mm, 2.8%** |
| `VDD_3V3_DAC` | 11.6 mm, 2.1% | **9.5 mm, 1.4%** |
| `VDD_3V3_CLK` | 11.4 mm, 6.2% | 11.3 mm, 6.1% |
| routing completion | 59.45% | 57.53% |

**One anchor improved three rails.** Moving U26 out of the `power` block freed
room for the other analogue LDOs to settle closer to their own loads -- worth
knowing before attributing each rail's improvement to its own constraint.

Cost, stated because it is real: 1.92 points of completion. Putting the
regulator where the noise argument requires takes board area from the router.

**Judge a rail by its spatial extent, not its pad count.** The plane-net
classifier uses pad count (`>= PLANE_NET_NODES`), and it is the reason 13 rails
were competing for 6 plane layers and fragmenting each other (D-052). Measured
per rail as a fraction of the board, five of the six LT3045 outputs need no
plane at all -- `VDD_2V5_REF` 1.0%, `VDD_3V3_DAC` 2.1%, `VDD_1V0_PHY` 5.1%,
`VDD_3V3_CLK` 6.2%, `VDD_2V5_ADC` 7.9% -- they want a local pour around the
load. The one that did not fit that pattern was not a plane problem; it was
this placement defect wearing a plane problem's clothes.

## 3. Clocks and frequency sources

| Practice | Status | Where |
|---|---|---|
| Oscillator adjacent to the device it clocks | derived | `cost.frequency_source_nets()`, weight 25 |
| Tuning network at the VCXO, not at the DAC | declared | `R39/C177 -> Y1` |
| Clock generator near the ports it drives | declared | `proximity` |
| Clocks away from the analogue chain | rule | `layout.domain_separation` |
| **Crystal load capacitors adjacent to the crystal** | **missing** | ownership covers it only if the capture recorded it |
| **No clock trace under an unrelated part** | **missing** | routing -- height data exists now (`ctx.height`), the router does not |
| **Clock ground return kept local** | **missing** | |

Weight the *output* pins only. A VCXO's control voltage has the opposite
requirement: weight it like a clock and the loop filter gets dragged into the
oscillator instead of the other way round.

## 4. Analogue and RF

| Practice | Status | Where |
|---|---|---|
| Converter close to the connector it drives | declared | `proximity`, RF nets at weight 60 |
| Matched channel lengths | declared + rule | `matched`, `layout.matched_distance` |
| Analogue and digital domains separated | rule | `layout.domain_separation` |
| Shield can contents pre-placed inside their can | derived | `seed.preplace_cans()` |
| High-impedance input network at its connector | derived | connector-wins ownership |
| **Guard traces and guard rings** | **missing** | |
| **Kelvin sensing on a reference** | **missing** | |
| **Keep-out under an inductor** | **missing** | |

## 5. Digital interfaces

| Practice | Status | Where |
|---|---|---|
| PHY or bridge at the connector it drives | derived | `cost.port_nets()`, weight 25 |
| ESD array at the connector, ahead of the device | derived | port nets + ownership |
| Level translator between the two domains it bridges | declared | `between` |
| **Differential pairs placed as pairs** | **missing** | tagged in the netlist, unused by the placer |
| **Length matching within a bus** | **missing** | routing |
| **Termination at the receiving end** | **missing** | |

## 6. Assembly and test

| Practice | Status | Where |
|---|---|---|
| Consistent orientation within a footprint family | rule | `layout.orientation_consistency` |
| Courtyard clearance honoured | rule | `layout.courtyard_overlap` |
| Everything inside the outline and margin | rule | `layout.outside_board` |
| Footprint corresponds to the part it belongs to | rule | `layout.footprint_package` |
| Test point access | rule | `power.test_points`; checked against `TestPoint:` footprints on the rail's own net, skipped above 6 members (a fan-out, not a single measurement point) |
| **Polarity marking visible after assembly** | **missing** | |
| Component height for enclosure fit | rule | `layout.enclosure_height`, `bdgen.layout.height` -- see below |

## 7. Manufacturability

None of this is routing-stage DFM (mask dams, thermal reliefs, copper balance)
-- that's out of scope until the autorouter produces a real result, which it
hasn't yet (0.5% completion on the one attempt). This is the placement- and
footprint-stage DFM that's already relevant, because two of the connectors
built this session (`Card_Edge_2x29_P2.54mm_ALPHA15`, the SO-DIMM fingers) are
gold-finger edges, and gold-finger boards carry fab requirements no generic
courtyard or clearance rule expresses.

| Practice | Status | Where |
|---|---|---|
| Consistent orientation within a footprint family | rule | `layout.orientation_consistency` (cross-referenced from section 6) |
| **Chamfered/beveled contact edge on a card-edge connector** | **missing** | pad geometry is generated; the finish is not |
| **Hard/immersion gold on finger contacts, not HASL** | **missing** | plating spec has no home anywhere in the design |
| **Solder-mask keepout around finger contacts** | **missing** | |
| **Panel break line does not cross a contact edge** | **missing** | a ragged break on the SO-DIMM or card-edge fingers causes intermittent socket contact; ordinary v-score/mouse-bite tolerance does not apply there |
| **Pick-and-place nozzle and reflow-shadow clearance** | **missing** | height data exists now; no shadow-radius figure has been sourced from a real process, so no threshold is declared rather than inventing one |
| Fiducials for optical alignment | rule | `layout.fiducial_coverage`; counts `Fiducial:` footprints against a minimum of 3, does not yet check local fiducials near the fine-pitch BGA specifically |
| Bottom-side part must survive a second reflow pass | rule | `layout.bottom_side_thru_hole`; flags any through-hole footprint on the bottom side rather than modelling a mass threshold nobody has measured -- see the rule's own docstring for why |

**Polarity marking visible after assembly** is the one item still listed as
missing in section 6 -- a DFM item as much as an assembly item, not
duplicated here.

**Confirmed by the first real fab package (D-035).** Assembling `out/fab/`
turned three of the above from theoretical gaps into stated blockers: the card
edge `J10` reached the package with **no hard-gold and no bevel instruction**,
so built as submitted the fingers arrive as soft ENIG with a square edge;
`layout.fiducial_coverage` reports **0 declared** against a minimum of 3, so
there is no optical alignment at all; and `J10` has no pick-and-place row --
correct, it is board copper rather than a component, but an assembler
cross-checking BOM against CPL will flag it, so say so in the package. Plating,
bevel and selective-plating boundary have no home anywhere in the design yet;
that is the missing capability, not a per-board oversight.

---

## The height model, and what it still does not cover

Built: `bdgen.layout.height` (a package-family table, provenance-tagged
`declared` / `table` / `unknown`, never silently 0.0-as-fact) and
`LayoutContext.height` (per-instance, checking a `declared` override before
the cached table value, so one instance's known height never leaks onto
every sibling sharing its footprint). `layout.enclosure_height` checks every
placed part against a board's declared `enclosure_height_mm`, and warns
separately when a part's height could not be resolved at all rather than
silently skipping it. On the ALPHA15 board, all 431 parts resolve (415 by
table, 16 needed new table entries added alongside this).

Two of the four originally-named use cases turned out to already be
resolved by an earlier fix, not by this one: the SO-DIMM socket's 1914 mm2
courtyard and the carrier's apparently-worse wirelength were both the
module-outline-as-courtyard bug, fixed when the fingers-only/socket-only
footprints were generated. A height model would have caught the same defect
a different way, but it was not what actually fixed it.

**Deliberately not built, and why:**
- **No-tall-parts-under-a-module / standoff clearance.** `CourtyardOverlap`
  and `KeepoutRule` stay exclusive-only. Height data would let a rule permit
  overlap when the shorter part fits under the taller one's standoff, but
  that needs a second number (clearance-under-body, not just height) that
  nothing in this codebase captures yet, and the motivating case for it was
  the already-fixed footprint bug above -- so this waits for a real
  motivating case, not a hypothetical one.
- **Pick-and-place/reflow-shadow clearance.** Needs a shadow-radius-per-
  height-difference figure from an actual process, which nothing here has
  measured. Inventing one would be exactly the mistake this project's own
  retrospective warns against -- a plausible-looking constant with no
  recorded conditions, the same failure `calibration.py` exists to catch.
  Wait for a real number before checking against one.

## When a placement looks wrong

Check in this order. The first two cost seconds and explain most cases.

1. **What is the net worth?** `K.net_weight_for(design, name, ctx.net_weights)`.
   Four adjacency classes were broken on this board because the nets sat at
   weight 1.0 against 60 for the declared RF nets.
2. **What is the part's total edge weight?** Y1's was 4.67 against 123.5 for the
   SoC-to-DDR edge. A part the placer has been told is worthless gets placed as
   though it is, and its position varies wildly between seeds.
3. **Is the constraint feasible?** `feasibility.check()` distinguishes
   infeasible from satisfiable-but-unmet, which need opposite responses.
4. **Is it on this list at all?** If it is marked missing, the placement is not
   wrong -- the framework cannot express the requirement, and adding a
   one-off constraint hides that.
5. **Do two requirements contradict each other?** U30 sat 0.2 mm from U6
   against a 15 mm domain bound, and no search could have fixed it:
   `auto_load_proximity` puts a regulator beside its load, and U30's *only*
   load is U6. When a part is pinned by one requirement and repelled by
   another, the requirements are the defect. Check the classification before
   the placement -- here an LT3045, a linear regulator, had been filed under
   `power` alongside the switching PMIC.
6. **Which frame is the number in?** The placer works board-relative; a
   coordinate read out of a `.kicad_pcb` carries `BOARD_ORIGIN_MM` (+25 mm on
   both axes) and cannot be compared against a declared bound, region or
   outline without converting first. And when a measurement collapses two axes
   into one, check the one you dropped -- D-034 retracted D-033 because a pad
   pitch had been read off sorted X coordinates while the two rows sat 2 mm
   apart in Y, reporting 0.3 mm for a real per-row pitch of 0.6 mm.
7. **Read the stage's own return value.** `_pull_to_parents` reported
   `improved_mm: -854.36` -- a net *loss* -- on every run for the whole life of
   a bug that stranded decoupling 50 mm from its part. The number was in
   provenance the entire time and nothing asserted on it.

## Two traps in the legaliser, both about association

**A part can be both aux and parent.** Every regulator on this board is: aux to
the load it feeds, parent to its own output bulk. The pipeline also feeds
declared `Proximity` into the same attraction term as aux ownership, so the
forest is larger than `ownership_pairs` suggests. Anything that walks it must
order by **depth, roots first** -- ordering by size pulls the children to the
parent and then moves the parent away, and the children never move again.

**Relocating a part is association-blind unless you make it otherwise.** The
free-space fallback puts a part in the nearest hole in the board. For an aux
part that is exactly what `_pull_to_parents` exists to undo, so a displaced aux
must search around **the parent it serves**, not around the spot it was pushed
out of. Measured on the monolithic board: doing this took the p90 aux-to-parent
distance from 47 mm back to 36 mm, and with the ordering fix as well, to 11 mm.

**Prefer evicting the cheap part.** Overlap resolution used to relocate
whichever part it happened to be searching for, which meant a regulator with a
decoupling group attached could be flung 73 mm to the first empty gap. Score
candidate positions by cost -- courtyard area times distance, plus what
evicting each blocker costs -- rather than by distance alone.

## Functional hierarchy is the placement lever that works here, including where it looks wrong

Measured on the ALPHA15 (D-089, D-094). The design declares 12 functional
blocks naming 74 parts; `floorplan.expand_blocks` follows
`attributes["decouples"]` transitively and reaches **428 of 470**. Each block
gets one rectangle sized by its members' courtyard area, and `region_cost` is
one-sided — a part pays for overhang and nothing inside.

| floorplan | completion | impedance |
|---|---:|---:|
| all 12 blocks | **68.16%** | **88/129** |
| without the `power` block's region | 64.21% | 71/129 |
| no floorplan at all | 56.05% | — |

**A block whose region looks absurd may be the reason the rest routes.**
`power` holds 137 parts and gets a 41 × 43 mm corner, while its regulators
must sit near the loads they feed — and the corner reads as bare in a rendered
board. Removing it costs four points: those 137 parts need almost no routing,
and the region keeps them out of the signal-dense middle. The empty patch was
the floorplan working.

## Placement levers on an FPGA board, ranked by what they actually bought

| lever | effect |
|---|---:|
| functional blocks on vs off | **+12 points** |
| `power` block keeping its region | **+4 points** |
| placement seed (13 sampled) | **7.4-point spread** — lottery, screen by routing |
| hub's decoupling moved to the back, in place | +4 nets, +6 impedance |
| optimal pin swap inside every bank | 2.1% wirelength — nothing |
| re-assigning interfaces between free banks | 5.3% wirelength — nothing |
| `spread0` raised so density bites | −2 to −4 points |
| routing-driven feedback (boost failed nets' weight) | −12 nets, −7 impedance |

Two things to carry. **The FPGA's internal assignment does not matter** — the
package is 23 mm across on a 102 mm board and a bank's balls are contiguous,
so where a signal lands on the die is swamped by where the part at the other
end sits. And **boosting the failed nets' placement weight backfires**: the
placer minimises *total weighted* wirelength, so 121 boosted nets dominate and
stretch the 259 that were routing fine.

## No cheap measure of a placement predicts its routability

An estimator whose supply is measured rather than modelled — build the
`RouteGrid` (pads, courtyards, keepouts, fanout; no routing) and count free
cells and legal via sites — beats RUDY, whose supply model ignores via
keepouts and saturates. It still does not predict: best rho 0.571 against
completion over seven placements, sign flipping against the impedance-class
count. Across those placements `via_sites` spans 65.08–65.38% while completion
spans 65.0–69.5%. **Placements differ in where the room is, not how much**, and
no scalar over bins carries that. Screen by routing.

## On a through-via board, place for via sites, not just for channels

Every through via takes a site on every layer, so a dense part's escape depends on via sites next to its
pins, which only placement can leave free. On a 14-layer through-via board the last open connections were
all sealed at an end while the fields they crossed were about 35% full. When placing:

- [ ] each signal pin of a BGA, QFN or fine-pitch connector has a via site within 1 mm (dog-bone or in-pad),
      counted on the placed board, before routing starts;
- [ ] no part on the other side sits over a pad that may need an in-pad via;
- [ ] passives on long single-ended nets have a via site per pin;
- [ ] decoupling and pull banks are spread so their fan-out vias do not fence the IC they serve.

See `knowledge/placement.md` and `knowledge/routing_completion.md` ("The last twenty").
