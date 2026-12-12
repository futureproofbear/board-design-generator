<!-- doc: title="Verifying a design" status=draft date=2026-12-01 owner=futureproofbear -->
---
name: design-check
description: Run the full verification loop over a bdgen design — rules, headless KiCad ERC and DRC, spec comparison and pin-data provenance — and interpret what comes back. Use after any change to a design, a part or a rule, and before declaring anything finished.
---

# Verifying a design

Five independent checks. A design is only as good as the weakest one, and each
catches things the others do not.

```bash
D=alpha15_polarfire

python -m bdgen.cli check      $D --severity warning   # bdgen's own rules
python -m bdgen.cli export     $D --formats netlist,schematic,project,json,erc,bom,pdf,pcb,drc
python -m bdgen.cli compare    $D                      # vs the board it replaces
python -m bdgen.cli references $D                      # pin-data provenance
python tests/test_bdgen.py                             # regression suite
```

Every command exits **0** clean, **2** on findings. Use that in scripts.

## Reading the output

**`check`** — bdgen's own rules. Errors block; warnings are judgement calls.
Each violation carries a machine-readable `fix`, so iterate against
`--json` rather than parsing prose. Filter with `--rule <id>` when chasing one
thing.

**`export`** — writes the KiCad files *and* runs KiCad's own checks over them.
These matter most, because they are independent of anything bdgen believes.

*ERC*, over the generated schematic. Two warnings are expected and benign: a
PWR_FLAG meeting a bidirectional VBUS sense pin, and a passive divider on an
`unspecified` pin.

*DRC*, over the generated board, when `pcb,drc` are in the formats:

| Key | Expected |
|---|---|
| `violations` | **errors only, unless you asked otherwise** — see "Three ways a check reports a number that is true and meaningless". On this board that is 71 deliberate findings, and 964 warnings you did not ask for |
| `schematic_parity` | **0** — the board netlist must match the schematic |
| `unconnected_items` | **499 on every board here -- that is KiCad's report cap, not a count.** See below |

**`unconnected_items` is capped and cannot be used as a progress measure.**
Three boards of 431, 320 and 113 parts all report exactly 499, because 499 is
where KiCad stops adding markers. Their true ratsnest counts are 1688, 1145 and
780. A two-net probe board reports 10, so the number is real below the cap and
meaningless above it -- which means it will sit pinned at 499 through almost
all of routing and only start moving in the last stretch. Count the ratsnest
from the design instead:

```python
sum(max(0, len(n.connections) - 1) for n in design.nets.values() if n.connections)
```

See the `pcb-emit` skill for how to read a non-zero `violations` count.

**Run DRC against the fabricator's own rule file, not a transcription of it.**
Copy `references/PCBWay_ALPHA15.kicad_dru` into the board's project unchanged
and let `kicad-cli pcb drc` use it. Three vendor numbers had been re-typed into
`write_project`, each drifted, each found separately (D-025) — and one of them
could not be found any other way: PCBWay permit 0.09 mm track on *outer* layers
and require 0.10 mm on inner ones, so **199 inner-layer traces were 10 µm under
minimum** while the project file, which can express only a single global
`min_track_width`, reported nothing.

**`compare`** — every headline specification against the board being replaced.
Must be equal-or-better on all axes; a regression here is a silent capability
loss that no ERC will catch.

**`references`** — where each part's pin data came from. Exits 0 only when
everything is `verified`. Nothing goes to fabrication otherwise.

## What a clean run does not mean

**It does not mean anything was examined.** An unrouted board contains no
copper and therefore trivially passes DRC. The monolithic board's
`.kicad_pcb` was 1.6 MB, reported **0 violations**, and held zero segments and
zero vias — it had never been placed or routed, and its DRC output looked like
the best result on the project (D-035). `check()` reports `layout_checked` for
exactly this reason: it distinguishes a report that looked at a board from one
that never had one. Before quoting any artefact-derived number, confirm the
artefact was produced by the stage you think you are checking — compare the
board file's timestamp against the design source that claims to have generated
it.

