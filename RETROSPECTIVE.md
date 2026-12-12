<!-- doc: title="What a day of placement work taught, and the order it should have been done in" status=draft date=2026-12-01 owner=futureproofbear -->
# What a day of placement work taught, and the order it should have been done in

A record of one day spent taking this board's placement from "passes every metric"
to "electrically defensible", written because the *sequence* was wrong and the
sequence is the transferable part.

## The arc

The optimiser was built first and built well: weighted-average wirelength and a
net-separation margin from Cheng, Ho & Holtz; Louvain and Leiden clustering;
RL_PCB-style local refinement; a PESA2 multi-objective placer. It produced
placements with **0.000 mm² courtyard overlap, 0.000 mm² off-board, 71 of 71
tests green** — and a 25 MHz crystal 26 mm from the PHY it clocks, a USB-UART
bridge 59 mm from the connector it exists to serve, the first buck converter
47 mm from the barrel jack, and a 1.0 V core rail 65 mm from its load.

Every one of those was found by a person looking at a picture and asking why a
part was over there. None was found by the framework.

## The root cause

**`DEFAULT_NET_WEIGHTS` is a net-*class* taxonomy, not a practice taxonomy.**

    analog, rf, clock, ddr4_clk, lvds, sgmii, ddr4_data, ddr4_addr, default, power

Ten entries. Nothing in that shape can express "this net joins an oscillator to
the device it clocks" or "this net leaves the board through a connector". Both
`ETH_XTAL_IN` and `USB_XTAL_IN` were class `default` at weight **1.0**, against
60 for the declared RF nets. The placer was told those nets were worth one
sixtieth of an RF trace, and it placed accordingly. That is not a bug; it is the
table's shape.

The literature is the reason the table has that shape. Those papers optimise
global quantities and treat local adjacency as constraints somebody else
supplies. Nobody supplied them.

## Five mistakes, with the evidence

### 1. The reported metrics could not see the defects

HPWL, overlap, density and net separation are all indifferent to whether a
crystal is 2 mm or 26 mm from its PHY. "0.000 mm² overlap, 71/71 tests" was
reported many times as though it meant the placement was good. It meant the board
was *manufacturable*.

**Better:** define a handful of *electrical* acceptance measures on day one —
decoupling loop length, oscillator-to-consumer, port-net length, regulator-to-load,
matched skew — computed by rules and printed every run. The first run would have
shown five red numbers instead of a green board.

### 2. Measurements were reimplemented instead of read from the rules

Four times, a diagnostic computed its own version of something a rule already
computed correctly:

| Reported | Actually was | Consequence |
|---|---|---|
| a 3-seed mean | one favourable seed | wrong error counts, repeatedly |
| courtyard gap | origin-to-origin distance | "Y1 is 71 mm from J7" when the rule said 10.3 |
| matched spread | courtyard gap, not pad-to-pad | a repair reporting 3.8 → 0.0 that fixed nothing |
| decap distance | courtyard gap, not pad-to-pad | "1.54 mm, decent" when pad-to-pad was 5.99 |

Twice more, a diagnostic used `LayoutContext(design)` without a board, silently
getting a 125 × 125 mm default instead of the declared 102 × 99 — and since
regions are declared as *fractions of the usable area*, that produced two
confident, entirely fictional conflicts.

**Better:** one `metrics()` entry point that returns everything, reading the
rules' own functions. Treat any distance computed outside `bdgen/rules/` or
`cost.py` as suspect.

### 3. Geometry inputs were iterated instead of measured once

The mezzanine connector went through **four** parts: two Hirose FX10 sockets
(20% and 40% too short), a Samtec MECF (40% too long), and finally a 200-pin
SO-DIMM. Each iteration was pick → place → observe → repick.

When the measurement was finally done properly — contact span 62.54 mm off the
assembly render, then compared against candidates — it took one step and landed
at +1.2%. The same measurement had been sitting in the session for hours,
unused.

Worse, the footprint courtyard error was made **twice**: the stock SO-DIMM
footprint describes the module's *board outline*, not a component body, and using
it as a courtyard reserved 94% of a board. Diagnosed on the carrier, written up,
then repeated on the module two hours later.

**Better:** treat footprint, outline and connector selection as a measurement
task done once, thoroughly, with provenance recorded — and add the check
(*is this courtyard plausible for its pad extent?*) rather than fixing the
instance.

### 4. Rules were added reactively, one per observed defect

Y1 got fixed because the user asked about Y2/Y3/Y4. U15 because they mentioned
the USB host. The power tree because they asked about the jack. Four adjacency
classes, four questions, four fixes.

A checklist assembled that way is the union of what somebody happened to notice.
The systematic list — written at the *end* of the day, in
`.claude/skills/placement-practice/` — has 50 items, of which **19 are still
missing**. Writing it first would have turned a day of discovery into an
afternoon of implementation.

### 5. "Declare or derive" was decided by experiment instead of by principle

The day's evidence resolves it cleanly, and the principle was available up front:

> **A soft weight can only win where nothing else is pulling.**

- Oscillators: total graph edge weight **4.67** (against 123.5 for SoC-to-DDR).
  Nothing competes. Derived weight 25 works — Y4 went 26.4 mm → 0.3 mm.
- Port nets: two or three nodes, no competition. Derived weight 25 works — U17
  went 58.8 mm → 6.0 mm.
- LDOs: each sits in a 28-part power cluster. Derived weight 18 **failed** —
  U33 stayed at 62 mm and U28 got *worse*, 43.5 → 48.8 mm.
