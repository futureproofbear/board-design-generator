# Changes

Newest first. One entry per merged PR (or per change that reached main another way). Format and significance levels: AGENTS.md, "Before you finish" item 1. The daily brief reads this file.

Entries marked `backfilled` were generated on 2026-12-12 from the merged PRs and direct pushes since 2026-12-01 (title and first sentence of the PR description); their significance was not classified.

## 2026-12-12 · notable · KAKI-427-layout-guide · #4
- What: Board-layout, post-layout-analysis and fab-release skills; layout tools (tidy_routes splits tees and never touches locked copper, redraw45, route_metrics, stitch_pads, hole_keepout, hole_spot, clear_spot, copy_net_copper); fab_ready and fab_outputs (vendor BOM/CPL, FAB_NOTES with a generated doc header, `--part-map` for vendor-only substitutes, JLC Comment column carries the part number).
- Why: Kaki-EPS bench prototype Board A went from a clean DRC to an orderable package; each step and trap found there is now a check or a skill step. Closes BDG-O-001.
- Read first: .claude/skills/board-layout/SKILL.md, .claude/skills/fab-release/SKILL.md
- Who needs to know: anyone placing, routing or ordering a board with bdgen (Kaki-EPS Board B, CJHo)
- By: futureproofbear with Claude Code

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