**Derive the claim from the data, not from a remembered summary.** A generated
document asserted, from an earlier run's category list, that all violations
were deliberate and "unexplained: 0" — while a real net-to-net short (`Y1`,
`CLKI_EXT` to `VDD_3V3_CLK`) sat in the same DRC output, reported twice
(D-035, finding 5). The "deliberate versus defect" split is judgement layered
on top of the report, and it must come from an allow-list of `(type, ref)`
pairs so a new category cannot be silently absorbed into a waiver paragraph.

> An earlier version of this section said "every violation KiCad emits is
> severity `error`". That was false, and it was false *because it was written
> from a filtered report* — see the next section. The board it was written
> about emits 71 errors and 964 warnings.

**It does not mean the rules are right.** Three of them under-reported at
various points, and a passing run looked identical to a correct one. If a
result seems too quiet, run the `rule-auditor` agent.

**It does not mean the data is right.** A correct rule over a wrong device
model passes wrongly. The bank-9 I/O count was wrong for several rounds while
everything reported clean.

**It does not cover routing, thermal, or gateware resource use.** Nothing
models heat, and whether the fabric is big enough is unknown until gateware
exists. Routing reaches about half the nets and is not yet part of this loop.

**Placement has its own loop.** Nine `layout.*` rules only run when a layout is
in the rule context, so `bdgen check` alone says nothing about where anything
is. Use the `pcb-place-route` skill: it covers driving the flow, reading the
metrics, and the several ways a placer's own numbers can look clean over a
board that cannot be built.

## Three ways a check reports a number that is true and meaningless

All three were live in this project simultaneously, all three produced a
confident "0" or a small count that was quoted in documents, and all three
were found by accident rather than by any check. Before trusting a
verification number, establish that the tool was asked the whole question.

### 1. DRC defaults to errors only

`kicad_pcb.drc()` passes **`--severity-error`**. Every DRC figure this project
reported for a day — "71 findings, all deliberate, 0 unexplained" — came
through that filter. Asked properly:

```
kicad-cli pcb drc --severity-all --format json -o all.json board.kicad_pcb
```

| | filtered | `--severity-all` |
|---|---:|---:|
| findings | **71** | **1035** |
| errors | 71 | 71 |
| warnings | *unseen* | **964** |

And the warnings were not cosmetic: `hole_to_hole` 186, `via_dangling` 157,
`holes_co_located` 10 — drills overlapping each other. A fab bounces those.
**Run `--severity-all` before quoting a DRC number, and state which you used.**

### 2. A hierarchical ERC report puts nothing at the top level

For a multi-sheet schematic, `kicad-cli sch erc --format json` returns
violations nested per sheet, and the top-level `violations` key is **absent**:

```python
tot = sum(len(sh.get("violations") or []) for sh in report.get("sheets", []))
```

Reading `report["violations"]` on a 43-sheet hierarchy returns 0 while
`kicad-cli` prints "Found 2 violations" to stdout. `_erc_summary` in
`agent.py` already walks `sheets[]` correctly; a hand-rolled probe did not,
and reported a bug in code that was right.

### 3. Layout rules are silent without a layout

Every `layout.*` and placement rule returns immediately when there is no
placement in the ruleset context. `bdgen check` does not place, so:

```
bdgen check <design>                 ->  0 errors     (26 unevaluated)
bdgen check <design> --place \
    --constraints-module <m> --constraints-factory <f>
                                     ->  26 errors, 102 power.decap_distance
```

The command now prints a NOTE when no placement was in context, because a
skipped rule and a passed rule print the same "0". Pass the design's declared
constraints explicitly — placing without them judges the layout against
requirements it was never given.

### The shape they share

A filter, a nesting, and a missing input. In each case the tool answered
exactly what it was asked, the answer was true, and the question was smaller
than the one being reported. **The guard is to check what the number is a
count of**, not to check whether it is zero — and a guard that can silently
measure nothing is not a guard: one written for this very purpose reported
`0.000` on nine consecutive runs because it read an attribute that did not
exist, and nearly published the result it was meant to protect.

