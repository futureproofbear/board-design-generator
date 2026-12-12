<!-- doc: title="Placing and routing a board" status=draft date=2026-12-01 owner=futureproofbear -->
---
name: pcb-place-route
description: Cluster, floorplan, place, legalise and route a bdgen design into a real .kicad_pcb, and interpret what comes back. Use when working on bdgen/layout/, when a placement looks wrong, when adding a layout constraint or rule, or before trusting any placement metric.
---

# Placing and routing a board

## Default: block-first placement (`bdgen/layout/blocks.py`)

For a new board, start here, not with the optimiser below:

1. Write the floorplan: one rectangle per functional block (side, main part, anchor `c n s e w nw ne sw
   se`), keep-outs (with a height limit where low parts may enter, e.g. under a card), mounting holes,
   and for a BGA a `support_block` on the other side for its decoupling. As data:
   `plan_from_dict({...})` (every key checked) or `Block`/`Keepout`/`BlockPlan` directly.
2. `layout, rep = place_blocks(design, plan, board)`. Seconds, deterministic.
3. Read `rep.summary()`, `rep.blocks` (fill, parts inside, strategy) and `rep.overflow`. An overflowing
   block is a floorplan finding: move or resize blocks and run again.
4. Look at it: `render_svg(layout, ctx, plan, side, member)` per side. Show the pictures to the person
   before going further.
5. Acceptance measure, every run: `rep.pin_distance` (support part pad to the pin it serves). Judge
   placement on it, not on area or wirelength.

Under a BGA, give the decoupling block `under_bga=(BGA refs)`: its parts keep every fan-out via site of
another net free (two-pad parts on the via grid, a pad on a site of their own net), and
`bga_site_conflicts()` measures any layout on it. If parts then overflow, the block is too small for
decoupling that leaves the balls an escape: enlarge it. Not yet in it (TODO.md): overflow targets for
test points on rails.

## Routing: three steps (FRAMEWORK.md step 5)

1. `bdgen.layout.critical.classify(design, plane_nets, extra, exclude)` -> the nets to route by hand,
   each with its reason; `report_md()` for the person. Route them (by hand, or DDR by its own script) and
   lock them in KiCad.
