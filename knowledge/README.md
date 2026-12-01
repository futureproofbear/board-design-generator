# Learnings

Generic, reusable lessons from real designs: one file per topic. Each entry says what to do, why, where
it was learned (no proprietary details: "a private design" is enough) and how sure it is:

- **measured**: checked with numbers on a board or a tool run
- **observed**: seen once, plausible, not measured
- **reference**: from a vendor guide or paper, cited

When a learning changes how a task should be done, update the skill for that task as well.

| file | topic |
|---|---|
| [ddr4_routing.md](ddr4_routing.md) | DDR4 fly-by placement and routing, scripted and by hand |
| [bga_escape.md](bga_escape.md) | BGA fan-out, escape channels, via sites |
| [routing_flow.md](routing_flow.md) | critical nets by hand, autorouter for the rest, cleanup |
| [routing_completion.md](routing_completion.md) | closing the last open connections: escape state, fan-out, rip-up, verification |
| [routing_practice.md](routing_practice.md) | rules for every net (outer layers, geometry, joints, loops, pairs) and the scripted clean-up |
| [pcb_standards.md](pcb_standards.md) | IPC-6012 classes, IPC-2221B spacing and lands, ECSS-Q-ST-70-12C limits, choosing a build standard |
| [placement.md](placement.md) | block-first placement, decoupling under BGAs, floorplan iteration |
| [schematic_generation.md](schematic_generation.md) | generating KiCad schematics from code |
| [power_simulation.md](power_simulation.md) | power-electronics simulation with bdgen.sim: models, runs, checks, lessons |
| [kicad_python.md](kicad_python.md) | pcbnew / kicad-cli scripting pitfalls |
| [working_with_agents.md](working_with_agents.md) | how the person and the agent work best together on a board |
| [design_review.md](design_review.md) | reliability and redundancy: failure rate against part count, where the redundancy sits |