## A defect can live between two artefacts that are each correct

Every check in this project judges one artefact: the netlist, the placement,
the route, the board file. All of them passed while the emitted board had
**every placed footprint 25 mm off its own outline** — the outline, the tracks
and the pours carried `BOARD_ORIGIN_MM` and the footprints did not, because
`agent.export` built its placement dict from `layout.placements` instead of
through `pipeline.to_placement` (D-056).

Nothing was individually wrong. The router's paths were legal on its own grid:
an audit of 35 653 sample points across 1800 emitted segments found **zero**
crossings of another net's pad envelope. KiCad's DRC was correct about the file
it was handed. The error existed only in the *relationship*.

What it looked like was a router bug — 199 `shorting_items` and 313
`clearance` — and it was chased as one through four hypotheses, each disproved
by measurement:

| hypothesis | test | result |
|---|---|---|
| pad rotation mismatch | router pad xy vs board pad xy | 0 of 2150 disagree |
| pads stamped with the wrong net id | occupancy at each pad, on *its own* layers | 0 uncontested |
| pads the grid never modelled | footprint pad counts, both sides | 2735 = 2735 |
| emitted copper off the lattice | segment coords vs `xy_of` | on-grid; the *file* was +25 |

Two of those "findings" were briefly reported as bugs before being retracted.
Both retractions came from the same mistake: probing layer 0 for bottom-side
pads, and keying a dict by `(ref, pin)` when a footprint has several pads
named `SH`. **Check the probe before believing what it says about the code.**

Fixing the frame took the same placement and the same copper from 981 DRC
errors to 18 — all 18 the declared SMA waiver.

`bdgen verify` now runs `verify.frames()` / `frame_failures()` *before* DRC and
refuses a board whose footprints or copper sit outside its own outline, because
a frame error makes every DRC number after it meaningless. When adding a check,
ask what it compares: a project with only single-artefact checks has a whole
category of defect it cannot see.

## KiCad substitutes its own design rules and does not say so

A board with no sibling `.kicad_pro` is checked against KiCad's **built-in
defaults**. For the ALPHA15 that is 0.20 mm clearance, 0.20 mm minimum track
and 0.50 mm minimum via, against this design's 0.09 / 0.09 / 0.42 — so a
correctly routed board reported hundreds of `track_width`, `via_diameter` and
`clearance` violations of rules nobody chose. The same board: **1602 errors
without the project file, 887 with it** (D-058).

`verify_board` now refuses to return a verdict when the project file is
missing. A wrong verdict that looks authoritative is worse than no verdict —
this one sent a real investigation chasing phantom violations for an hour.

## DRC without the fabricator's rule file checks the project's minimums and nothing else

KiCad applies `<project>.kicad_dru` only if it sits beside the project. The
shipped board's DRC figures before D-083 were all measured with **no rule file
present**: PCBWay's hole-to-hole 0.5, via-to-track 0.254 and pad-to-track 0.20
were honoured by the router's construction and verified by nothing. Run with
the file present, the same board showed 36 `annular_width`, 17
`drill_out_of_range` and a `hole_to_hole` the project file alone cannot
express. `agent.export` now copies `ESCAPE["dru"]` beside every project it
writes, and `write_project` takes `min_hole_clearance` from the same dict.

Three rules:

- **A DRC number without the fab's rule file beside the board is a number
  about KiCad's defaults plus whatever the project file carries.** Check for
  the `.kicad_dru` before quoting it.
- **The rule file, the router's numbers and the project file must be one
  source.** `test_the_escape_plan_names_a_fab_and_the_project_carries_its_hole_rule`
  asserts the three agree.
- **The fabricator's sheet is per layer count.** The PCBWay template this
  project carried says in its header that it tops out at 4 layers; the board
  is 10. Read the capability page for the tier you are ordering.

## When a rule stops reporting, prove it still can

