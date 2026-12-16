# Changes

Newest first. One entry per merged PR (or per change that reached main another way). Format and significance levels: AGENTS.md, "Before you finish" item 1. The daily brief reads this file.

Entries marked `backfilled` were generated on 2026-12-12 from the merged PRs and direct pushes since 2026-12-01 (title and first sentence of the PR description); their significance was not classified.

## 2026-12-16 · significant · stackup-symmetry · #16
- What: new tools/stackup_check.py (plain Python): copper weight and dielectric thickness/type must mirror about the board's centre; tools/fab_ready.py runs it as `symmetry` (FAIL), and bdgen.stackup.Stackup.check() reports it for designs in code. knowledge/power_design.md, pcb_standards.md, analysis_checklist.md item 21 and the fab-release skill say to check it before impedance is solved. Tests added. The check also finds the ALPHA15 carrier example unbalanced (BDG-O-003).
- Why: a routed private 14-layer board with a 1 oz plane opposite a 0.5 oz signal layer passed every gate and was returned by the fab at quotation.
- Read first: tools/stackup_check.py; knowledge/power_design.md (copper weight mirrors)
- Affects units: yes (run stackup_check on every board; fab_ready fails on an unbalanced stack-up after the pin bump)
- By: futureproofbear with Claude Code

## 2026-12-14 · notable · fab-ready-numeric-pn · #15
- What: tools/fab_ready.py no longer takes an all-digit part number ending in a letter (Würth 9774025243R, an SMT nut) for a value such as "4700R": the value-like test allows at most 5 digits. fab-release skill section 1: a lesson on stack-up dielectric constant and JLC's engineering review for boards over 10 layers.
- Why: found preparing a private 14-layer board's fab package (fab_ready parts FAIL on the two nuts; impedance study on JLC's materials).
- Read first: .claude/skills/fab-release/SKILL.md (Stack-up Dk)
- Affects units: no (a false FAIL removed)
- By: futureproofbear with Claude Code

## 2026-12-14 · significant · obc-lessons-p3 · #14
- What: tools/route_audit.py's dangling-end test joins a track end by its round end (half the track width) against pads and tracks of its net, as KiCad does; it tested the centre point only, so ends overlapping their pad or track by width counted as dangling (64 -> 4 on a private 14-layer board). Lessons: knowledge/routing_practice.md (the audit fix; current check after every stub deletion on a power net), knowledge/routing_completion.md (a deleted one-layer via leaves its track dangling), knowledge/placement.md (asymmetric bottom-side part at 180 degrees: read the pads back). board-layout skill points at them.
- Why: found while cleaning up a private design's routed board (2026-12-14).
- Read first: knowledge/routing_practice.md (route_audit.py bullet)
- Affects units: yes (dangling-end counts fall when route_audit is re-run after the pin bump)
- By: futureproofbear with Claude Code

## 2026-12-14 · notable · obc-lessons-1214 · #13
- What: lessons from a 14-layer flight board's tidy and stage 7 simulations. knowledge/routing_practice.md: KiCad measures fine-pitch pair pad exits as a coupled section (start one exit at 45 degrees); the guards a route tidier needs beyond clearance (connectivity per edit group, no longer/narrower power copper, no pour intrusion, no sharper corner or U-turn, stubs left alone, vias clear of board-level mask openings); a GND stitching-pitch rule (λ/20, cited). knowledge/kicad_python.md: DRC findings that depend on copper elsewhere (compare by counts, bisect); analyses read fills saved with the project rules. knowledge/simulation_tools.md: OPENBLAS/OMP threads under a memory cap, ngspice T-line REL = ABS = 10, LTspice .nodeset and syntax conversions. knowledge/power_simulation.md: loop/PDN scripts read compensation from the netlist. knowledge/power_design.md: load the core regulator in power-down checks; MLCC DC-bias proxy trap. board-layout and post-layout-analysis skills point at them.
- Why: found on a design repo's board (Kaki-OBC OPEN rows OBC-O-014, OBC-O-016, OBC-O-035; Kaki-OBC #189, #196).
- Read first: knowledge/routing_practice.md (last section)
- Affects units: no (lessons only)
- By: futureproofbear with Claude Code

