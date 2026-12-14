---
name: post-layout-analysis
description: Choose and run the post-layout analyses a routed board needs (stage 7), from what the board actually contains: switching power stages, fast interfaces, sensitive analogue, high current, heat. Use after routing and before release, after any re-route of a power stage or a fast net, and when asked whether a board needs signal-integrity, power or thermal simulation.
---

# Post-layout analysis: which simulations a board needs, in what order

The analyses themselves are items 1-8 of `knowledge/analysis_checklist.md`. The simulators and how to run them
headless are in `knowledge/simulation_tools.md`, and power-stage models and cases in
`knowledge/power_simulation.md`. This skill decides which analyses apply and in what order, and adds the one
that switching power boards most need and the checklist did not name: the switching loops extracted from the
routed copper.

Schematic-level simulations (stage 4) passing says nothing about the copper. On a private MPPT prototype
(2026-12), every converter case passed in LTspice before layout, yet nothing had checked the switch-node
overshoot on the routed loops, the heat in the FETs, or how much of the switch-node edge reached the sense lines.

## 1. Decide what applies, from the board's contents

| The board has | Run | Checklist item |
|---|---|---|
| a switching converter (any) | **power-stage parasitics, then a switching simulation with them** (below); regulator loop stability with the real output capacitors if not already done at stage 4 | new step; 2 |
| parts dissipating more than about 0.1 W | thermal on the board model (copper per layer, thermal vias, mounts; vacuum for flight) | 1 |
| tracks, necks or vias carrying more than about 1 A | copper current and DC drop (IPC-2152 at the worst-case current, narrowest point included) | 6 |
| a fast switch node near sensitive nets (sense, feedback, compensation, references, ADC inputs) | switch-node coupling: coupled length and spacing, then the worst pair simulated | 7 |
| fast digital edges or links (DDR, SerDes, LVDS, clocks; edges under about 1 ns) | return paths on every such net; signal integrity and crosstalk on the worst nets; PDN impedance where an FPGA or processor draws fast current | 5, 7, SI and PI |
| none of the fast-edge items | **no signal-integrity simulation**: state why in the report ("slowest edge X, no net longer than its critical length") rather than leaving it blank | - |
| any board going to a fab | DFM and DFA against the chosen fab's limits (`fab-release` skill) | 8 |

A low-speed power board with one fast switch node needs the power-stage, thermal, copper-current and coupling
items, and no full SI. A digital board with a few regulators needs SI, PI and return paths, plus a power-stage
check per converter.

## 2. Power-stage parasitics (switching converters)

1. **Extract from the routed copper:**
   - the hot loop (input capacitor, high-side and low-side switches, back to the capacitor);
   - each gate loop (driver, gate, source return);
   - the switch-node capacitance to ground.

   First pass: the loop's area over its reference plane (L ≈ µ0 · h · length / width for a flat loop over a
   plane at height h). Then a field solver on the actual copper (openEMS with gerber2ems, or the vendor's
   extractor). A copied flight cell keeps its extracted values only if its copper and stack-up are unchanged;
   re-extract after any change near the loop.
2. **Simulate the switching edge with them**, using the switch vendors' SPICE models (GaN and SiC makers
   publish them) in ngspice. Check:
   - switch-node overshoot and ringing against the voltage derating (peak, not the DC input);
   - gate overshoot and undershoot against the gate limits;
   - the dead-time margin;
   - the switching loss that feeds the thermal model.
3. **Pass criteria:**
   - peak switch voltage inside the derating;
   - gate inside its rating with margin;
   - ringing settled before the next edge's sampling instant (current-sense blanking).

   Report each as a "Result:" line.

## 3. Order

Run these in order, because each feeds the next:

1. power-stage parasitics, then the switching simulation (its losses feed the thermal model);
2. thermal;
3. copper current;
4. coupling, return paths, SI and PI;
5. DFM and DFA.

Any of them can move a part, a via or a pour. After such a change, re-run the stage-6 checks (DRC, verify,
route metrics), then the analyses that change touches.

Before the runs (`knowledge/kicad_python.md`, `knowledge/simulation_tools.md`):
- Save the board refilled with its project `.kicad_pro` and `.kicad_dru` beside it, and let the analyses read the
  stored fills; a refill without the project rules gives different copper.
- Under a memory cap, set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`.
- ngspice T-line channels: REL = ABS = 10 with the small time step, checked against the default on one link.
- Loop and PDN scripts read compensation and bank parts from the netlist; power-down checks load the core
  regulator; MLCC DC bias from the exact part's curve.

## 4. Recording

- One report per analysis, with the board file's revision or hash. Put a "Result:" line per pass criterion, so
  stage gates can read it.
- Keep the decks, scripts and summaries in the repository, and regenerable waveforms out of it
  (`simulation_tools.md`).
- The design's `stages.toml` runs each analysis as a `post-layout` gate, `heavy = true` for long simulations
  (`stage-gates` skill).
- An analysis judged not applicable is recorded with its reason, so the gap is a decision, not an omission.
