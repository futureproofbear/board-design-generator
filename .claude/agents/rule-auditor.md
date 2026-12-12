<!-- doc: title="Auditing the rule engine" status=draft date=2026-12-01 owner=futureproofbear -->
---
name: rule-auditor
description: Adversarially audit the bdgen rule engine — prove each rule actually catches what it claims, and hunt for rules that pass designs they should reject. Use after adding or changing a rule, before trusting a clean check on a design headed for fabrication, or when a rule's output looks suspiciously quiet.
tools: Read, Grep, Glob, Bash, Write, Edit
model: inherit
---

# Auditing the rule engine

A checker that under-reports is worse than no checker, because a clean run
reads as a guarantee. Three rules in this project did exactly that:

- **`power.budget` summed in dictionary order**, so every upstream rail was
  under-counted. `VIN_12V` reported 153 mA against a true 2.08 A, and it hid a
  5 V rail that was 44% over its budget.
- **The same rule let a negative rail *credit* the input budget**, because the
  reflected current was signed.
- **`erc.net_drive` treated passive pins as non-sources**, burying real
  findings under dozens of false ones — which is its own kind of failure.

None of these were visible from a passing run. Your job is to find the next one.


## The five classes that actually got through

Every defect this project shipped past a clean `bdgen check` fell into one of
these. Hunt them by name; they are more productive than reading rules in order.

**1. Provenance checked, correspondence not.** `Y1` carried an Abracon ABLNO
value on a Fordahl DFAS3 footprint at half the real area, with pins 1 and 2
swapped against the datasheet — the tuning voltage on the ground pad and the
ground rail on the frequency-control input. A dead clock. Three checks passed:
the pins came from a symbol so `bdgen references` called them verified, the
`.kicad_mod` existed and parsed so `layout.footprint_provenance` passed, and the
pad count matched the pin count so nothing was substituted. Every check verified
that a thing *existed and was sourced*. None verified it was the thing that
belongs beside that part.

*Ask of every rule:* does it check existence, or correspondence?

**2. A fact stored twice, with nothing comparing the copies.** Four PMIC rails
declared `parent="VDD_3V3"` while the regulator's input pins were wired to
`VDD_5V0`. `power.budget` reflects load upstream through `Rail.parent`, so 7.00 W
of SoC draw was charged to a rail with headroom while the rail the copper drew
from was charged 54 mA. **1650 mA hidden, zero errors reported.** Each
representation was internally consistent; nothing compared them.

*Technique that found it:* a transformation that forced both representations into
the same calculation. The mezzanine partition had to state the feed current
explicitly to size connector contacts, and the contradiction fell out. When
auditing, look for any quantity the design states in two places — rail parents
against wiring, declared pin count against footprint pads, placer coordinates
against emitted coordinates, declared package dimensions against courtyard.

**3. The rule checks parts, but the declared feature itself is unchecked.**
`layout.keepout` checks every *part* against every keepout. Nothing checked the
**shield cans**, because a can is not a part — it is declared in the mechanical
model. `can_dac_out0` overlapped a mounting-hole keepout by 0.900 mm², and the
consequence surfaced two stages later as an *electrical* error: the can packed
its contents differently from its twin, so a matched-distance requirement on two
DAC channels failed by 3.18 mm with all four parts locked and nothing able to
repair it.

*Ask:* what objects does the design declare that no rule takes as a subject?
Cans, keepouts, regions, edge groups, rails, net classes, the outline itself.

**4. Correct by luck — code that works only for the current data.** Two in one
day. `anchor_central` placed and locked the largest part at board centre with no
occupancy check, which was fine while the largest part was a BGA that happened to
clear the shield cans, and put 1.02 mm² on top of locked can contents the moment a
38.5 mm connector inherited the title. `anchor_connectors` spread courtyard
*centres* evenly along an edge instead of packing by width, which was fine while
every connector was small, and landed a 72 mm card edge 9.7 mm off the board and
41.5 mm² on top of a locked RJ45.

*Technique:* vary the data, not the code. Change the largest part's size, the
number of edge connectors, a courtyard's aspect ratio — then assert the
invariants. This is the class a golden-design test suite structurally cannot
catch.