`KNOWN_DESIGN_ERRORS` in the test suite is now empty: the ported design has no
rule errors at all. That is a real result, and it is also the point at which
a suite becomes least trustworthy — **a rule that reports nothing is
indistinguishable from a rule that has stopped running**, and the assertions
guarding the fixed cases (`assert "VDD_3V3" not in found`) all pass just as
happily on a rule that returns immediately.

So the clean result carries a positive control in the same test: raise one
real rail's budget past its regulator's rating and assert the same rule speaks
up again.

```python
assert found == {}, found                       # the real design is clean
design.rails["VDD_N3V3_EXP"].budget_ma = 3000   # ...and the rule still works
again = [v.message for v in SourceCanSupplyTheRail().check(design, {})]
assert any("VDD_N3V3_EXP" in m and "1500" in m for m in again), again
```

Same principle as "a guard that rejects everything looks exactly like a guard
that works", pointed the other way.

## Two tests should fail when you fix a defect, and that is correct

Fixing U24 broke three tests, all of which were encoding the broken state:

- `test_the_known_design_errors_are_still_there` failed on the **stale entry**
  — its whole job is to stop a fixed defect keeping its exemption;
- `test_a_regulator_must_be_able_to_supply_its_rail` asserted the -3.3 V rail
  was still flagged;
- `test_a_current_rating_that_cannot_be_parsed_is_skipped_not_guessed`
  asserted `rated_ma(U24) == 200.0`.

None of these is a regression, and none should be "made to pass" by weakening
it. Rewrite each to assert the *new* truth and say what changed. The third one
earned its keep on the way: updating it is what surfaced that `rated_ma` was
reading 3300 mA out of the LT3581's title, which is a switch limit and not an
output current.

## A fix that deletes the measured thing looks exactly like a fix

`isolated_copper` was 41, all of them island zones of split power planes that
no via reached. Skipping those zones at emit time took it to **7**, and
`copper_sliver` from 7 to **0**. It also skipped 602 zones — and the copper
told a different story from the warning count:

| net | filled area before | after |
|---|---:|---:|
| `VDD_3V3_CLK` | 1192 mm² | 170 mm² (−86%) |
| `VDD_2V5` | 1430 | 298 (−79%) |
| `VDD_1V05` | 2305 | 7031 (+205%) |
| total | 51 438 | 53 093 |

Total copper barely moved: deleting an island lets that layer's **base plane**
flood the space. The change transferred plane area from the island rails to
whichever net owns each layer's base plane, and reported it as a DRC
improvement (D-064).

The test was wrong — adjacent islands of one net merge into a single fill, so
a via in the cell next door serves the region. Corrected to a per-merged-
component test: **1** island skipped, board unchanged, `isolated_copper` back
to 41. The original number was honest and the fix was not.

**After any change that removes geometry, measure the geometry.** The warning
count cannot distinguish "the defect is gone" from "the evidence is gone". Here
the tell was an implausible skip count, and the next question was "what
happened to the copper", not "did the warning go away".

## A quantity absent from the artefact is absent from every check on it

The board file records trace width, so DRC checks it. It does not record
**current**, so nothing checked that — and the 12 V input rail feeding every
regulator on the board, 3000 mA over 25 pads, was emitted at 0.10 mm, which
carries 0.61 A (D-068).

That was not a rule being wrong. The rule *could not exist*: every input it
needed was outside the artefact. Getting current into the router as a width is
what made it checkable, and the check then said the trace was the wrong answer
entirely.

When a design property has no representation in the artefact — current,
temperature, assembly order, cost — no amount of checking the artefact will
find defects in it. Ask what the file does not contain.

## A check whose failure deletes copper must err towards keeping it

The emitter's dangling-via trim asks "does this via reach same-net copper on
two layers?" and deletes the via *and the track feeding it* when the answer is
no. Its pad test was `hypot(via − pad_centre) ≤ max(pad_w, pad_h)/2` — neither
the via's copper nor the pad's shape. A via-in-pad is off-centre by
construction (since D-083 it lands on the lattice cell, up to 59 µm from the
pad centre); one sat 0.344 mm from an 0402 pad's centre against a 0.330 mm
radius and **failed by 14 µm**, so the trim opened a net the router had
correctly routed. Eleven routed nets lost copper that way on one build, 55
vias in total, and DRC reported it as ten `track_dangling` — on the *tracks*,
never naming the via test that caused it (D-085).

