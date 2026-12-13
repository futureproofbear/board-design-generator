# Changes

Newest first. One entry per merged PR (or per change that reached main another way). Format and significance levels: AGENTS.md, "Before you finish" item 1. The daily brief reads this file.

Entries marked `backfilled` were generated on 2026-12-12 from the merged PRs and direct pushes since 2026-12-01 (title and first sentence of the PR description); their significance was not classified.

## 2026-12-13 · notable · COM-O-013-readable-schematic-engine · #PR
- What: the readable-schematic engine moves into bdgen as `bdgen.readable` (`python -m bdgen.readable --design <generator.py> --plan <plan.py> --out <folder>`): page plan, recipes, data-sheet pin styles, router, project writer, netlist pin check, ERC and drawing check. Everything unit-specific (pages, styles of its own parts, symbol units, library, project and title-block names) comes from the unit's plan; unit styles may be keyed by part key, and unused ones are reported. Tests: tests/test_readable.py (a small design drawn and checked; skips without KiCad). knowledge/schematic_generation.md and the schematic-drawing skill point at it.
- Why: two design repos carried copies of one engine kept in step by hand (Kaki-Comms OPEN COM-O-013). Proof: drawn from one design repo's own plan, the bdgen engine gives the same 30 pages byte for byte as that repo's copy (fixed hash seed), netlist 609 parts / 2050 pins 0 wrong, ERC 0, 7 drawing problems; again on that repo's working copy of 2026-12-13 (612 parts / 2056 pins). Also: the default styles gain the TPS3431 -Q1 ordering code.
- Read first: bdgen/readable/run.py (plan interface), knowledge/schematic_generation.md "The readable-schematic engine"
- Affects units: Kaki-Comms and Kaki-OBC may switch to the bdgen engine; no change needed until they do
- By: futureproofbear with Claude Code

## 2026-12-12 · notable · KAKI-427-boardB-p3-lessons · #7
- What: lessons from routing a 4-layer power prototype: zone filling and connectivity order, zone outline editing, overlapping zones, router DRC gates and the fabricator's rule file, SetField visibility, side detection with paste-only pads, tidy-up clearances; assembler part-number lookup from a full catalogue snapshot (vendor_package.md §6). tidy_routes.py warns when --cl or --hole-cl is below the board's own minimum.
- Why: each cost a debugging round on a prototype board (details stripped of design names).
- Read first: knowledge/kicad_python.md, knowledge/routing_practice.md, knowledge/vendor_package.md §6
- Affects units: no (re-run tidy with the board's clearances if it was run with the defaults)
- By: cjho83 with Claude Code

## 2026-12-12 · routine · kaki-check-status-fix · #6
- What: tools/kaki_check.py fix: the git status output was stripped, so the first uncommitted file was misread and a branch with an entry could be told it had none.
- Why: found while filing the Kaki-EPS change requests in Kaki-Stack (master copy Kaki-Stack tools/process/kaki_check.py, PR #97).
- Read first: none
- Who needs to know: none
- By: cjho83 with Claude Code

## 2026-12-11 · backfilled · direct push to main · 2fe5316
- What: Learnings: decoupling drawn at its IC, FPGA pin swaps against stale constraints
- By: futureproofbear
- Note: pushed to main without a PR.

## 2026-12-10 · backfilled · analysis-set-and-vendor-package · #1
- What: Analysis set, design document, ICD check and vendor package method
- Detail: Adds analysis checklist items 20-25 and the design-document rule, the cross-unit ICD check with tests and a system-engineer agent, notes on power design, simulation tools and supervisor testing, and the turnkey vendor-package method (knowle…
- By: futureproofbear

## 2026-12-01 · backfilled · direct push to main · 8500ee0
- What: KAKI-425 Merge block placement and routing tools (#2)
- By: futureproofbear
- Note: pushed to main without a PR.

## 2026-12-01 · backfilled · KAKI-425-placement-routing-tools · #2
- What: KAKI-425 Block placement copies, opt-in support swaps, KiCad 10 net keys, Freerouting options, lessons
- Detail: Jira: KAKI-425.
- By: futureproofbear