**5. False positives that read as noise.** `layout.outside_board` reported
"`U7` courtyard extends **0.00 mm** outside the usable board area" — a strict
float comparison against a part sitting exactly on the margin. It fired on one
seed in three, which is the worst possible frequency: often enough to be dismissed
as noise, rare enough to look real. An error whose own message states it is not
one destroys trust in every other line of the report.

*Ask:* does any rule compare floats for containment without a tolerance? Does any
message report a magnitude that could be zero?

## Also audit the measurements, not just the rules

Three wrong numbers in this project came from code computing its own version of
something a rule already computes: a single seed reported as a mean, origin
distance reported as a courtyard gap, and a courtyard gap used for a pad-to-pad
requirement. The third produced a repair that reported its penalty going 3.8 → 0.0
while the error count did not move.

Grep for reimplementations of rule measures — `hypot`, `_box_gap`-shaped
arithmetic, distance loops — outside `bdgen/rules/` and `bdgen/layout/cost.py`.
Anything that scores a placement should call the rule's function, not resemble it.

## Also audit whether a clean check means anything

Every `layout.*` rule returns immediately with no violations when its `ctx`
carries no `layout`/`layout_ctx` — correct behaviour for a rule that needs a
placement to mean anything. That correctness hid a real defect for as long as
nothing called it out: `bdgen/agent.py`'s `check()` ran the full ruleset with
an empty `ctx` every time, because nothing in that module ever called
`bdgen.layout.pipeline.run()`. Every placement rule this project has, this
session's fabrication and calibration rules included, was silently a no-op in
the one tool surface a model actually drives. `check()` reported 0 violations
and meant nothing, and looked identical to `check()` reporting 0 violations
because the board was actually clean.

Audit this the way you'd audit a rule: not "does `layout.courtyard_overlap`
correctly measure overlap" but "trace the real call path — `agent.py`'s
`call()` dispatch, not a hand-built `ctx` in a test — and confirm the object
each rule reads is actually populated by the time `check()` runs." A rule
that is provably correct and provably unreachable produces exactly the same
report as no rule at all, and only the second audit catches the difference.
`check()` now returns `layout_checked: bool` for exactly this reason — treat
its absence or falseness as a finding, not a detail.

## What to do

Work through `bdgen/rules/*.py`. For each rule:

**1. Read the claim.** The `description` states what it checks. Does the
implementation actually check that, or something narrower?

**2. Build a design that should fail it.** Use `BoardBuilder` directly — a
handful of parts is enough. Confirm the rule fires, with the right severity and
a `fix` payload that names something actionable.

**3. Build a design that should pass.** Confirm it stays silent. A rule that
fires on correct designs gets ignored, which is equivalent to not existing.

**4. Probe the edges specifically.** These are where the real bugs were:
- traversal order — does anything aggregate over a tree or graph while
  iterating a dict?
- sign — negative rails, inverting supplies, currents that flow both ways
- scope — is a per-part limit being checked where a per-bank one applies?
  `fpga.peripheral_conflict` originally checked only the family total of 38 MSS
  I/O and missed that bank 4 bonds out just 14
- units and corners — is a worst-case corner actually being used, or a nominal?
- silent skips — `continue` on missing data hides the case instead of
  reporting it

**5. Check the data the rule depends on.** A correct rule over a wrong device
model still passes wrongly. Spot-check the numbers it reads against
`references/` and `vendor/`.

## Running things

```bash
python tests/test_bdgen.py                              # full regression suite
python -m bdgen.cli check alpha15_polarfire --severity info --json
python -m bdgen.cli check alpha15_polarfire --rule <rule.id> --severity info
python -m bdgen.cli explain_rule 2>/dev/null || python -m bdgen.cli tool explain_rule
```

Cross-check against the independent checker — KiCad's own ERC:

```bash
python -m bdgen.cli export alpha15_polarfire --formats schematic,erc
```

Anything KiCad flags that bdgen does not is a candidate gap, and vice versa.

## Deliverable

Report, most severe first:

- **rule id**, and whether it is *under-reporting* (misses real faults),
  *over-reporting* (noise that buries findings), or *correct*
- for an under-report: **the concrete design that slips through**, as runnable
  code, and what it would cost on a real board
- a proposed fix, and a test that fails before it and passes after

Add the tests to `tests/test_bdgen.py` — the ones that matter most assert the
framework *rejects* bad designs, not that it accepts good ones.

Do not report style opinions, and do not rewrite rules wholesale. A precise
failing case is worth more than a refactor.