The asymmetry is the point:

- a via wrongly **kept** is one `via_dangling` warning that `bdgen verify`
  reports and a human reads;
- a via wrongly **removed** is a net that does not connect on a board that
  says it does, and the evidence surfaces somewhere else, under another name.

So when a check's failure branch deletes, make the check generous and let the
warning stand. The trim now tests copper against copper on the pad's real
rectangle at its real rotation. Two tests hold both directions on one
fixture — the real via and pad must survive, a via with copper on one layer
must still go — and the first fails against the old predicate by exactly those
14 µm, so it guards rather than restates.

**Isolate a repair by emitting twice.** `write_pcb(..., fill=False)` gives the
router's geometry untouched; the default gives it after the fill-time repairs.
Diffing the two per net says exactly what was removed and from which nets, and
it is how this was found after the DRC counts only said "ten dangling tracks".

## Match a repair's aggressiveness to its test's confidence

The same bounding-box connectivity test was **safe** for grouping plane fills
and **unsafe** for deleting tracks. Grouping errs toward keeping copper;
deleting propagates, so one false positive unravels a whole net — it removed
302 segments and emptied 27 nets while KiCad still reported 18 dangling ends
(D-066). Identical code; what changed was the direction an error runs in.

The tell was cross-checking against the tool whose warning started the work: a
repair that leaves the original warning standing *and* removes unrelated
geometry is not a repair.

## When something breaks after a part change

Expected, and the point. Replacing placeholder pins with real ones will break
`wire_named()` calls that matched invented names — 51 DDR pins were silently
unconnected until that happened. Work through:

```bash
python -m bdgen.cli check $D --rule erc.unconnected_signal --severity warning
python -m bdgen.cli tool inspect_instance ref=U7 | head -40
```

`examples/alpha15/alpha15_polarfire.py` has a `_find(part, *candidates)` helper for pins
whose names differ between the structural model and the real ball map
(`DDR_A0` vs `MSS_DDR_A0`).

## Fabrication acceptance is three gates, not one

Conflating them is what makes "is it ready?" unanswerable. Assess each
separately and say which one failed (D-035; the worked example is
`out/fab/07-FAB-ACCEPTANCE.md`):

| Gate | Who applies it | Question | On this board |
|---|---|---|---|
| File intake | the fab's automated front end | are the Gerbers and drill readable, complete, self-consistent? | **PASS** |
| DFM review | a fab engineer | can it physically be built? | **PASS with 3 waivers** — J11's annular ring, heatsink thermal vias, flush end-launch SMA edge clearance; all deliberate, all documented (D-024, D-030, D-032), each needing a conversation rather than a design change |
| Design completeness | nobody but you | will it work? | **FAIL** — 51% routed, and one real short |

A fabricator does not have your netlist and will build exactly the copper you
send, so the third gate is never checked for you. See the `pcb-emit` skill for
what goes in the package.

## Before saying it is finished

- [ ] `check` exits 0
- [ ] KiCad ERC has no errors
- [ ] `compare` is equal-or-better on every axis
- [ ] `references` exits 0
- [ ] DRC `violations` and `schematic_parity` both 0, against the vendor's
      own `.kicad_dru`
- [ ] the board file DRC ran on is newer than the design source, and contains
      the copper you think it does
- [ ] tests pass
- [ ] `references --update REFERENCES.md` run, so the document is not stale
- [ ] anything load-bearing recorded via the `decision-record` skill
- [ ] for a board with regulators and a supervisor: `knowledge/analysis_checklist.md` items 1-4 and 17-19
      done (power-down sequencing on every path, reset thresholds against load minimums, supervisor
      fault-injection tests per `knowledge/supervisor_testing.md`), and the circuit checks in
      `knowledge/power_design.md` applied

