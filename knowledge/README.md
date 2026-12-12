<!-- doc: title="Learnings" status=current date=2026-12-01 owner=futureproofbear -->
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
| [part_verification.md](part_verification.md) | right part, right footprint, right datasheet: register, gate, pad coverage, what a datasheet pass finds |
| [analysis_checklist.md](analysis_checklist.md) | the 25 analyses and checks (thermal, stability, sequencing, WCCA, return paths, current, crosstalk, DFM, derating, jitter, vibration, fatigue, radiation, FMECA, outgassing, FPGA fit, power-down sequencing, reset coverage, supervisor fault injection, latch-up response, pre-layout SI/PI, EMC, reliability prediction, mass budget, design document) and their stages |
| [vendor_package.md](vendor_package.md) | the turnkey design-and-assembly package: release gate with owner waivers, part-by-part and neutrality checks, independent review, contents (relative mechanical dimensions, target stack-up, tenting, flying probe, re-capture netlists), how the builder is made |
| [design_document.md](design_document.md) | the design document: baseline design only, structure, one analysis chapter per discipline, results only from the board that will be built |
| [power_design.md](power_design.md) | regulator capacitors (type, at the pin, feed-forward), soft-start against trips, reset thresholds against load minimums, eFuse OV dynamics, power-down sequencing, copper under BGAs |
| [simulation_tools.md](simulation_tools.md) | command-line open-source/free simulation toolchain: ngspice (with vendor PSpice models), Elmer FEM, openEMS + gerber2ems, scikit-rf, PyBERT; install traps and validation habits |
| [supervisor_testing.md](supervisor_testing.md) | power supervisor firmware: the 12 fault classes, how to fake the hardware, what each test checks |
| [system_engineering.md](system_engineering.md) | interfaces between units: why each unit's own check is not enough, the cross-unit checker and the system-engineer agent |
| [working_with_agents.md](working_with_agents.md) | how the person and the agent work best together on a board |
| [design_review.md](design_review.md) | reliability and redundancy: failure rate against part count, where the redundancy sits |