2. Freerouting, locally, in batches, on the rest only: never a step-1 net, never a net with locked copper.
3. `tools/route_cleanup.py BOARD.kicad_pcb` (KiCad's Python): mechanical cleanup on unlocked copper,
   connectivity checked; then hand the person its review list (angles, jogs, via-heavy nets).
4. The connections still open (knowledge/routing_completion.md): sort them by kind (pairs, transceivers,
   plane nets, rails, signals) and by escape state (does each end's copper reach a via?) before routing.
   Then prune redundant plane ties, fan out the stuck ends with small vias, maze-route the slow nets with
   rip-up, take up what dangles, and verify every pass on a copy: no new DRC findings, the open count down
   per net, no pair or transceiver track changed. Leave pairs to the pair router or the person. Write to
   the person's board only with the editor closed, no lock file, and the board's hash unchanged since the
   last write. Make single hand-style fixes (a via and its tie, a moved capacitor) with
   `tools/board_edit.py`: it adds each via with its track and reloads the result to check the nets.
   For a boxed-in pin, follow "Boxed-in pins: the order of fixes" in knowledge/routing_completion.md:
   `tools/via_site.py` names what blocks the via sites; then the small via, a bigger pocket
   (`board_edit.py movept`/`viasize`), moving or flipping the part (`tools/fit_part.py`, `board_edit.py
   flip`), or removing it (`tools/part_remove.py`, which lists the copper left behind as operations).
   Supply and decoupling ties: check the islands of every pour the tie crosses, and of VTT, that every
   termination pad is on one island (knowledge/ddr4_routing.md).

## The optimiser pipeline (optional: refining inside blocks, research)

`bdgen/layout/` decides **where things go**. `bdgen/backends/kicad_pcb.py` writes
the board and lets KiCad judge it. Keep that split: the placer optimises, the
emitter and DRC verify, and neither is allowed to grade its own homework.

```
requirements (design.yaml)  ─┐
schematic netlist ───────────┴─▶ cluster ─▶ seed ─▶ floorplan ─▶ global ─▶ legalise ─▶ route
                                    │         │         │           │          │         │
                              Louvain/    anchors +  one region  NS-Place  relative-  A* +
                              Leiden      spectral   per block   descent   position   rip-up
                                                                                        │
                                                                      .kicad_pcb ◀──────┘
                                                                           │
                                                                   kicad-cli pcb drc
```

## Driving it

```python
import sys; sys.path.insert(0, "examples/alpha15")
from alpha15_polarfire import build
from alpha15_layout import alpha15_constraints
from bdgen.layout import pipeline

design = build(package="FCVG784")[0]
layout, ctx, graph, part = pipeline.run(
    design, iterations=140, ns_pairs=800, seed=4,
    constraints=alpha15_constraints())
print(pipeline.summary(layout))
```

`stop_after=` one of `cluster`, `seed`, `global`, `legal`, `constraints` to
inspect a stage. Floorplanning has no stop point of its own -- it runs inside
`seed`, because it consumes the locked placements that stage produces.
`floorplan=False` reproduces the pre-D-048 flow on a design that declares
`schematic_blocks`; a design that declares none is unaffected either way.
Then emit and let KiCad judge it — **always in this order**, because DRC run
without the project file uses KiCad's defaults, not the design's rules:

```python
from alpha15_stackup import alpha15_stackup, impedance_plan, ESCAPE
from bdgen.backends import kicad_pcb as KP
stack = alpha15_stackup()
KP.write_project(design, stack, "out/b.kicad_pro", impedance_plan(stack), ESCAPE)
KP.write_pcb(design, stack, "out/b.kicad_pcb",
             placement=pipeline.to_placement(layout))
KP.drc("out/b.kicad_pcb")
KP.render("out/b.kicad_pcb", "out/top.png", side="top")
```

## Functional blocks need a floorplan, and no netlist objective can supply one

`graph.build(ignore_power=True)` drops every rail and plane net, which is right
at the level of individual components -- a 200-node ground net says every part
is adjacent to every other part. The consequence is that **a regulator and its
output capacitor share only a rail, and a decoupling capacitor's only two nets
are a rail and GND**, so the entire power section and all 329 owned support
parts enter the optimiser with *no connectivity signal at all*. Measured on the
shipped board: the `power` block's 110 parts spanned 98 x 91 mm of a 102 x 99 mm
board, and no weight on `cohesion` could have changed it, because the clusters
that term reads are computed from the same graph.

`bdgen/layout/floorplan.py` (stage 2b) reads the decomposition the design
already declares for the schematic -- `metadata["schematic_blocks"]` expanded by
`attributes["decouples"]` -- slices the board into one rectangle per block by
recursive bipartition, and adds a **one-sided** containment penalty. Three
things about it are worth carrying to another board:

- **A region is a bound, not a target.** Nothing pays for being deep inside its
  rectangle, so wirelength and association still decide the arrangement and
  blocks stay tight. Keep it that way — but note the regions turned out to be
  what makes *spreading* affordable rather than an argument against it: with
  them in place, `spread0=0.08` gains 1.96 points and tightens cohesion (D-049),
  where D-047 measured the same value losing four without them. The bound and
  the spreading compose; a term that filled the regions itself would not.
- **A block's cohesion can be set entirely by its region size.** `power` is the
  case: `ignore_power=True` leaves its parts with no connectivity signal, so
  nothing else holds it together. Slicing partitions the whole board, so region
  areas are *relative* — removing one block from the set grew `power`'s
  rectangle 1251 → 2120 mm² and measurably spread it. Changing the block set is
  never local.
- **`SCHEMATIC_BLOCKS` is a page grouping, not a floorplan.** Taken literally it
  puts every LDO in `power`, and the requirements file separately declares those
  LDOs at the loads they feed. Stage 5 then drags them out of the power region
  and total overhang goes 96 mm -> 2046 mm. `follow_declared_proximity` moves
  the `a` of every crossing `Proximity(a, b)` into `b`'s block first. This is
  D-021 restated for regions.
- **Report block cohesion every run.** `pipeline` puts it in
  `provenance["block_cohesion"]` and `summary()["worst_block_radius_mm"]`. The
  defect was invisible for the life of the project because nothing printed it,
  and HPWL, overlap, density and net separation are all indifferent to it.

## Frequency sources are the tightest adjacency on the board

Weight an oscillator's output net above the RF nets, and check it as a
constraint as well. On the ALPHA15 the default table valued these nets between
1.0 and 4.0 while the declared RF nets sat at 60.0, and two of them --
`ETH_XTAL_IN` and `USB_XTAL_IN` -- were net class `default` at **1.0**. The
placer therefore had no reason to keep a 25 MHz crystal near the PHY it clocks,
and did not.

**Where to put it, and a mistake worth not repeating.** The first attempt put
it at 80, *above* the RF nets, arguing that an oscillator's load capacitance is
part of its tuning so a long net detunes it. That argument is correct for a bare
crystal with external load caps and wrong for everything on this board: Y1
through Y4 are oscillator modules with internal drivers and buffered outputs, so
their output nets are not part of any resonance.

The real reasons are EMI, edge integrity, and crosstalk costing jitter on every
derived signal rather than one bit error. Real, but worth less than the analogue
path they would interfere with. 25 sits above the generic `clock` class at 12 and
below RF at 40-60.

`test_placement_beats_a_random_layout` caught the 80 by going 0.9% over its
threshold, and the reason is instructive: the swept-up nets included
`ETH_REFCLK_P/N`, so the weight was pulling a 784-ball BGA toward a 3.2 mm
oscillator, at the expense of every other net that BGA touches. **A weight that
has to drag the largest part on the board is making a claim it cannot support.**

It is also nearly free to weight heavily. These are two-pin nets with one
consumer, so there is no competition for the position -- unlike a bus, where a
high weight drags dozens of parts into a fight.

**Derive it, do not enumerate it.** `cost.frequency_source_nets()` finds parts
whose library key or MPN marks them a frequency source and returns the nets on
their *output* pins only -- not the supply, and not a VCXO's tuning input, which
has the opposite requirement (weight the control voltage like a clock and the
loop filter gets pulled into the oscillator instead of the other way round).
Every board has frequency sources and the requirement is identical on all of
them, so a requirements file that must list each one will eventually miss one.

**Symptom to recognise.** A part with almost no graph weight wanders across
seeds, and the variance reads as placer noise. Y1's total edge weight was 4.67
against 123.5 for the SoC-to-DDR edge. When a part's position varies by tens of
millimetres between seeds, check its edge weight before suspecting the
optimiser: the placer may simply have been told the part does not matter.



## Four classes of part that must be near something

Every one was found the same way -- by measuring where a part actually landed --
and every one was the placer faithfully serving an objective that had been told
the net did not matter. None was a placer defect.

| Class | Belongs at | Measured before | After |
|---|---|---|---|
| frequency source | the device it clocks | Y4 26.4 mm from its PHY | 0.3-6.1 mm |
| interface device | the connector it drives | U17 58.8 mm from its micro USB | 6.0-6.8 mm |
| point-to-point supply | the load it feeds | U33 65.4 mm from the PHY on a **1.0 V** rail | derived, weight 18 |
| input-stage regulator | the power entry | U21 47.3 mm from the barrel jack | declared at 12 mm |

**Three of the four are derived, and share a shape:** a net with few members,
where weighting is cheap because nothing else competes for the position.
`cost.frequency_source_nets()` (weight 25), `cost.port_nets()` (25) and
`cost.supply_nets()` (18) do it, so no requirements file has to enumerate them.
The thresholds matter: `port_nets` takes nets with at most 5 nodes and
`supply_nets` at most 4 *active* members, both to keep distribution rails and
buses out.

**The fourth cannot be derived that way, and the reason is worth knowing.** A
power-input net is a star: `VIN_12V` touches the jack, three converters and their
input capacitors. Weight is the wrong instrument for a star -- it pulls a dozen
parts in contradictory directions -- so the input stage is *declared* instead, at
`U21/U22/U31 -> J1`.

### Where the boundary sits, because getting it wrong makes the board worse

Only regulators on the **input** rail belong at the power entry. Everything
downstream belongs at its load. A rule pulling every regulator to the jack would
put the low-noise LDOs as far as possible from the converters they exist to keep
quiet.

**And do not assert which side of that line a part falls on without measuring.**
This skill previously claimed U29 was "exactly where it should be" at 60 mm from
the jack, on the reasoning that it feeds `VDD_3V3_CLK` and therefore belongs at
the clock block. It was 25.1 mm from U5 and 45.0 mm from Y1 -- not at the clock
block at all. The argument was right and the conclusion was wrong, because
nobody checked the second half.

### The symptom that identifies all four

A part sits somewhere with no apparent reason, and its position varies between
seeds. Before suspecting the optimiser, look at what the net is worth:

    K.net_weight_for(design, 'ETH_XTAL_IN', K.DEFAULT_NET_WEIGHTS)   # was 1.0

against 60 for the declared RF nets. Then look at the part's total edge weight in
the component graph -- Y1's was 4.67 against 123.5 for the SoC-to-DDR edge. A
part the placer has been told is worthless will be placed as though it is.


## Requirements are data

They live in the design's `*_layout.yaml` (for the example, `examples/alpha15/alpha15_layout.yaml`), read by `bdgen.layout.spec.load()`.
Schema is in that module's docstring. Sections: `board`, `edge_groups`,
`opposite`, `regions`, `anchor`, `matched`, `between`, `domain_separation`,
`net_weights`.

Every key is validated and unknown keys are **errors**. That is the point — a
requirements file that silently does nothing because of a typo is worse than no
file, because the placer then optimises an objective the author believes has a
constraint in it. It earned this on its first run by catching `TCXO_AC`, which
is not a net (`TCXO_AC_RET` is).

`spec.check_against(cons, ctx)` reports requirements naming parts the design
does not contain. `layout.edge_group_fit` reports the same, so ignoring one does
not lose the finding.

## Reading the output

| Metric | What it means | Watch for |
|---|---|---|
| `hpwl_mm` | unweighted, comparable to the literature | a good number on an illegal layout means nothing |
| `weighted_hpwl_mm` | what the placer minimises | |
| `overlap_mm2` | courtyard overlap, **same side only** | must be 0 before emitting |
| `outside_mm2` | excludes locked placements by design | `outside_incl_locked_mm2` has the raw figure |
| `net_separation` | Cheng's margin term; routability proxy | lower is better; not a router |
| `assoc_median_mm` | aux part to the pin it serves | under ~4 mm; 11 mm means the term is off |
| `matched_worst_spread_mm` | worst channel mismatch | |
| `cohesion_mm` | distance to own functional cluster | |
| `region_overhang_mm`, `region_outliers` | how far the floorplan was not honoured | 8-11 parts of 310 on this board; 0 means no floorplan ran |
| `provenance["block_cohesion"]`, `summary()["worst_block_radius_mm"]` | mean radius and span per functional block | the primary floorplan measure; `board_features` is artwork, not a circuit, and reads ~47 mm however good the placement is |
| `utilisation_report` | occupied fraction + smallest outline | tells you whether to spread or shrink the board |

Then the rules: `standard_ruleset().run(design, {"layout": layout,
"layout_ctx": ctx, "constraints": cons})`. Twenty-five `layout.*` rules; they are
skipped, not failed, when no layout is in the context, because a design without
a layout is not a design with a bad layout.

## What a clean run does not mean

**Placer metrics can be blind to real errors.** Every defect found while
building this was invisible to the check that should have caught it:

- **Pad rotation.** A pad's `(at x y angle)` third field is absolute; the
  emitter never wrote it, so quarter-turned parts shorted against themselves.
  0° and 180° are unaffected, and nothing had ever emitted a rotation. A grid
  with all 359 parts 40 mm apart went 0 → 611 → 0 → 612 violations at
  0/90/180/270°.
- **Coordinate origin.** The placer works board-relative; the emitter draws the
  outline at page (25, 25). A uniform translation changes neither wirelength nor
  overlap, so no metric could see it — only 77 `copper_edge_clearance`
  violations. Always hand off through `pipeline.to_placement()`, and **state
  which frame a number is in before comparing it to anything**: a coordinate
  read back out of a `.kicad_pcb` is 25 mm from every bound, region and
  outline the requirements file declares. Frame- and coordinate-mixing is the
  most repeated bug class here — D-030's Y1 false match, D-032's mirrored
  analogue chain, and one more since.
- **Rotation sense.** KiCad's footprint angle is the **transpose** of the
  textbook matrix (counter-clockwise on screen, screen y down). The textbook
  form displaces any part whose courtyard is offset from its origin by *twice*
  that offset. `geometry.transform` and `cost.PlacementState._rot_terms` must
  stay identical; they are the same equation twice.
- **Connector orientation.** Only visible in a render. An end-launch footprint
  rotated 0 on a left edge puts its body *on* the board pointing inward:
  geometrically legal, DRC-clean, unbuildable. Render and look.

**So: emit, run DRC, and render, every time.** `schematic_parity: 0` is the one
that matters most — KiCad independently confirming every net is what the
schematic says. `unconnected_items` stays high until routing lands; do not
suppress it.

## Legalisation destroys declared constraints, and stage 5 puts them back

Legalisation is a separate stage with a **different objective**: it optimises
"no overlap" and knows nothing about what the design asked for. Every declared
constraint measured shows the same signature.

| Constraint | Global placement | After legalisation |
|---|---|---|
| aux to parent | 2.72 mm | 10.82 mm |
| `between` | 0.31 mm | 12.77 mm |
| matched skew | improving | 10.14 mm |

**Three attempts to fix this inside legalisation failed.** Two were repair passes
nudging parts along a gradient; the third folded the constraints into a combined
objective, where 299 association pairs outvoted a single `between` term and made
it *worse* (23.65 → 23.91 mm). The lesson: averaging a specific requirement into
a general cost loses the requirement.

`bdgen/layout/feasibility.py` runs as stage 5 and does it differently. Three
things make it work where the gradient did not:

1. **An exact position search, not a gradient.** For each violated constraint it
   computes the best position outright, over both orientations on a lattice,
   against locked geometry and the exclusive shield-can regions.
2. **Scored with the rules' own measurement functions.** Not lookalikes. See the
   next section -- this is where it went wrong twice.
3. **Every move gated on the full ruleset reporting no new error of any kind.**
   Not "the metric I am optimising improved" -- *no rule got worse*. That gate is
   the whole safety property: it accepts moving Y1 to 0.48 mm against a 6 mm
   bound and refuses the U4 moves that would push a part into a mounting hole.

Errors on the ALPHA15 went 6.7 → 3.0 with this, at identical HPWL and identical
aux-to-parent median. **Do not add a fourth gradient repair pass.**

Still not enforced: `matched_distance` to inside tolerance in every case, and
`between`. Both need joint moves of two parts rather than one.

**It is slow.** Each candidate costs a walk over every pad on every shared net,
and each accepted move re-runs the ruleset. Fine at three or four moves; it will
not survive fifty. The fix is an incremental check that re-evaluates only the
rules touching the moved refs, not a bigger budget.

## Infeasible, tight, or merely unmet -- these need opposite responses

A placer given a contradictory requirement does not report the contradiction. It
minimises a cost with no zero and returns whatever the last stage happened to do,
which **looks like seed noise and gets read as seed noise**.

- **Infeasible** -- no position exists against locked geometry. The requirement
  is wrong, or the fixed geometry it competes with is wrong. Weight tuning cannot
  help. `U4 → J2` at 10 mm is this: 16.52 mm is the best available once the
  shield cans are enforced and treated as exclusive.
- **Tight** -- a position exists with little slack, so legalisation will probably
  take it away.
- **Satisfiable but unmet** -- an optimiser failure. `Y1 → J7` at 6 mm is this:
  the closest feasible position is 0.48 mm.

`feasibility.check()` decides this for proximity in milliseconds. **Ask it before
theorising.** `Y1 → J7` was diagnosed as infeasible by hand -- the reasoning took
U5's position as fixed when U5 is free to move -- and several hours went into the
seed variance before anyone asked whether the requirement could be met at all.

**Symptom to recognise:** a part whose position varies by tens of millimetres
between seeds. Check two things before suspecting the optimiser: whether the
constraint is feasible, and what the part's graph edge weight is. Y1's total edge
weight was 4.67 against 123.5 for the SoC-to-DDR edge -- the placer had been told
the part does not matter.

## Never reimplement a rule's measurement

Three wrong numbers in this project came from a diagnostic computing its own
version of something a rule already computes correctly:

| Reported as | Actually was | Cost |
|---|---|---|
| a 3-seed mean | one favourable seed | repeated wrong claims about error counts |
| a courtyard gap | origin-to-origin distance | "Y1 is 71 mm from J7" when the rule measured 10.3 |
| a matched-distance spread | courtyard gap, not pad-to-pad | a repair reporting penalty 3.8 → 0.0 that fixed nothing |
| decap distance "median 5.8 mm, 0.9% within 2 mm" | origin-to-origin again | drove a whole placement redesign on a problem 2x smaller than reported |

The last one is worth spelling out, because it happened *after* this section
was written. `power.decap_distance` uses `_pad_distance`. A diagnostic used
`math.hypot` on footprint origins, which for a 0402 beside a 25 mm BGA
includes ~12.5 mm of the BGA's own body before either pad is reached:

| measure | median | mean | worst | within 2 mm |
|---|---:|---:|---:|---:|
| origin-to-origin | 5.78 | 7.80 | 30.92 | 0.9% |
| `_pad_distance` (the rule) | **2.82** | 3.57 | 21.02 | **19.1%** |

Against a 3.0 mm core guideline the real median is *inside target*. The
reported version made decoupling look like the board's worst defect; it was
not. Block cohesion was, and that measurement was sound -- so the redesign was
still worth doing, but for one of the two reasons given for it.

The measures genuinely differ and the difference is not cosmetic:

- `layout.proximity` → `_box_gap`, **courtyard edge to courtyard edge**
- `layout.matched_distance` → `_pad_distance`, **closest pad-to-pad on a shared
  net**
- `layout.between` → `cost.between_distances`, **point to segment on courtyard
  centres**, with `t` clamped by the bias

So: import the rule's function and call it. `feasibility.true_penalty()` does
exactly that, and exists because `part_penalty()` -- the cheap proxy -- got it
wrong. The proxy is still there to produce a shortlist and is explicitly not
trusted for the decision.

## Measure it, and check the axis you did not check

D-033 concluded that J14 could never give every contact an escape via, on any
seed, because its pads step 0.3 mm against a 0.57 mm minimum via pitch. D-034
retracted it. The pitch had been measured by collecting every pad's **X**
coordinate, sorting the unique values and reading consecutive gaps -- which
merges the socket's *two rows*, at y = -1.0 and y = +1.0 mm. Per row the pitch
is 0.6 mm, exactly three grid cells: legal, with zero margin. Two pads 0.3 mm
apart in the merged view sit 2.0 mm apart in the axis that decides whether a
via fits.

The wrong answer was not merely conservative -- it closed off the right fix. A
hard geometric ceiling says stop; a margin-of-zero corridor says the router's
lack of congestion history is the problem, which is a search-quality question
with a real remedy. The signature that should have given it away was already in
the data: every seed missed a *different* net, which is contention at capacity,
not a hard block.

Two habits follow. **Read the constants from the object that uses them** --
D-034 loaded the real `RouteGrid` for the actual placement and checked pins
119/121/123 at cells 158/155/152, rather than recomputing pitch from the
footprint file. And when a measurement collapses two dimensions into one,
say so out loud, then check the one you dropped.

## Measure across seeds, not on one run

Seed noise here exceeds most effect sizes. Two examples that cost real time:

- The refinement agent measured a 0.9 pp seed-to-seed spread in HPWL
  improvement, against a 0.23 pp difference between the variants being
  compared -- so the single-seed comparison was meaningless.
- Rule-error count on the ALPHA15 is **5** averaged over seeds 0/1/2 and **3**
  on seed 4. Fixing on one seed for reproducibility is right; quoting its
  result as representative is not.
- A subagent reported "layout errors 4 → 2" from a single seed at 120
  iterations while the 3-seed mean at 60 was 6.7. Neither number was wrong;
  only one of them was a result.

Use three seeds and report the mean. `pipeline.run(seed=...)` is deterministic
per seed. **Pair them.** Comparing arm means across different seed sets throws
away the variance the seeds share; the same seed in both arms turns a ±2.4 point
cloud into a per-seed delta. D-049's result is only visible paired: 5 wins, 1
tie, 1 loss over seven seeds, mean +1.96, where the raw means overlap heavily.

## A negative result is scoped to the configuration it was measured in

This is the most expensive mistake in this file, because it does not look like a
mistake — it looks like knowing the answer already.

D-047 swept `spread0`, found spreading cost **4 points** of routing completion,
and concluded the empty board space was not worth filling. Correct, and properly
measured. `floorplan.py`'s header then cited it to close the question: *"a
floorplanner that spread the board would be re-running an experiment that has
already been answered."*

D-047 ran **before the floorplanner existed**. It spread a placement in which
nothing bounded a block, so every block smeared and every net lengthened. Adding
the region term reopened the question, and the file that reopened it was the file
citing the old result to refuse the experiment. Measured again, the sign flips:
56.72% → **58.96%**, starved band 0.096 → 0.136, cohesion *tighter* (D-049).

So when a stage is added or a term changes, the negative results whose mechanism
that stage touches are no longer results. Two checks that catch this:

- Ask what the failed experiment's *mechanism* was, then ask whether anything
  since then acts on that mechanism. D-047's mechanism was "spreading lengthens
  every net because nothing holds a block together." The floorplanner is
  literally a thing that holds blocks together.
- Never let a code comment be the authority on a measurement. Comments record
  the configuration at the time of writing and do not expire. Re-run it.

The hypothesis that felt smarter was also wrong, and cheaply: spreading blocks
*as units* should lengthen only inter-block nets. `cost.hpwl_per_net` says
**73.5%** of wirelength already crosses a block boundary, so that is the same
mechanism, not an alternative. Three minutes of decomposition beat an hour of
implementation — and the decomposition was only trustworthy because it summed to
`cost.hpwl` exactly (12069 both ways). A decomposition that does not reconcile
with the total is measuring something else; my first attempt read footprint
origins and came out 21% high.

## A threshold that fails after your change is evidence about your change

Two tests broke when I excluded board features from the floorplan. I was one
edit away from moving both thresholds. Investigating instead found the
mechanism: slicing partitions the **whole** board, so dropping 12 blocks to 11
shared out the freed 1363 mm² and grew `power`'s region 1251 → 2120 mm² — and
`power` is the one block whose cohesion *is* its region size, because
`ignore_power=True` leaves its parts with no connectivity signal at all.

Then the premise turned out to be false: `floorplan.py` already excludes locked
parts from `of_ref`, so the fiducials were never being reported. The warning
named **TP1**, a free test pad legitimately outside its region — and I had
diagnosed the whole thing from the block *name* in the message without reading
which ref it blamed. Everything was reverted; the fix was a no-op with a wrong
story attached.

Read the refs a finding names before theorising about the finding.

## Traps in the cost model

**Weight both stages or neither.** Net importance must go into
`graph.build()` *and* the placer. Weighting placement alone moved the AD9747
from 78 mm to 66 mm from the connectors it drives, because clustering had
already decided it belonged with the FPGA — 32 bus nets against 2 analogue
outputs. `ctx.net_weights` is set before stage 1 for this reason.

**`local_cost` must weight nets too.** The rotation and side sweeps use it. Left
unweighted, orientation gets decided by raw net count while position is decided
by importance, and the two disagree — the DAC faced the FPGA with its output
pads on the far edge from the connectors they drive.

**A matched-distance penalty must reference the set minimum, not the mean.**
Referencing the mean makes equality just as cheap to reach by lengthening the
short path, and lengthening is cheaper because nothing resists it. Measured: the
two DAC outputs went from 15.6/23.2 mm to **53.9/64.0 mm** and became no more
equal.

**Spreading during global placement is a trap — for wirelength, and only
without regions.** Driving overlap to zero before legalisation gives the *worst*
legalised wirelength: 15 234 mm against 9 183. `Schedule.spread0` defaults to
0.0005 with the full sweep in the docstring. Collapse, then legalise.

That measurement is on **legalised HPWL, with no floorplan**, and both
qualifiers matter. D-049 raised `spread0` to 0.08 *with* the region term and
routing completion went **up** 1.96 points over seven paired seeds while
wirelength rose only 4.4%. So the trap is real for the objective it was measured
against, and the wirelength penalty is real either way — what changes is whether
that penalty buys anything. Do not carry this bullet across to routing
completion, which is what the board is actually judged on. See the section above
on negative results being scoped to their configuration.

**Asymmetric bounds fight a matched set.** `U4→J2 max 8` with `U4→J3 max 12`
pulls directly against equality. If two pairs are `matched`, give them equal
`max_mm`.

## Adding a constraint

1. Add the field to `bdgen/layout/constraints.py`.
2. Teach `bdgen/layout/spec.py` to read and validate it.
3. Add a `layout.*` rule that **fails** when it is violated.
4. Add a cost term, or state plainly that it is checked and not enforced. A
   declared constraint with no cost term will simply fail; that is honest but
   not finished.
5. Prove the rule fires on a deliberately broken declaration *and* goes quiet on
   a good one — `rule-auditor` discipline. Flip an edge in the YAML and confirm.

## Benchmarking against a human

`bdgen/layout/benchmark.py` reads any `.kicad_pcb` into a `Layout` so a human
layout can be scored with the same cost functions. Two boards are wired up
(CF-Chef, HadesMicro). Useful calibration from them:

- **routed copper / HPWL is 1.40–1.63** — the real conversion from estimate to
  copper.
- **a shipped human board has 29.24 mm² of courtyard overlap.** Gating on
  `overlap == 0` is stricter than boards people actually manufacture.
- a random shuffle scores HPWL 3.08×, crossings 15.4×, overlap 1874× the
  human's, so the metrics do discriminate.

## Choosing a placer

`analytic` (gradient) is the default and the best. `evolutionary` (PESA2) loses
by 22 % HPWL for 15× the runtime, winning only on overlap — it is there because
it returns a Pareto front and because Ngo's evidence favours PESA2 at cluster
scale, not because it wins here. `refine` (RL_PCB formulation, CEM policy, not a
trained network) gives about −6 % HPWL on an already-legal layout in ~7 s.

Note the RL_PCB objective **as published damages this design**: run with its own
weights it improves HPWL 4.7 % while dragging 104 decoupling capacitors away
from their parents. The aux-to-parent term has to be folded in.

## What actually moved the numbers

Four techniques paid, and the reasons generalise beyond this board.

### Declaring beats optimising, and it is not close

The single sharpest signal in the whole project. Per functional block, mean
radius of its members on a 102 x 99 mm board:

| block | parts | radius | held by |
|---|---:|---:|---|
| `rf_dac` | 33 | **5.9 mm** | declared constraints |
| `soc` | 84 | 18.5 mm | optimiser |
| `reference` | 16 | 26.3 mm | optimiser |
| `power` | 110 | **37.7 mm** | optimiser |

`power` spans 95.9 x 90.0 mm -- the entire board -- while the one declared
block is tight. The cause is structural: `graph.build(ignore_power=True)`
drops rail and plane nets, so a regulator and its output capacitor share no
edge at all and the placer has *no signal* about them. Where the answer is
known, declare it in `alpha15_layout.yaml`; do not hope a weight discovers it.
`RETROSPECTIVE.md` reached the same conclusion from the other direction: "a
soft weight can only win where nothing else is pulling".

### Work in millimetres where the margin is smaller than a grid cell

The BGA fanout (D-044) succeeded because it does **not** use the router's
grid. At 0.8 mm ball pitch the escape via clears a 0.4 mm ball by 0.366 mm
against a 0.354 mm requirement -- **12 µm** of margin. The router's cell model
is a bounding box on a 0.19 mm lattice and rejects every legal site. Same
lesson as the frame errors elsewhere: quantisation that is harmless at one
scale decides the answer at another. Result: 195 of 195 connected balls
escaped, mean completion 50.6 % -> 55.9 %, every seed improved.

### Pick the policy by measuring the alternatives, then record the losers

Both stages that landed cleanly did this, and the rejected options are the
useful part of the record:

* **Pours** -- unfilled zone plots nothing (0 `G36`); `--check-zones` fills
  only inside one exporter run and leaves the board file bare; hand-written
  `filled_polygon` with no clearance subtraction gives **660** DRC errors
  against 71. KiCad's own `ZONE_FILLER`, spliced back, gives 0 new.
* **Plane vias** -- in-pad only joins 574 pads, stub only joins 714 but necks
  191 stubs to 0.10 mm, both tiers globally joins **752**, and interleaving
  them per pad drops to 688.

### A negative result is a deliverable

Four levers were tried against the routing gap and three failed. Recording
them stopped each being retried:

| lever | outcome |
|---|---|
| BGA dogbone fanout | **+5.3 points** |
| spreading the placement, **with** floorplan regions (`spread0` 0.08) | evens occupancy *and* **+1.96 points**, cohesion tighter (D-049) |
| Freerouting via DSN/SES | 3x the copper for the same connectivity, 257 DRC errors vs 71, 84 min/pass -- **worse** |
| spreading the placement, **no** regions (`spread0` 0.08) | evens occupancy, costs **4 points** (D-047) |
| moving U1 off board centre (y 40/32/24) | every arm worse, HPWL +17..24%, starved band unmoved (D-049) |
| more rip-up rounds | 61.1 % -> 58.0 % (D-030) |

Note the Freerouting and no-regions-spreading rows were the *intuitive* ones.
Both were measured because a plausible mechanism is not evidence.

**And rows 2 and 4 are the same lever with opposite signs.** That is the point
of recording the configuration alongside the outcome: the negative result was
correct when measured and stopped being correct when stage 2b landed. A table of
outcomes without configurations becomes a table of prohibitions.

### Do not use net separation as a routability proxy on this board

It is the Cheng, Ho & Holtz metric this project cites for "50 % fewer vias and
79 % fewer design-rule violations", and in the `spread0` sweep it **improved**
(142 -> 184) while completion **fell** (55.85 % -> 51.88 %). The hulls really
are better separated; it just does not predict what this router can finish.
Score placement experiments on completion.

## Trace width and the lattice are one decision, not two

The grid pitch defaults to `trace + clearance`, which is exactly the legal
spacing of two `trace_mm` traces — so on that lattice such a pair is adjacent
cells and each trace costs one cell. **That identity is the only reason a
one-cell reservation is correct**, and it breaks the moment anything is routed
at another width.

`RouteGrid.half_span(w) = ceil((w/2 + clearance/2)/pitch - 0.5)` gives the
cells either side of a centreline a trace must own; two traces `r1 + r2 + 1`
cells apart are then always at least `(w1 + w2)/2 + clearance` apart. The
search erodes its free mask by the span, `commit` dilates the claim, and
**terminals are exempted** — a wide trace necks down into its pad, which is
what a hand layout does for the same reason.

On the shipped 0.19 mm lattice, *every* impedance width rounds to r = 1: a
0.1456 mm trace spends 0.57 mm of spacing to enforce a 0.24 mm rule.
Completion 53.89% → 37.53%. `pitch_for_widths` halves the pitch against the
narrowest class (0.1178 mm) and recovers most of it — 48.79%.

So the honest cost of impedance-correct copper on this board is **about five
points of completion**, not sixteen. The sixteen was quantisation.

Two things to carry:

- **A swept optimum is not a rule.** Completion across pitch is not monotonic
  (0.21 mm scored *worse* than both 0.19 and 0.19's half) because the dominant
  effect at this resolution is whether pads land on cell centres. Keep the rule
  that has a reason; note where the sweep agrees.
- **A shortcut valid at one pitch is a bug at another.** `half_span` returned 0
  for `width <= trace_mm`, true only while `pitch == trace + clearance`. Once
  the pitch was overridden, two 0.10 mm `power` traces in neighbouring cells
  left 0.0178 mm against a 0.09 mm rule. The general formula already yields 0
  at the default pitch — the shortcut bought nothing.

Width alone is not impedance. Per-class **layer** assignment is not
implemented: 0.1807 mm gives 100 ohm only as an L3 stripline, and the router
puts it wherever it fits. Differential pairs are routed as independent
single-ended nets — right width, wrong coupling.

## Before blaming the router, check the frames

A router bug and a coordinate-frame bug look identical from the DRC report:
both present as `shorting_items` and `clearance` on copper that has no business
being where it is. They are told apart in one step — compare the bounding boxes
of Edge.Cuts, the footprints and the tracks in the emitted file (`verify.frames`).

On this project the answer was the frame, and the router was innocent: 199
`shorting_items` and 313 `clearance` came entirely from footprints written
25 mm off the board (D-056). Four router hypotheses were measured and disproved
first. Run the cheap cross-artefact check *before* the expensive investigation.

## A poured plane connects nothing until something drops vias into it

Thirteen nets on this board are poured onto inner plane layers; their pads are
on the outer layers. With no plane-via stage the pour is a sheet the board
cannot touch, and it shows up as two findings that look unrelated to each
other and to the cause:

- `isolated_copper` at KiCad's 199 cap, and
- the uncapped no-copper list naming `VDD_3V3` (95 pads), `VDD_1V8` (71),
  `VDD_2V5` (71) — correctly, because that check counts segments, vias and
  arcs, not zones. **A pour with no via genuinely is no copper to the pads.**

Turning the stage on, *after* the search:

| plane vias | completion | isolated_copper | via_dangling |
|---|---:|---:|---:|
| off | 47.99% | 199 (at cap) | 199 (at cap) |
| after | 47.99% | 49 | 7 |
| first | 34.58% | — | — |

It is free after the search — a pad-to-plane via needs no channel — and costs
50 nets before it. Read the *composition* of the no-copper list, not its
length: it barely moved (205 → 196) while every power rail left it.

## Scaling a stage 3x tests every invariant it touches

Enabling plane vias took the board from ~500 vias to 1599 and immediately
produced 14 `hole_to_hole` and one `holes_co_located`, **all via-to-via on a
single net**. Two separate gaps, both of which had existed all along and
neither of which had ever been dense enough to fire:

1. `via_window` excluded *other* nets' via centres and exempted the net's own
   completely, so two vias of one net could share a cell. The comment above
   `DEFAULT_HOLE_TO_HOLE_MM` claimed the grid "already honours [the same-net
   rule] for free, because `viak` records which net owns a keepout cell and a
   via of that net is allowed inside it" — which describes *waiving* the rule,
   not honouring it.
2. Even fixed, the grid only learns of a via at `commit()`, after the whole
   spanning tree is built, so two **branches of one net** still placed vias
   0.24 mm apart. `_astar` now takes the net's own placed via sites and
   dilates them out of the via mask; `route_net` refuses a second drill on a
   cell that already has one.

14 → 4 → **0**, and co-located 1 → **0**.

The pattern to carry: **a rule can be documented as enforced, in prose, right
above code that does not enforce it** — and it survives precisely as long as
the design stays too sparse to produce a counterexample.

## The router has to know current, not just impedance

Trace width came from the net class's impedance plan, and `power` has no
impedance row — so every non-plane rail was emitted at the grid's 0.10 mm,
which carries **0.61 A** in 1 oz copper at a 20 °C rise. IPC-2221 for the
rails this board carries as tracks:

| rail | budget | needs | got |
|---|---:|---:|---:|
| **VIN_12V** | **3000 mA** | **0.90 mm** | 0.10 mm |
| VDD_5V0_EXP | 1300 mA | 0.28 mm | 0.10 mm |
| VDD_6V0 / VDD_3V3_EXP | 1000 mA | 0.20 mm | 0.10 mm |

**No rule could have caught this and no DRC can see it.** 0.10 mm is a legal
width; current is not in the board file. `route(net_widths=...)` and
`widths_for_rails()` put it in as a width, which is what made it checkable.

Two traps found on the way:

- `net_width` was built over `ctx.routable_nets`, which **excludes plane nets
  by definition**. VIN_12V is a *declared* plane net that nothing poured, so
  it arrives as an "unpoured extra" — and was the one net the width logic
  could not see. Anything keyed on `routable_nets` misses those; give them
  their own entries.
- Widening it worked, and then it **failed to route** (9 cells at the 0.1178
  lattice). That is the honest answer: a rail that does not route shows in the
  unconnected count, a rail at a fifth of its width is an invisible thermal
  failure, and 3 A does not belong on a trace here at all. The fix was to pour
  it (D-068).

## Corridor width is set by the widest net, and it gates through-hole parts

`_fanout_corridors` carves `max` over every class and net width. When VIN_12V's
0.90 mm entered that max, corridors went to 9 cells and the last three JTAG
nets — still failing at J11 after the corridor fix of D-065 — routed.

So the binding constraint on every through-hole part's pins is corridor width,
and it had been set by the *narrowest* trace on the board. When a through-hole
part's pins fail with "no path" on pads a reachability check calls reachable,
check the corridor before anything else.

## A rule written for one geometry, applied to another, is a rule that says no

`grid.via_legal` requires a via pad to clear every other net's pad envelope.
It is correct for a via in open copper. Applied to a BGA escape via — which
sits *inside* the ball it escapes, ringed by other nets' balls at 0.8 mm — it
forbids every escape there is, and the fanout stage went from +2.1 points to
`ddr4_data` 1/18 while nominally on (D-074).

The fix was not to drop the test but to name the one term that does not apply.
`via_legal(in_pad=True)` waives the pad-envelope dilation and keeps the
hole-to-hole, same-net drill and routed-copper terms — which were precisely
the rules the stage had been breaking (24 `hole_to_hole` under the DDR BGA).
Result: 56.32%, 18 DRC errors all waived, up from 55.53%.

When a legality test rejects everything a stage produces, the question is
*which term*, not *whether*. One term was geometry-specific; the rest were the
point.

## The negative results, so nobody re-runs them

Every router-side lever has been swept on seed 3 with the full configuration.
None moves completion up from the defaults:

| lever | swept | best | default | record |
|---|---|---:|---:|---|
| search budget / window | 16× / 3× on the final grid | 9 of 193 recovered | — | D-069 |
| within-class order | short / long / pins | short (55.53) | short | D-073 |
| pairs first | on / off | off | off | D-073 |
| spreading (`spread0`) | 0.0005 … 0.30 | 0.0005 (55.53) | 0.0005 | D-073 |
| rip-up | 1×2×150 … 5×6×3000 | 1×2×150 (55.53) | 1×2×150 | D-077 |
| **signal layers** | 4 → 5 (two variants) | 4 (55.53); both 5-layer arms 54.74 | 4 | D-076 |

The last row is the one that reframes the problem: **25% more routing
resource moved completion by −0.8 points**, both variants identically. The
board is not channel-limited. It is escape-limited at the top layer, at
fine-pitch packages — 91 of 193 failures name five of them — and a layer added
underneath does nothing for a net that cannot get off its ball.

Fanout covers two of those five (round-ball lattices ≥36 balls, ≤0.85 mm).
The other three — `U4` LFCSP-72, `U2`/`U3` QFN-32, plus `U5` QFN-64 and
`U35` WQFN-24 — are 0.5 mm-pitch **perimeter** packages, ~64 failures, and
nothing plans their escape.

## A 0.8 mm BGA cannot be threaded under PCBWay's hole rule — and can under JLCPCB's

Every fanout configuration left the DDR4 BGA failing 27–30 nets with 65–88
escape vias "reserved for nets that failed anyway". The ball gets off the top
layer; the net still goes nowhere. The reason is in the fab file, not the
router (D-078):

```
via hole             >= 0.20 mm
via hole to track    >= 0.254 mm   (hole edge to track edge)      PCBWay
```

A trace between two adjacent through vias on a 0.80 mm lattice is 0.400 mm
from each centre and needs 0.100 + 0.254 + 0.050 = **0.404**. Via *pad* size
is irrelevant — the *hole* rule binds. Consequence: **every escaped ring of a
0.8 mm BGA seals every ring inside it on every inner layer.** Blind vias
(D-081) and a fifth signal layer both measured *worse*.

The resolution was not a router change (D-083). **Read the fabricator's
published sheet for the layer count you are building.** PCBWay's template
says in its own header that it tops out at 4 layers; PCBWay publishes no
10-layer hole-to-copper figure on its standard tier, and its advanced tier's
0.254 mm fails by 4 µm. JLCPCB publishes 0.20 mm hole edge to track for its
multilayer tier: 0.8 − 0.2 − 2×0.2 = **0.20 mm** of room for a 0.10 mm trace.
The escape plan now names the fab (`alpha15_stackup.ESCAPE["fab"]`, with
`hole_clearance_mm`, `hole_to_hole_mm` and the `dru` file the board is checked
against). U1's ring histogram moved from 5 of 19 balls at rings 9–11 to 9 of
19; the field is threadable. Completion 57.37% → 61.32% from the rule alone.

**Before sweeping a router, do the arithmetic against the fabricator's sheet.**
D-069 through D-077 correctly found no router parameter mattered; one
hole-to-track check explains why. Then check *which fabricator's* sheet — a
rule file downloaded for a 2-layer template is not a 10-layer capability.

## The router charged every clearance twice, and the overcharge was the channel

Three quantisation errors, each one cell (0.12 mm), each found by arithmetic
against the rule and confirmed by measurement (D-083):

- **Via keepout radius.** A dilation by `r` blocks Chebyshev distance ≤ r and
  permits r+1, so the radius that keeps a centreline `req` away is
  `ceil(req/pitch) − 1`. The grid computed `ceil(req/pitch)` — one cell too
  many, right for PCBWay only because the hole rule it had no term for rounds
  to the same three cells. `via_keepout_mm` / `via_radius_cells` derive it
  from the binding rule: 3 cells under 0.254 mm, **2 under 0.20 mm**.
- **Erosion against pads and vias.** `_astar` eroded the free mask by the
  net's `half_span` against everything. Against another trace that is right;
  against a pad envelope or via keepout that already holds
  `clearance + trace/2` it charged both twice. `obs_span` is now the width
  *beyond* the grid's trace: 0 for the 0.10 mm classes, 1 for 0.15–0.33 mm.
- **Not the via window.** The symmetric-looking fix (dilate routed copper by
  `via_radius − 1`) was tried: 359 `clearance` errors at 0.053–0.071 mm. The
  reservation of a 0.14–0.18 mm trace rounds *up* to cover its half; the via
  still owes `pad/2 + clearance/2` = 2 cells = `via_radius`. Reverted.

The change to the erosion alone was +0.8 points under PCBWay's rule — the
via keepout still sealed the field there. The lesson is the pairing: a rule
the fab publishes and a router that meets it rather than exceeds it.

## An exact via on a quantised grid is a clearance error waiting for slack to run out

The fanout stage placed each escape via at the ball's *exact* centre and
marked its keepout on the nearest *cell*, up to 59 µm away (0.8 mm is 6.79
cells). PCBWay's radius had 0.185 mm of slack to hide it in; a radius sized
to the rule has 4 µm, and the first build emitted **3 `clearance` errors,
6–12 µm short**, between escape vias and DDR tracks. Escape vias are now
emitted at the cell centre they are held on; a dogbone whose exact diagonal is
the only legal point keeps it and takes a one-cell-wider keepout. The plane-via
stage snaps its in-pad candidate the same way. **Whatever the grid holds a
keepout for is where the copper must be emitted.**

## Supply vias go first, because a supply ball's via has exactly one place to be

Plane vias placed *after* routing looked free (D-060) while nothing counted
the pads they left unconnected. On the 63.95% build, **363 supply pads had no
legal via site — 164 of them FPGA balls** whose only site (the ball itself) a
signal trace had crossed on an inner layer by a median 0.24 mm. Measured:

| plane vias | completion | supply pads without a via |
|---|---:|---:|
| after routing | 63.95% | **363** |
| ball fields first, SMD pads after | 59.74% | 150 |
| **all supply pads first** | **56.58%** | **27** (no site on an empty board) |

A supply pad without a via is a part that is not powered; the 7.4 points are
the honest price of the geometry a designer starts from. `agent.route` passes
`plane_vias_first=DEFAULT_PLANE_VIAS_FIRST` (True). With in-pad sites snapped
to the lattice, `claim_on_grid` charges the off-grid extra cell only where the
offset is real — charging it everywhere is what made "first" cost 9.5 points.

## Where the remaining failures live, by wall

Uncapped reach classification of the 147 failed nets on the 61.32% grid
(subagent, D-083; `out/wall_report.txt`): **68 sealed at a terminal even for a
0.10 mm trace** (56 by other nets' traces under the pad killing every via
site, 12 by geometry — the 0.5 mm uTFBGA-36 USB PHY's interior balls and two
connectors inside through-hole courtyards, 8 by via keepouts); **62 sealed by
width only** (49 U1 balls; all 62 open at 0.10 mm, which is what the neck-down
buys); **17 with a legal path** the router missed in order (a final pass on
the finished grid recovers 0–2 of them; `final_passes=1`). The geometry class
is a part-selection finding: a 0.5 mm-pitch BGA's inner balls cannot be
escaped on a through-via tier at all.

## A capped reachability test cannot tell "walled" from "connected"

Two diagnostics here walked free cells outward from a failed net's pads and
stopped at a cap (300, then 400 cells), classifying anything past the cap as
"open". Both reported most failures as open at both ends. Both were unable to
say what they seemed to say: the sealed pocket under a single BGA is 11 696
cells, so a net trapped there reads as "open" against any cap that small.

The question "is there any legal path between these two ends?" is a
connectivity question and needs an **uncapped** BFS from one terminal that
asks whether the *other* terminal is ever reached. It costs seconds per net
on this grid and it is the only version of the test whose "no" means no.

**A reach number is only a lower bound on the pocket, and a pocket is not a
path.** If a diagnostic returns the cap value for most inputs, the cap is the
result.

## Two walls in series: removing the first moves the failure to the second

An uncapped BFS (see the capped-reach lesson above) split the failed DDR nets
into three populations (D-079):

| population | span 0 reach from U1 | own-span reach | what it is |
|---|---:|---:|---|
| sealed by **width** | ~1.97 M cells | **16** | 40 Ω trace (0.515 mm needed) vs 0.40 mm ball gap |
| sealed by **hole rule** | **37–44** | 3–6 | D-078, measured directly |
| path exists | ~1.97 M | ~1.65 M | 1 of 8 — the search-recoverable residue |

The first wall is the router's: `route(neck_in_fields=True)` runs a wide net
at the grid's 0.10 mm inside a ball field (span 1, per-run emitted width). It
works — 235 segments necked, the necked-span BFS reaches 1.97 M cells — and
completion **falls** (57.37 → 56.84%, U7 27 → 31 failures). The freed nets
travel to the DDR4 chip and meet wall two: 0.52 mm balls, 0.28 mm gaps, every
ball needs its own via, and ring 3 sits behind ring 2's vias where the hole
rule seals it. They fail anyway, having spent channel the other nets needed.

`neck_in_fields` defaults off with the reason recorded. Keep it for a board
whose second wall isn't absolute.

**Reachability from one end is a necessary condition, not the route.** After
removing a wall, measure completion — not the BFS that said the wall was gone.

## A phantom terminal inflates completion; only the artefact can catch it

The per-layer via model (D-081) first read **61.05%** with blind L1–L3 and
L8–L10 vias against 57.37% through-only — the largest gain of the whole
investigation. It was phantom. The fanout handoff offered the escape via's cell
on *every* signal layer, as for a through via; the router landed on L8 at an
L1–L3 via, declared the ball reached, and emitted a track ending on nothing.
DRC read those back as 26 `track_dangling`. Confining the handoff to the via's
span removed the dangling copper **and the 30 phantom routes**: honest blind
vias measure **53.16%**, 4.2 points *worse* than through, at an HDI fab tier.

Three rules:

- **The router's completion figure is a claim about connectivity that only
  the emitted board can verify.** Read the dangling counts as a check on the
  routed count, not as residue to clean up later.
- **A model change can make the router lie where a parameter change cannot.**
  Every sweep before this (D-069–D-077) moved a truthful router; the first
  model change produced a false 61%. Verify the artefact *before* believing a
  model change, and be more suspicious of it the better it looks.
- **The capability and the decision are separate.** `Stackup.via_technology`,
  the `blind` token, the per-layer keepouts and the span-limited handoff are
  correct and stay with tests; the ALPHA15 declares nothing and ships through
  vias.

## Render the board and look at it

Eighty-eight decision records of measurement on this board, and not one
rendered image. When the numbers stop suggesting anything, draw it: copper per
layer, part outlines, and the unrouted nets as pad-to-pad spanning trees. Two
facts appeared at once that no metric had reported (D-089) — the failures are
dominated by a few long diagonal *bundles* (p90 unrouted length 47 mm on a
102 × 99 mm board), and the routed copper fills the left and centre while the
top-right quadrant sits nearly bare with nets sweeping the perimeter to get
past the middle.

Both are facts about the **distribution** of the problem, which is exactly
what a scalar cannot carry. Three of the four hypotheses the picture suggested
were wrong — and each took ten minutes to kill because it was specific:

| hypothesis from the picture | measured |
|---|---:|
| the floorplan blocks pin the big-bus parts too far out | **56.05%** against 64.74 — blocks *help* |
| route the hub's chip-to-chip links first | 63.68%, negative twice |
| grow the board to the enclosure size | identical at 113 × 108 mm |
| relax the width of what will not fit | **68.16%**, +12 nets |

`bdgen.layout` has no renderer; a 60-line matplotlib script over the router's
own segments, vias and failed-net spanning trees is enough, and being your own
data it cannot disagree with the model the way a KiCad plot can.

## A necked trace or none

A net whose class width will not fit gets one attempt at the grid's minimum,
in the final pass, after its proper width has already failed on the finished
board (`relax_width`). Not a blanket neck — that abandons the impedance every
classed net exists for — and not gated on the ball-field mask, which reaches
only the pads inside a BGA.

Eligible classes are the ones whose width is a nominal single-ended target:
`default`, `power`, `ctrl`. `lvds`, `sgmii`, the DDR classes and the clocks
are excluded, because for them the width **is** the specification — and the
proof that the gate works is that the impedance-class count does not move
(88/129 either way) while 12 `default` nets appear.

**Report what shipped degraded.** 97 nets were offered the narrow width, 12
took it, and the router names those 12. A net below its nominal impedance is
a property of the board, not a rounding, and the one thing worse than a
necked net is a necked net nobody wrote down.

## The board has two sides, and the crowding is measurable

When routing stalls around a big part, measure who owns its halo before
changing the router. Inside the FPGA's body-plus-5 mm — the region with 5.3%
legal via sites — pads occupy 67.8% of cells: **49.3% the FPGA's own balls,
17.3% support components**, 1.2% everything else. The support components are
the only movable third, and the other side of the board is where a large
BGA's decoupling belongs anyway.

How it is moved decides whether it pays (D-088):

| | completion | `ddr4_clk` | supply pads with no via |
|---|---:|---:|---:|
| unchanged | 63.68% | 6/6 | 26 |
| placer free to pick sides | **45.26%** | 3/6 | — |
| decoupling moved *under* the ball field | 58.42% | **2/6** | **95** |
| **decoupling flipped in place** | **64.74%** | 6/6 | 26 |

Free choice flips 277 parts and their pads then block `L10_BOTTOM`, a signal
layer — 45.26% and 43.42% on two seeds, so not a draw. Under the ball field is
what a real board does and is wrong on a **through-via** board, because that
is exactly where the escape vias land. In place, on the back, costs nothing.

**Ask which resource a move spends, not just which one it frees.** All three
variants free the same top-layer area; two of them spend a scarcer one.

## Reserve an escape before the board fills — for perimeter packages too

The fanout stage escapes *ball lattices*. It could not see a QFN, an LFCSP or
a WQFN, so nothing ever reserved a via for their pads — and 68 of 83 sealed
terminals turned out to be exactly those, sealed by copper other nets
committed first (D-086, D-087). Generalising the stage to fine-pitch
perimeter packages is +8 nets, 59.21% → **61.32%**.

Three things the detector must get right, each found by it failing:

- **Exclude the exposed pad, by area against the median.** Every QFN and
  LFCSP has a thermal pad in the middle; leave it in and the hull test rejects
  the whole part. The first version found two of the five sealed parts.
- **Outward is the pad's own long axis, not the radial direction.** A
  perimeter pad is a rectangle pointing out of the package; the radial vector
  sends a corner pad diagonally into its neighbour.
- **Stage it, do not run it upfront.** Upfront routes two more nets and drops
  `ddr4_clk` from 6/6 to 4/6 — D-074's finding again. A clock is the reference
  every data bit is measured against; two more `default` nets do not pay for
  it. Judge a routing change per class, never on the total alone.

## Measure which resource is short before buying more of one

When completion stalls, the reflex is more layers. Measure first — the two
questions have different answers and only one is cheap to test (D-086):

- **Channel**: cells free per layer, and free cells on a straight cut across
  the board. This board has 58–79% free per layer and its tightest 5 mm cut
  still has 183 free cells. It is *not* short of channel.
- **Via sites**: cells where one more via could legally stand. Board-wide
  30.8%, within 5 mm of the FPGA **6.4%**, in the FPGA-to-DDR4 band **0.44%**.
  160 of 164 sealed pockets contain no legal via site and never leave the top
  layer.

That distinction predicts the results. A 14-layer stack with six referenced
signal layers measured **40.79%** against the 10-layer's 55.26% — layers add
channel where channel is free and add **no via sites**, and a through via must
then clear six signal layers instead of four to be placed at all. The loss is
worst with supply vias pre-placed, because 1161 through vias cost half again
as much. Blind vias, re-measured after the three corrections that invalidated
D-081's premise, are still negative (51.84%).

**A conclusion that survives its own premises changing is worth more than the
original measurement.** Re-take a negative when the thing it rested on moves.

## A dead branch measures as a small effect, not as nothing

`_astar` necked a wide net inside a ball field only when
`neck_span < span`. At this pitch `half_span` is 1 for 0.10, 0.1456 and
0.1807 mm alike, so for `default`, `lvds` and `sgmii` the test was false and
the branch never ran. D-079 measured the neck as slightly negative and D-083
as +2.6 points — both were measuring the two DDR classes, the only ones wide
enough to trip the gate. The other 76 failed nets were paying `obs_span`, one
extra cell from every pad envelope, inside a field where they run at the
grid's width. Gate on `neck_span < span or obs_span > 0`.

**A differential pair does not neck.** Necking buys the two halves room to
separate and the coupling mask is built at the pair's spacing, so a necked
half no longer fits it: coupling fell to 43% of routed pair length with pairs
necking, 57% with them excluded — and *coupled length rose*, so the percentage
had moved because more pair length was routed, not because pairs got worse.
Read a ratio's numerator before believing its direction.

## Spend a big search budget only where the grid has stopped moving

Raising `max_expansions` for the whole route is a measured non-event (D-069;
1M re-measured at +1 net) — every net buys a more expensive path and the board
fills the same. On the *finished* grid the question is different: a failed net
has a legal path or it does not. 15 nets had one and needed 412k–1.5M
expansions to find it where 250k found none. `final_expansions` (1.5M) applies
to the final pass only.

Neither that nor the neck gate pays alone — the neck alone is *negative*, in
the D-079 shape. Together they are +15 nets, 55.26% → **59.21%**.

## Placement dominates, and no cheap measure of a placement predicts it

The completion spread across twelve seeds is **10.5 points** — more than every
router change in D-083 through D-091 combined. Placement is the variable that
matters. The trap is assuming it can therefore be *scored* cheaply.

An estimator whose supply is **measured** rather than modelled — build the
`RouteGrid` (pads, courtyards, keepouts, fanout; no routing) and count free
cells and legal via sites — beats RUDY, whose supply model ignores via
keepouts and saturates (D-075). It is still not predictive: best rho 0.571
against completion on seven placements, and the sign flips against the
impedance-class count.

Why is in the numbers: across seven placements `via_sites` spans 65.08–65.38%
while completion spans 65.0–69.5%. **The placements barely differ in aggregate
supply and differ a lot in outcome** — what matters is *which* pads end up
sealed and whether corridors line up, and no scalar over bins carries that.
`spread0`, the term D-047 found was scaling the density objective away and
which `pipeline.run` now exposes, is negative at both values tried.

**Screen placements by routing them.** It is the only evaluator that works
here, and rank on the impedance-class count as well as completion.

## Negotiated congestion: run it, but know what it buys

`bdgen.layout.negotiate` (PathFinder) reports the contention gap directly — at
iteration 0, with no contention penalty, **318 of 380 nets route** against
greedy's 259, so six sevenths of the failures are contention rather than
geometry. It does **not** converge on this board: overuse climbs from 11k to
44k and is still 34k at iteration 16.

What makes it usable is its abandonment step — drop one net per contested
cell, keep what is legal, feed the rest to a greedy pass as suggestions that
`preroute_legal` validates individually. 86 nets survive as negotiated paths:
**68.95% and 90/129 impedance** against greedy's 68.16% and 88. Better on both
criteria, legal, and roughly an hour of compute for three nets. Use it for a
board you are about to fabricate, not in the measurement loop.

## An A/B that comes back byte-identical is a bug report

Two measurements of wall-targeted rip-up returned the control's completion,
impedance count and net list *exactly*. That is not what a real mechanism with
no effect looks like — a router that evicts different copper reaches a
different board even when the totals match. It is what unreachable code looks
like, and it was: three silent bugs in sequence (D-090):

- the pocket flood seeded every layer at the pad's centre, so it escaped
  through a layer the pad does not touch — 0 of 120 pockets ever closed;
- it ran at failure time, when the board is still half empty and the wall has
  not been built yet;
- `max_ripups` (150) was already spent by the main loop (~162, being 81 events
  of two victims), so every eviction was skipped in silence.

**Ask why the numbers are too equal**, and prefer a control that must differ:
run the refactor with the feature off and require it to reproduce the previous
board exactly, then run it on and require it *not* to.

## What stops the remaining nets, and what does not fix it

On the finished board, of 60 sampled failures: 25 have a sealed pocket and 16
have a wall that may legally be evicted. The walls are lined mostly by the
**supply vias placed before routing** — `GND` 2518 boundary cells,
`VDD_1V2_DDR` 901, `VDD_2V5` 554 — which are not rippable and should not be.
The rippable remainder is DDR address and expansion I/O.

Evicting it measures **negative** (67.37% against 68.16%). The isolated
experiment that motivated it recovered 23 of 63 by removing one named offender
and retrying all 24 of its victims; the router evicts two victims to retry one
net, and the pair often does not come back. `pocket_walls` is kept for
diagnosis, off in the router.

## Known limits

Shipping figure, `out/SHIP` (D-089): **68.16%** of 380 nets under JLCPCB's
published multilayer rules, with every supply pad but 26 given a plane via.
Under the fab's own rule file: **71 errors, all long-waived** (36
`annular_width` and 17 `drill_out_of_range` on stock through-hole footprints,
18 `copper_edge_clearance`), and **zero** `clearance`, `hole_clearance`,
`hole_to_hole` or `shorting_items`. Two `track_dangling` and one
`via_dangling` remain, on two named nets whose vias the router emits with
copper on one layer only — counted, not waived.

Two figures that must travel together. The best *signal* completion measured
is 63.95%, with plane vias placed after routing — and **363 supply pads with
no via**, which is a board that cannot power up. Quote completion with the
unconnected-supply-pad count or quote neither. Differential pairs are coupled
69% of their routed length and are not length-matched, and `isolated_copper`
is 9: routed copper cuts the supply pours into islands, and an island with no
via in it carries nothing.

**It is not a working board.** 121 nets have no copper, and 12 more are narrower than their class. The remaining barrier
is named and is not a router parameter: 68 of 83 sealed terminals unseal when
other nets' committed copper is removed — a pad's escape site is taken by
whatever routes over it first, exactly the mechanism D-083 fixed for supply
pads by reserving their vias before the search.


Measured end to end in D-035: the monolithic board routes **51.0 %** (best of
five seeds, spread 49.6-51.0 — a 1.4-point band, which is a capacity limit, not
an unlucky draw), `ddr4_addr` 2/27, `ddr4_data` 2/18, all five JTAG tiers 0/5.
The carrier reaches 61-66 % because the split removes the SoC island, which is
where the monolith fails. Quote whichever board you actually ran, and quote it
against the vendor's rules: enforcing hole clearance and the inner-layer width
cost 11.7 pp and 1.7 pp respectively, and every earlier figure was measured
against copper the fabricator would not build (D-027).

**That fanout now exists** (`bdgen.layout.fanout`, D-044) and the numbers above
are superseded: mean **55.9 %** over five seeds, best **57.7 %**, every seed
improved. Opt in per design — it is only worth its keepout where the grid
router cannot escape a package unaided, which is a property of the design's
packages, not of the router.

Trace width is a uniform `DEFAULT_TRACE_MM = 0.10` (0.09 was 10 µm under
PCBWay's inner-layer minimum, D-025), not the impedance plan's 0.13-0.19 mm.
No differential-pair routing or length matching. The router still has no
congestion history, so it cannot negotiate a corridor contested by unrelated
net groups (D-026, D-034). `TODO.md` is the live list.

**A board file that has never been routed reports 0 DRC violations.** The
monolith's 1.6 MB `.kicad_pcb` held zero segments and zero vias for most of the
project and read as the cleanest result on it (D-035). Check the artefact
before believing the number — see the `design-check` skill.

## A net excluded from routing must be excluded *for a reason that is checked*

The worst defect this project has had, and it survived because three separate
metrics were each individually correct.

`LayoutContext._build_nets` classifies a net as a plane net on **name and pad
count alone**: `len(pads) >= PLANE_NET_NODES and (looks_like_power or
looks_like_ground)`. It is stackup-agnostic by design, so it cannot know
whether any layer pours what it just removed from `routable_nets`.

On the ALPHA15 it excluded **13** nets. The stackup pours **5**. The other
eight had neither a pour nor a route and carried **no copper at all**:

| rail | pads | feeds |
|---|---:|---|
| `VDD_1V2_DDR` | 57 | DDR4 core supply |
| `VDD_5V0_ADC` | 40 | ADC analogue supply |
| `VDD_3V3_CLK` | 27 | clock tree |
| `VDD_5V0` | 22 | |
| `VDD_N3V3_EXP` | 20 | expansion |
| `VDD_1V0_PHY` | 19 | Ethernet PHY core |
| `VDD_2V5_ADC` | 16 | ADC |
| `VDD_3V3_DAC` | 15 | DAC |

216 pads. Why nothing reported it:

- `RouteResult.completion` **excludes plane nets deliberately** — "a plane net
  is not a routable net". Correct, and it means the one number everyone watches
  cannot see this class of failure at all.
- KiCad's `unconnected_items` **saturates at 499**, so it read 499 on this
  board and 499 on a board with zero copper.
- Nothing compared "skipped as poured" against "actually poured".

`route.unpoured_plane_nets(ctx, stack)` now does that comparison, and `route()`
routes what it finds. **Generalise the shape, not the fix:** any stage that
removes work from a queue because something else will handle it must check that
the something else exists. Grep for exclusions — `ignore_power`,
`plane_nets`, `skipped`, `continue` on a classification — and ask what proves
the other half happened.

The better long-term answer for the large rails is a pour, not a route: a
57-pad 1.2 V DDR supply routed as a spanning tree is copper that exists rather
than a power distribution network. That is a stackup decision (split planes
change return paths) and belongs to whoever owns the electrical design.

## Three capped numbers, all of which were read as counts

Every one of these was quoted in this project as a measurement:

| number | what it is | how it was found |
|---|---|---|
| `199` per DRC type | KiCad's per-type report cap | four unrelated classes all read exactly 199 |
| `499` unconnected items | KiCad's cap on that section | a board with **zero copper** also reported 499 |
| `71` DRC errors | errors only — 254+ fab-blocking findings sat at warning | `drc(severity="all")` |

The tell in each case is a number that **does not move when the thing it
measures moves**. 499 was identical across a 59.4% board, a 63.6% board, a
plane-vias-first board and an empty one. If a metric is invariant across
changes that should shift it, suspect the instrument before believing the
result. `bdgen verify` labels capped types and carries an uncapped cross-check
(`nets_without_copper`, computed from the file) for exactly this reason.

## When a rule has three terms, check that you have three terms

`RouteGrid.via_pitch_cells` had a term for pad-to-pad copper and a term for
hole-to-copper, and its own comment records the 206 violations caused by
missing the second. It was still missing the third — PCBWay's different-net
`hole_to_hole` at 0.5 mm edge to edge, which at a 0.20 mm drill wants
**0.70 mm** centre to centre where the router was placing 0.57 mm.

Adding it: `hole_to_hole` 199 → **6**, fab-blocking findings 254 → **70**, and
completion went **up** 59.38% → 59.94% with 35 fewer vias. It was deferred for
a day on the assumption it would cost completion. Measure the cost before
deferring on it.

Read the vendor `.kicad_dru` and enumerate *every* constraint that governs the
geometry you are computing. For two vias that is three rules, and the
same-net one (0.254 mm) is far looser than the different-net one — which the
grid already honours for free, because `viak` records the owning net.

## Finishing the last nets: check the tools before the board

On a 14-layer through-via board the last 21 open connections took about 25 rounds, and most stalled
rounds were tool defects or wrong diagnoses (details and numbers in `knowledge/routing_completion.md`,
"The last twenty"). Before concluding that the board is full:

1. **Measure the field's fill and the via sites at each end.** A field about 35% full with sealed ends is an
   escape problem: work each end (small via, shift one track, move a via, a short neck between pads), not
   region rip-up.
2. **Run the uncapped two-ended reach on the whole board,** not the router's box. A search box of the ends
   plus a few millimetres reports walls that are not there.
3. **Start and finish on the net's whole island:** every same-net via and through-hole pad, every layer.
4. **Detect pairs by partner, never by name suffix.** `_N` alone marks an active-low line, not a pair half.
5. **Own-net pins are hard obstacles** in rip-up, with an escape keep-out at crowded victim ends; re-lay a
   many-pad victim whole (never a plane or GND net); keep a net's BGA fan-out when re-laying it.
6. **Reconcile an edit set over several opens** so copper it laid earlier in the same run is removed.
7. **Prefer a corridor search** (the path crossing the fewest movable items, as waypoints) to region
   rip-up; region rip-up in a field with length-capped lines came out net-negative every time.
8. **Decide the length-cap deviation policy early,** from the count of lines already over the cap.
9. **Judge any other router on the same measure from the same start,** and record its limits (memory,
   via sizes) with the result.