## Use `bdgen verify` for a board; `bdgen check` judges the design

They answer different questions and a clean answer from one says nothing about
the other. For one afternoon the design was clean at zero rule errors while
the board it produced carried 201 shorting items.

```
bdgen verify out/board/alpha15.kicad_pcb        # exit 1 if unacceptable
bdgen verify <pcb> --waivers none --json
```

It exists because every false result this project has produced came through the
same *tooling* hole: a number was cheap to get and did not mean what it said.
Three properties, each closing one:

**Completion is measured from the board file, never reported by what made it.**
`RouteResult.completion` counts nets *committed*, not nets committed
**legally** -- `RouteGrid.commit` claims cells without checking them, because
every caller until recently came from `route_net`, which only searched legal
cells. A run that committed 272 conflicting paths reported **76.19%** on a
board with 201 shorting items and 501 clearance violations, and nothing in the
flow disagreed with it.

**A waiver is a declaration, not a shrug.** Each names a type, a bound, and a
reason, and the SMA waiver names its six refdeses so a nineteenth edge
violation elsewhere cannot hide behind eighteen legitimate ones. Waivers shrink
silently and **grow loudly**. This board's 71 errors are all three documented
D-035 waivers; "71" reads identically whether it is those or seventy-one new
shorts, and during development it was misread as new defects twice and as
harmless once.

**Some classes are never waivable.** `shorting_items`, `clearance`,
`tracks_crossing` -- a waiver naming one is itself reported as a failure.

### What it found the day it was written

Two things nobody had seen, both hiding inside numbers that were being quoted:

**"DRC 71" was hiding 254+ real fab defects at warning severity.**
`kicad_pcb.drc` defaults to `--severity-error`, so `hole_to_hole` 199+,
`via_dangling` 23, `holes_co_located` 14, `isolated_copper` 14,
`copper_sliver` 2, `track_dangling` 2 were all invisible. A fabricator cannot
build any of them.

**Counts of 199 are a reporting cap, not counts.** KiCad stops listing a type
at the cap, and four classes sat at exactly 199. Every "about 400 silk
overlaps" figure this project repeated was a lower bound read as a total.
`verify` labels capped types explicitly.

**"499 unconnected items" was never the routing gap.** Broken down by net it is
GND 284, VDD_1V2_DDR 112, VDD_1V8 82 -- *plane* nets whose pads have no via to
their pour. That is why the number is 499 on the routed board, 499 on the
five-signal-layer board, and 499 on the **empty** board of D-035: signal
routing barely moves it. The power distribution was substantially unconnected
for the life of the project because one number was read as measuring something
it never measured.

## A guard that rejects everything looks exactly like a guard that works

Two guards were written against `RouteGrid.claims` for a net id. `claims` is
rip-up bookkeeping keyed `name -> (cells, vias)`; the id is in `grid.net_id`.

* `planevia.claim_on_grid` reserved **nothing**, so 879 plane vias went down as
  unclaimed copper and the router routed over them: 191 shorting items.
* `route.preroute_legal` compared an int against a tuple and returned False for
  every path it was ever handed -- while *appearing* to correctly reject an
  illegal negotiation.

Both are pinned by tests now. The general rule: a guard that has never returned
*true* on input you know to be good has not been tested. Feed it a known-good
case before trusting a rejection.

## Before believing an A/B, prove the arms differ

Same shape as the broken guard, one level up: a control that is not
controlling. An A/B on the many-load LDO anchor filtered `cons.proximity` to
remove the constraint from the "before" arm -- but `pipeline.run` calls
`constraints.auto_load_proximity(design)` itself and never reads the
constraints object for those, so the filter was a no-op and **both arms had the
anchor**.

The tell was that the two arms agreed to the digit:

```
before   VDD_5V0_ADC  median 18.0 mm  max 36.9  span 13.4%
after    VDD_5V0_ADC  median 18.0 mm  max 36.9  span 13.4%
```

Placement is deterministic per seed, so identical arms are exactly what a
no-op patch produces. Two habits that catch it:

- **Assert the independent variable actually changed.** Print the thing you
  think you varied -- here, the number of anchors the constraint generator
  emits -- and fail loudly when the arms report the same value.
- **Toggle the switch the code reads, not one that looks equivalent.** The
  working control set `MAX_ANCHOR_BLOCKS = 0`, which is the constant the anchor
  itself consults.

Identical results across arms is never evidence of "no effect" until you have
shown the arms were different. On a deterministic pipeline it is much more
often evidence of a broken experiment.


## A blanket `sed` edits lines you have never read

Replacing a reference designator with

```
sed -i 's/wire_named(b, "U34", {/wire_named(b, "U80", {/' design.py
```

hit **two** call sites. One was mine; the other had been wiring U34's op-amp
supplies since long before. The damage was then hidden twice over:

- `synth.wire_named` **silently discards pin names the part does not have**. It
  returns them as a "missing" list that most callers drop. So the LT3045
  accepted `{"V+": ..., "V-": ...}`, matched neither, and wired nothing.
- The loss surfaced as `erc.unconnected_power` on **U34** — a part I had not
  touched — two rule-runs later.

The tell was that the error appeared on a reference that was not in the diff.
**When a failure names something you did not edit, suspect the edit anyway**:
a blanket substitution has no idea what it is editing.

Prefer an anchored edit over a pattern that could match twice, and after any
`sed -i`, `grep -n` for the *new* text and count the hits.

## Multi-pin power devices break pin-counting ERC

A real switching regulator entered the design and `erc.net_drive` immediately
reported `net SW_VDD_3V3 has 5 simultaneous drivers`. The LT8645S has five SW
pins and its datasheet says "tie these pins together"; the LT8610AC has three.
One silicon switch, five pads.

Two changes, and both were needed:

- **The rule now counts devices, not pins** (`{c.ref for c in drivers}`). A
  part whose datasheet says to tie pins together is one driver however many
  pins it uses.
- **The library types SW as `PASSIVE`.** KiCad's own ERC has no notion of
  "same device", so any driver-ish type produces "Pins of type Power output
  and Power output are connected" in `kicad-cli sch erc` regardless of what
  bdgen thinks. The regulated output is the rail *after* the inductor; the
  switch node is not a power output.

Fixing only the bdgen rule leaves the KiCad ERC failing, and fixing only the
pin type leaves the bdgen rule wrong for the next part.

## An open-drain output with no pull-up and no reader is not a signal

Wiring each buck's `PG` to its own `<rail>_PG` net produced three single-pin
nets and three KiCad `isolated_pin_label` warnings. Open-drain outputs are
meant to be **wired together**: one shared `SUPPLY_PG` node with a single
pull-up is low until every regulator is in regulation, which is both the
correct topology and one net instead of three.

`isolated_pin_label` is worth reading carefully rather than filtering. It is
KiCad saying a named connection point goes nowhere, which on a freshly wired
block usually means the wiring is half-finished.

## Tests that encode the old broken state should fail when it is fixed

Replacing six placeholder regulators broke five tests, and every one was
correct to break:

| test asserted | why it broke |
|---|---|
| `len(design.instances) == 436` | a buck needs an inductor, divider, RT and boost cap where an LDO needed none — 457 now |
| `rated_ma(U21) == 200.0` | U21 is no longer the 200 mA placeholder; it is a 3.5 A LT8610AC |
| `"VDD_3V3" in found` | the 5 A rail is fixed, so it is correctly no longer flagged |
| DRC/ERC violation lists | new parts, new warnings |

Update them to assert the *new* truth plus what remains open — `assert fixed
not in found` is a better regression guard than deleting the test. Where the
population itself grew, stop asserting a literal: the subject of
"every unit is drawn exactly once" is not how many units there are.

And when something genuinely regresses and you cannot fix it now, record it
with `@pytest.mark.xfail(strict=True, reason=...)` carrying the measurement.
`strict=True` makes it fail again the moment it starts passing, so the marker
cannot go stale silently. Skipping hides it; deleting loses it.
