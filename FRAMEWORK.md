<!-- doc: title="Using bdgen as the board-design framework" status=draft date=2026-12-01 owner=futureproofbear -->
# Using bdgen as the board-design framework

bdgen is the shared framework for board design: parts, schematic, checks, placement, routing, and the
skills and learnings that go with them. Each board lives in its own design repo and includes bdgen as a
git submodule. The framework holds nothing specific to a proprietary design.

## The boundary: what goes where

| In the framework (this repo) | In the design repo |
|---|---|
| the design model, rules, KiCad backends, placement and routing engines | the design: parts chosen, nets, blocks, floorplan, stackup choice |
| parts whose data comes from public datasheets, with the source cited | parts under NDA or with confidential data; design-specific pin maps |
| generic learnings: a practice, a pitfall, a measured rule of thumb | the evidence and numbers from that design |
| skills and agents that apply to any board | decisions (`DECISIONS.md`), reviews, generated output |
| `examples/alpha15`: an open board used as the reference example and regression fixture | |

Before anything moves from a design repo into the framework, strip it of the design's names, nets, part
choices, dimensions and results. A learning is written as "on a 0.8 mm BGA, one trace per channel between
via rows; plan the layer per byte lane before routing", not as "on our board, U2 row P was blocked by A5".
If a learning cannot be stated without the design's details, it stays in the design repo.

## Design repo layout

```
my-board/
  bdgen/                 submodule: this framework, pinned to a commit
  design/                the board in code: spec, parts selection, circuit, blocks, floorplan, stackup
  hw/                    generated KiCad output (schematic, placement, routing boards) and reports
  docs/                  decisions, reviews, ICDs
  .claude/               the design's own skills/notes; the framework's skills come with the plugin
```

Set up:

```
git submodule add https://github.com/futureproofbear/board-design-generator.git bdgen
git submodule update --init
python -m pip install -e bdgen          # or put bdgen on PYTHONPATH
set BDGEN_DESIGN_PATH=design            # where bdgen's agent and CLI look for design modules
```

The skills and agents come as a Claude Code plugin (`.claude-plugin/` in this repo, which is also its own
marketplace). A design repo enables it for everyone who works in it, in its committed
`.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "bdgen-marketplace": {"source": {"source": "git", "url": "https://github.com/futureproofbear/board-design-generator.git", "ref": "main"}}
  },
  "enabledPlugins": {"bdgen@bdgen-marketplace": true}
}
```

Each person still installs it once on their machine (`claude plugin install bdgen@bdgen-marketplace`).
Skills under `bdgen/.claude/skills` would also load on their own once Claude reads a file inside the
submodule; if a skill then shows twice (bare and as `bdgen:<skill>`), use the plugin one.

Update the framework in a design repo deliberately (`git -C bdgen pull`, run the design's checks, commit
the new submodule pointer), so a design never changes because the framework moved underneath it.

## Stages and gates

A board moves through ten stages in order. Each stage has a gate, and the next stage does not start until
the gate passes; a change late in the flow (a part swapped, a footprint fixed) sends the board back to the
earliest stage it touches, and every gate from there is run again. `tools/stage_gate.py` runs a design's
gates (declared in its `stages.toml`) in this order and reports the stage the board has really reached;
`status --md` writes that as a page for the design record, `--quick` skips gates marked heavy.