- Input-stage regulators: a power-input net is a star touching the jack, three
  converters and their capacitors. Weight is the wrong instrument for a star.
  Declared, and it worked — U21 went 47.3 mm → 2.4 mm.

That principle predicts which class needs declaration without running anything.

## The architectural finding

**Cluster-then-place has a failure mode where cluster membership overrides the
weights that formed it.** Clustering and placement read the same weighted graph.
Raising a net's weight pulls its two parts together *and* into the same cluster,
which should help — but the regulators share input rails, so Louvain groups all
the LDOs into one 28-part cluster, and cluster cohesion beats a single edge.

Nobody designed that interaction, and it is why the supply-rail weights failed
while the oscillator weights succeeded. It deserves a decision rather than a
constant: either exclude shared-supply edges from the clustering graph, or place
regulators from their output rails rather than their cluster.

## What went right, and should be kept

- **The declarative requirements file.** Everything that moved into
  `examples/alpha15/alpha15_layout.yaml` became checkable and stopped being re-litigated.
- **The rule-gated repair.** Three gradient-based attempts at constraint repair
  failed, the third making `between` *worse* because 299 association pairs
  outvoted one term. What worked was an exact position search where **every move
  is accepted only if the full ruleset reports no new error of any kind**. That
  gate is the whole safety property: it accepted moving Y1 to 0.48 mm and refused
  the U4 moves that would have pushed a part into a mounting hole. Errors went
  6.7 → 0.3.
- **Recording failed attempts in the code.** The comment that reads *"do not add
  a fourth repair pass"* is worth more than the pass it replaced.
- **Separating infeasible from satisfiable-but-unmet.** Those need opposite
  responses, and telling them apart by eye had already produced one wrong answer:
  `Y1 → J7` was declared infeasible by hand and is satisfiable at 0.48 mm.

## The order it should have been done in

1. **Write the practice checklist.** Before any optimiser work. It is mostly
   known, it is ~50 items, and it is the specification.
2. **Define electrical acceptance metrics**, computed by rules, printed every
   run. Never hand-compute a distance.
3. **For each checklist item, decide declare vs derive** by asking whether the
   part has competing obligations. Derive only where it has none.
4. **Do the geometry once, properly.** Footprints, outline, connector selection
   are measurement tasks with provenance, not iterations.
5. **Add the invariant checks early** — declared-vs-actual, facts stored twice.
   That is where the silent errors live: a rail parent that disagreed with the
   wiring hid a 1650 mA error behind a clean check for the whole project.
6. **Then build the optimiser.** It is the last thing, not the first.

## The one capability whose absence cost the most

**A height model.** `Keepout` is exclusive-only and parts carry no height. That
single gap produced: 1914 mm² of carrier board reserved for a module that
low-profile parts can sit beneath, the false conclusion that the mezzanine split
made wirelength *worse*, an inflated 53-net interface shortfall, and a module
whose decoupling sits 5.99 mm from its pins because it cannot go on the back
face. One missing field, four wrong conclusions.

**Since built** (`bdgen.layout.height`, `layout.enclosure_height`): a
package-family table, provenance-tagged `declared`/`table`/`unknown` the same
way footprint geometry already was, resolving all 431 parts on this board.
Two of the four conclusions above turned out to already be fixed by the
footprint correction, not by this — a height model would have caught the same
defect a different way, but it was not what actually fixed it. Worth recording
precisely because it is easy to over-credit a general capability for a fix
that a narrower, earlier one already made.

## A second finding, larger than the first: the rules were never wired in

Every rule this project built — courtyard overlap, keepouts, declared
proximity, the fabrication and calibration rules added the same day as this
one — is registered in `standard_ruleset()` and returns immediately with no
violations when its `ctx` carries no `layout`/`layout_ctx`. Nothing wrong with
that design; a rule that needs a placement to mean anything should be silent
without one, the same way `layout.enclosure_height` is silent with no
declared ceiling.

The actual defect was one level up: `bdgen/agent.py` — the tool surface a
model drives this framework through, `open_spec -> bind_device -> synthesize
-> check -> export` — never called `bdgen.layout.pipeline.run()` at all.
`check(session)` ran the full ruleset with an empty `ctx` every time, and
`export(formats=["pcb"])` wrote footprints with no placement, wired or not.
A model following this module's own documented loop could reach "check
passes, 0 violations" without a single placement rule having run, and could
export a `.kicad_pcb` that had never been placed — both silently, both
looking exactly like success.

This is the same class of defect as the rail-parent mismatch that hid 1650 mA
behind a clean check: **a fact that exists in one place and is never compared
against the place that would have caught it being wrong.** Here the fact was
an entire subsystem's worth of rules, and the place that never compared was
the only tool surface a model actually calls.

Fixed by adding a `place` tool that runs the pipeline and stores the result on
the session, and by having `check()`/`export()` read it when present. `check()`
now also reports `layout_checked: bool`, so a caller — model or person — can
tell a report that looked at the board from one that never did, rather than
having to already know which tools were called in which order to know what a
clean result actually means.

**The lesson, restated for this specific shape of bug:** a rule that goes
silent with no input is the right design. The audit that would have caught
this is not "does the rule fire correctly" but "does anything in the actual
call path ever give it the input it needs" — a question about the *wiring*,
which is invisible to every test that constructs its own `ctx` by hand, as
every test in this project's suite already did.