## 2026-12-14 · routine · claude/project-thread-nfls7e · #12
- What: fab-release skill step 5: announce each release step where the design repo's rules say, or say in the PR that the notice was not sent.
- Why: design repos now post every PR state change to a team chat channel, with a separate channel for fab releases.
- Read first: .claude/skills/fab-release/SKILL.md (5)
- Affects units: no
- By: cjho83 with Claude Code

## 2026-12-14 · notable · claude/project-thread-vka6y5 · #11
- What: tools/fab_stock.py (BOM stock and price against the JLC parts library, DigiKey and Mouser; buckets, FAIL/WARN rules, dated CSV/JSON snapshot) and tools/fab_report.py (generated FAB_REPORT.md with a machine-readable marker, MANIFEST.sha256 and the manifest digest a sign-off names); fab-release skill steps 3a and 5; knowledge/vendor_package.md §7; tests/test_fab_release.py.
- Why: a design repo wants every board order to go through a fab-release PR with a fab report, a parts availability check and pricing; stock checks so far were one-off scripts. First run on a routed power prototype found a resistor with no stock anywhere and an IC the assembler had 5 of.
- Read first: .claude/skills/fab-release/SKILL.md (3a, 5)
- Affects units: yes (design repos bump the pin to run fab releases)
- By: cjho83 with Claude Code

## 2026-12-13 · notable · placement-bga-field-feasibility · #9
- What: knowledge/placement.md: a feasibility floorplan must close the other side under every BGA (own decoupling, same-bus clamshell partner or a card above only); area density alone called a board "fit" that left four BGAs without a site. placement-practice skill: the rule added to the floorplan table.
- Why: found in a block-level placement study on a stack board, by applying the existing via-field lessons; the study had passed on area.
- Read first: knowledge/placement.md (the new entry after "Budget the edge length")
- Affects units: no
- By: futureproofbear with Claude Code

## 2026-12-13 · notable · claude/project-thread-kszsi6 · #10
- What: two power-simulation lessons in knowledge/power_simulation.md: behavioural outputs must draw their load from their supply (with lower bounds on drain checks), and simulation decks read part values from the generated netlist with a repository gate against the schematic and BOM.
- Why: a design repo's drain check passed with a negative current, and its decks kept retyped values after schematic changes and a part swap.
- Read first: knowledge/power_simulation.md (last two sections)
- Affects units: no (lessons only)
- By: cjho83 with Claude Code

## 2026-12-12 · notable · KAKI-427-layout-guide · #4
- What: Board-layout, post-layout-analysis and fab-release skills; layout tools (tidy_routes splits tees and never touches locked copper, redraw45, route_metrics, stitch_pads, hole_keepout, hole_spot, clear_spot, copy_net_copper); 2026-12-13: the route-tidy finishers from Kaki-EPS Boards A and B (angle_fix, octi_reroute, tidy_pipeline.sh, clearances as options, Kaki-EPS EPS-O-040) and their lessons (a tidy pass can open a near-T junction, DRC with opens after every pass; DRC only on a board saved with refilled zones); fab_ready and fab_outputs (vendor BOM/CPL, FAB_NOTES with a generated doc header, `--part-map` for vendor-only substitutes, JLC Comment column carries the part number).
- Why: Kaki-EPS bench prototype Board A went from a clean DRC to an orderable package; each step and trap found there is now a check or a skill step. Closes BDG-O-001. The finishers took both Kaki-EPS bench boards to 0 jogs, odd angles, acute and unmitred corners (cjho83).
- Read first: .claude/skills/board-layout/SKILL.md, .claude/skills/fab-release/SKILL.md
- Who needs to know: anyone placing, routing or ordering a board with bdgen (Kaki-EPS Board B, CJHo)
- By: futureproofbear with Claude Code (finishers by cjho83 with Claude Code)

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