| # | Stage (key) | Output | Gate (typical commands) |
|---|---|---|---|
| 0 | Requirements and interfaces (`requirements`) | requirements, interface documents | signed off (signoff gate on the document's status line); interfaces consistent across units (`icd_check.py`) |
| 1 | Part selection (`part-selection`) | BOM with exact ordering codes | every part number in the register (`part_register.py init`), ordering code decoded, availability and grade checked |
| 2 | Part intake (`part-intake`) | symbols, pin tables, footprints | `part_register.py gate`: every non-passive footprint compared with its datasheet and "match" |
| 3 | Schematic (`schematic`) | schematic, netlist, BOM | ERC clean, rule checks (`design-check` skill), `pad_coverage.py`, interfaces consistent across units again (`icd_check.py`), readability review of the rendered pages signed off (`knowledge/schematic_generation.md`: integrated, wired, organised by function, no sparse pages) |
| 4 | Pre-layout analysis (`analysis`) | power budget, protection thresholds and latch-up response, timing, thermal budget, regulator stability, power-up and power-down sequence and inrush, worst-case circuit analysis, reset coverage, supervisor firmware fault injection; pre-layout signal and power integrity with the routing-rules table; EMC plan; first pass of derating, vibration and shock, radiation per part and FMECA; reliability estimate; mass and mechanical budget; the design document | each margin inside its limit (the design's own checker scripts); `knowledge/analysis_checklist.md` items 1-4, 17-24 and the stage-4 first pass of 9, 11, 13, 14; design document with a chapter per discipline (`design_document.md`, item 25) |
| 5 | Floorplan and placement (`placement`) | placed board | courtyard and height checks, placement rules (`placement-practice` skill), parts in functional groups and mounting-hole copper keep-outs (`board-layout` skill), the placement rendered and looked at |
| 6 | Routing (`routing`) | routed board | DRC clean with 0 unconnected at all severities against the fab's rule file, `verify_board`, locked copper unchanged except as intended, `route_audit.py`, `route_metrics.py` at 0 jogs, odd angles, acute and unmitred corners, copper plots looked at (`board-layout` skill), length and skew checks |
| 7 | Post-layout simulation (`post-layout`) | SI, PDN, thermal, return-path, copper current, crosstalk, power-stage parasitics and DFM reports, as the board's contents require (`post-layout-analysis` skill) | each result inside its pass criterion; `knowledge/analysis_checklist.md` items 1 and 5-8; an item judged not applicable recorded with its reason |
| 8 | Release (`release`) | fab package (`fab-release` skill: `tools/fab_ready.py`, `tools/fab_outputs.py`): Gerbers, drill, BOM, placement file, notes; derating, jitter, mechanical, radiation, FMECA, materials and FPGA-fit signoffs where they apply | stages 2-7 re-run on the final files, package checked, export check signed off; checklist items 9-16, 22 and 23 signed off or marked not applicable; design document regenerated from the final board (item 25) |
| 9 | Bring-up (`bring-up`) | test results | the test plan's results recorded |

Rules: a gate is a command (exit 0 = pass) or a signoff (a file that exists and says so), never a
statement in a chat; a stage with no gate does not pass; a gate is not loosened to make it pass (an allow
list entry cites the datasheet line that justifies it). `examples/stages.example.toml` is a starting file.

Turnkey path: when a supplier does the layout and assembly, a vendor package is released after stage 4, built by a
gated builder that refuses to run while a stage 0-4 gate fails without an owner-written waiver, checks every part
and the neutrality of every file, and is reviewed independently before release (`knowledge/vendor_package.md`).
The in-house layout (stages 5-7) may run in parallel; the post-layout analyses then run on both layouts.

**Interfaces between units.** A unit that checks only its own pin table can pass every gate and still clash
with another unit on a shared connector. When a board is one unit of a system (a stack, a backplane, a
harnessed set of boxes), stages 0 and 3 add an interface-consistency gate: `tools/icd_check.py` compares the
system ICD with every unit's pin tables (same signal per pin, one driver, safety lines alone on their pins, no
unit on another unit's pin, matching directions and levels) and exits 1 on any error. The `system-engineer`
agent runs it, reviews what a script cannot see (pull resistors, safe states, power numbers, bought boards,
open items) and drafts change requests; it never edits another unit's repo. It is also run whenever a
connector pin, ICD row or pin map changes, and before release (`knowledge/system_engineering.md`).

## The flow

```
parts library ─► circuit (Python) ─► checks ─► schematic, netlist, BOM, design rules
                                        │
                                        ▼
         floorplan (blocks) ─► placement in blocks ─► fan-out / escape ─► routing ─► checks
```

1. **Parts.** `part-intake` skill. Every pin from a cited source (datasheet table or vendor file);
   placeholders are reported until replaced. Every part number also gets a row in the design's datasheet
   register (`tools/part_register.py`: datasheet, revision, SHA-256, footprint basis, land-pattern check
   with the numbers compared), and `tools/pad_coverage.py` lists footprint pads no symbol pin covers. Both
   are gates before a board goes out: the register passes only when every non-passive part is "match", and
   pad coverage only when each uncovered pad is allowed by a cited datasheet line
   (`knowledge/part_verification.md`).
2. **Circuit.** Parts, nets, rails and reusable sub-circuits in Python. Constraints (net class,
   impedance, differential pair, length group, via limit) are attached here once and flow to the rules,
   the KiCad design rules and the routers.
3. **Checks.** `design-check` skill: the rule engine (structured findings with fix hints), KiCad ERC/DRC,
   pin-data provenance.
4. **Floorplan and placement: block-first by default.** A floorplan of blocks (by a person or an agent,
   reviewed as a picture), deterministic placement of each block's parts inside it, then the electrical
   acceptance measures (decoupling loop, oscillator to consumer, regulator to load, port nets, matched
   skew). The optimiser in `bdgen/layout` is an option for refining inside blocks, not the default:
   see `RETROSPECTIVE.md` for why global metrics alone gave electrically wrong placements.
5. **Routing**, after the scripted fan-out and escape, in three steps and a finish. Boards are never sent to cloud
   routing services.
   1. **Pre-route the critical nets and lock them.** `bdgen.layout.critical.classify()` lists them with a
      reason each: memory buses, differential pairs, clocks (oscillator and crystal nets, clock pins),
      analog and sense traces (Kelvin pairs, regulator feedback, references), and the power rails that
      are not planes (including the current path through shunts). Route these by hand in KiCad, or by
      their own script under their rules (DDR: plan the bus, then route, `knowledge/ddr4_routing.md`),
      and **lock** them. Locked copper is the hand-over: it marks a net as done by a person.
      Length matching belongs to this step: `tools/length_tune.py --locked --add NET=MM` lays serpentines
      on the net's straight tracks (outside the BGA courtyards given with `--avoid`), clear of other
      copper by the given clearances, and keeps the lock.
   2. **Autoroute the rest with Freerouting**, locally, in batches: GPIO, buses, general passive
      connections. A net in the step-1 list or with any locked copper is never given to the autorouter,
      not even to reroute around a stuck net.
   3. **Clean up.** `tools/route_cleanup.py` does the mechanical part on unlocked copper (merges collinear
      pieces, removes dangling stubs, duplicate tracks and single-layer vias, every change checked against
      connectivity and the saved board checked again)
      and lists what needs judgement with coordinates: acute and right angles, short jogs, nets with too
      many vias. The person then spends 15 to 30 minutes on that list and the board's look, then DRC.
      Single fixes from the command line (move a part, add a via with its tie, remove a track) go through
      `tools/board_edit.py`, which reloads the saved board and checks the net of every item it added.
      For pins with no way out: `tools/via_site.py` (what blocks a via, where one fits),
      `tools/fit_part.py` (where a part fits, each pad clear of other nets) and `tools/part_remove.py`
      (remove a part and list the copper that only served it).
   4. **Finish and tidy** to the rules for every net (`knowledge/routing_practice.md`): long runs off the
      outer layers (`tools/move_inside.py`, `tools/restore_runs.py`), exact joints and 45/90-degree runs
      (`tools/tidy_routes.py`), dead ends by KiCad's DRC (`tools/rm_dangling.py`), loops on signal nets
      (`tools/prune_loops.py`); measured by `tools/route_audit.py`, `tools/overlap_joints.py` and
      `tools/pair_together.py`. Teardrops last. Build standard: `knowledge/pcb_standards.md`.

   Late changes to a routed board: `tools/place_new.py` finds spots for new parts with their real
   footprints, `tools/sync_netlist.py` carries a changed netlist onto the board keeping its copper.

## Learnings and skills

- `knowledge/`: generic learnings, one file per topic, each entry with where it was learned (design and
  date, no proprietary details) and how sure it is (measured, observed once, from a reference).
- `.claude/skills/`: how to do a task with the framework. A skill is updated when a learning changes how
  the task should be done; the learning itself goes in `knowledge/`.
- `RETROSPECTIVE.md` and `TODO.md`: the framework's own history and open work.

## Machine settings

| variable | default | used by |
|---|---|---|
| `BDGEN_DESIGN_PATH` | current directory | agent and CLI: where design modules are imported from |
| `KICAD_SYMBOL_DIR` | searched in the standard KiCad install locations | KiCad symbol libraries |
| `KICAD_CLI` | searched in the standard KiCad install locations | kicad-cli (ERC, DRC, exports) |
| `BDGEN_PYLIB` | unset | `tools/_boardgeo.py`: a folder holding shapely for KiCad's Python (`redraw45.py`, `stitch_pads.py`, `clear_spot.py`, `hole_spot.py`); or `--pylib DIR` |
| `BDGEN_JAVA` | `java` on the PATH | Freerouting |
| `BDGEN_FREEROUTING_JAR` | `~/tools/freerouting/freerouting-2.3.0.jar` | Freerouting |
| `BDGEN_FREEROUTING_ARGS` | empty | `tools/freeroute.py`: extra Freerouting 2.x settings as `--key=value` words, e.g. `--router.fanout.enabled=false --gui.enabled=false` |
| `BDGEN_FREEROUTING_VIA_IN_PAD` | off | `tools/freeroute.py`: allow vias inside SMD pads (filled and capped via-in-pad builds only); 1/0, true/false, yes/no, on/off |

`tools/freeroute.py` always runs Java with `-Djava.awt.headless=true`: with a GUI, an exception inside Freerouting
opens a dialog nobody sees and the run blocks until its timeout.
