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

## The flow

```
parts library ─► circuit (Python) ─► checks ─► schematic, netlist, BOM, design rules
                                        │
                                        ▼
         floorplan (blocks) ─► placement in blocks ─► fan-out / escape ─► routing ─► checks
```

1. **Parts.** `part-intake` skill. Every pin from a cited source (datasheet table or vendor file);
   placeholders are reported until replaced.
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
5. **Routing.** Scripted fan-out and escape, a planned and scripted route for critical buses (DDR),
   Freerouting run locally for the rest, hand routing in KiCad where needed, then the checks again.
   Boards are never sent to cloud routing services.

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
| `BDGEN_JAVA` | `java` on the PATH | Freerouting |
| `BDGEN_FREEROUTING_JAR` | `~/tools/freerouting/freerouting-2.3.0.jar` | Freerouting |
