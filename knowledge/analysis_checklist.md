# Analysis and check checklist (items 1-25)

The analyses a board needs beyond signal integrity and power delivery, and the stage each belongs to. Signal
integrity (DDR, differential pairs, reference clocks) and the power delivery network (DC drop, AC impedance) are
the usual post-layout simulations; a private design that ran only those reached a fully routed board with
nothing on thermal, regulator, manufacturing, mechanical or reliability margins, and found the gap only at
close-out (observed). Use this list when writing a design's `stages.toml`: each item becomes a gate (a checker
script with exit code 0, or a signoff file with a "Result:" line) in the stage named.

Each item: what it answers, how to do it, and what passes. "Flight" marks items needed only for boards that fly
(space, high altitude) or must pass a formal qualification; the rest apply to every board with high-current
rails or fast signals.

## Before release to fabrication (can still change the board)

These go in stage 4 (`analysis`) when they only need the schematic, and in stage 7 (`post-layout`) when they need
copper. Run them before stage 8: each one can move a part, a via or a pour.

| # | Check | Stage | Method | Passes when |
|---|---|---|---|---|
| 1 | **Thermal** | 4 (budget), 7 (board) | junction temperature of every part that dissipates more than about 0.1 W at worst-case power; board conduction model (copper per layer, thermal vias, mounting points). In vacuum there is no convection: conduction to the mounts and radiation only | every junction below its derated limit (item 9) at the hottest interface temperature |
| 2 | **Regulator loop stability** | 4 | loop gain and phase of each switching regulator and LDO with the real output capacitors: MLCC capacitance after DC-bias and temperature derating, plus ESR | phase margin at least 45 degrees and gain margin at least 6 dB at the corners (min/max load, capacitance, temperature) |
| 3 | **Power-up sequence, inrush and protection trips** | 4 | rail order and slew against the processor's or FPGA's sequencing rules; inrush of each rail (bulk capacitance, load steps, FPGA configuration surge) against every current limit, eFuse and latch-up trip threshold; trip response time | the sequence meets the device rules; no inrush or configuration surge trips a protection; a real fault trips it within the device's damage time |
| 4 | **Worst-case circuit analysis** | 4 | every divider that sets a threshold or a rail (feedback, trip, reset, enable): resistor tolerance, reference tolerance, temperature coefficient, ageing and, for remote sense, the sense path; extreme value or root-sum-square, stated | every rail inside the load's supply range and every threshold inside its window at the extremes |
| 5 | **Return paths** | 7 | for every fast or edge-sensitive net: reference plane continuous under the whole route (no crossings of splits or voids), a ground via within about 1 mm of every layer change, stitching where a pour edge runs beside a pair | no crossing and no layer change without a return via; exceptions listed with the reason |
| 6 | **Current capacity of copper and vias** | 7 | IPC-2152 temperature rise of every power track, neck and via array at the rail's worst-case current, including the narrowest point (BGA breakouts, pour necks) | rise at most 10 degrees C (or the design's limit) everywhere |
| 7 | **Crosstalk** | 7 | coupled length and spacing of aggressor/victim pairs: memory bus and high-speed links against their neighbours, switch nodes against nearby signals; field-solver or rule-of-thumb (3W) then simulation for the worst cases | near- and far-end noise inside the receivers' noise margin |
| 8 | **Manufacturability (DFM) and assembly (DFA)** | 7, then 8 | the fab's own limits, not a generic class: via aspect ratio (board thickness / smallest drill), annular ring, acid traps, copper balance per layer, solder-mask slivers, impedance coupons, BGA rework clearance, paste apertures, tombstoning risk on small passives | every item inside the chosen fab's stated capability, confirmed in writing with the quote |

Aspect ratio is the item most often found late: a 1.6 mm board with 0.15 mm drills is about 10.7:1, which many
fabs do not plate reliably (reference: fab capability sheets; observed on a private design). Check it when the
via set is chosen, not at quote time.

## Before flight or qualification (no layout change expected)

These go in stage 8 (`release`) as signoffs, or a design may add a stage after 9 for qualification. They rarely move
copper, but a failure here can change a part, a grade, a mounting scheme or a material.

**Do a first pass of items 9, 11, 13 and 14 in stage 4**, on the schematic and the mechanical concept, with the
environment stated as an assumption when the standard is not chosen yet. A derating violation, a first mode too
low, a part with no radiation data on a single-point path or a single failure with no safe outcome changes a part,
a mount or the architecture: far cheaper before placement than at release. Stage 8 then repeats them on the final
board. *Owner requirement, a private design, 2026-11: "consider holistically and comprehensively".*

| # | Check | Method | Passes when |
|---|---|---|---|
| 9 | **Part derating** | every part's voltage, current, power and temperature stress against a derating standard (for space, ECSS-Q-ST-30-11; otherwise the customer's) | every stress inside its derated limit, exceptions waived with the reason |
| 10 | **Reference clock jitter budget** | integrate each oscillator's phase noise over the band the serial link's receiver specifies; add fan-out buffer jitter | total jitter inside the transceiver's reference clock limit for each protocol |
| 11 | **Vibration and shock** | modal analysis of the board with its mounts and heavy parts; strain at the corners of large BGAs and at heavy parts under the launch or shipping spectrum | first mode above the required frequency; strain below the solder-joint limit |
| 12 | **Solder joint fatigue** | thermal-cycle fatigue of large BGAs and leadless parts over the mission's cycles and temperature swing (Engelmaier-type estimate or vendor data) | predicted life well above the mission cycles (a factor of at least 2 is common) |
| 13 | **Radiation per part** (flight) | total ionising dose and single-event effects (latch-up, upset, functional interrupt) for each active part at the expected shielding; test data or published data, or "unknown, mitigated by" | every part has data or a stated mitigation; never claim hardness that was not tested |
| 14 | **Failure modes and effects (FMECA)** | per block, how it can fail and what that does to the system; deepest for supervision, protection and any arm or abort chain | every single failure has a detection and a safe outcome, or is accepted in writing |
| 15 | **Materials outgassing** (flight) | laminate, solder mask, conformal coat, adhesives and labels against ASTM E595 (TML and CVCM limits) | every material on an approved list or with test data inside the limits |
| 16 | **FPGA fit and timing closure on every die option** | when a board takes more than one die or speed grade, build the real fabric design for each: resources and setup/hold timing | it fits the smallest die and closes timing on the slowest grade |

## Added after the first use (a private design, 2026-11)

These three were missed by items 1-16 and found by the owner's review questions. They belong in stage 4,
with item 19 repeated whenever the power firmware changes.

| # | Check | Stage | Method | Passes when |
|---|---|---|---|---|
| 17 | **Power-down sequencing** | 4 | every memory and processor supply rule (DDR4 VPP ≥ VDD, VTT ≤ VDDQ, I/O before core, and so on) checked on every way down: normal reverse sequence, firmware cut, each single-rail trip, sudden input loss with hold-up from bulk only; discharge times from the real loads | every rule holds on every path, with margin; see `power_design.md` |
| 18 | **Reset and brown-out coverage** | 4 | the reset supervisor's falling trip against the highest minimum supply of every load that stays active, and its rising release against the rail's regulated minimum, over temperature; the OV trip, if any, against the rail maximum plus ripple; reset delay against the slowest rail ramp | no load runs below its minimum with reset released; release always above the rail minimum |
| 19 | **Supervisor firmware fault injection** | 4 (and on every firmware change) | host unit tests with a hardware fake, one or more per fault class in `supervisor_testing.md` | every class covered; the fake models wired nets as the parts behave |

Also part of item 4 (worst-case analysis): include the protection devices' dynamic response (eFuse OV
response time against the downstream absolute maximum at the source's worst slew), not only their static
thresholds.

## Added for a complete design record (a private design, 2026-11)

The owner asked for the design to be shown analysed in every discipline before layout, not only by the
electrical and post-layout checks. Items 1-19 left these out or left them to release.

| # | Check | Stage | Method | Passes when |
|---|---|---|---|---|
| 20 | **Latch-up protection response** (flight) | 4 | for each latch-up trip: threshold against normal current and against the protected parts' latch-up holding currents; detection, decision and cut-off time (comparator, supervisor, switch); energy into the latched part before cut-off; recovery sequence and time; simulated where a transient model exists | every protected rail cut off before the parts' published or estimated damage time, recovery automatic; rails without a trip listed with their mitigation |
| 21 | **Pre-layout signal and power integrity** | 4 | stack-up symmetric about its centre (`tools/stackup_check.py`); stack-up impedance by field solve per net class; memory and serial links on planned topologies and length ranges with the vendor IBIS models (eye and timing margins at the process corners); loss and via budgets per serial link; crosstalk spacing rules; target impedance and decoupling plan per rail; DC-drop budget per rail | every link has margin on the planned topology, and the result is a routing-rules table (widths, gaps, layers, length and skew budgets, via limits) that stage 6 must meet; stage 7 then verifies the real copper (items 5-7 and the SI/PDN reports) |
| 22 | **Electromagnetic compatibility** | 4 (plan), 7 (board), 9 (test) | enclosure cavity and slot resonances against the radio bands carried in the system; shield and fence effectiveness; filtering and shield bonding at every connector; conducted emissions and susceptibility on the power input; limits from a named standard | no cavity or slot mode on a radio band without damping; every cable interface filtered and bonded; limits and the test set written down |
| 23 | **Reliability prediction** | 4 (first estimate), 8 (final) | failure rate per block with a named method (FIDES, ECSS-Q-HB-30-08 or MIL-HDBK-217F), over the mission profile (modes, temperature cycles); redundancy credited with its switch-over coverage | the calculated reliability meets the system's target, or the gap is stated with the fix; builds on items 9 and 14 |
| 24 | **Mass and mechanical budget** | 4 | mass of the board, parts and enclosure; part heights per side against the slot or enclosure limits; mounting and fastener loads | inside the allocated mass and envelope with margin |
| 25 | **Design document** | 4, 8 | one document that describes only the baseline design (no history, no superseded revisions): specification summary, design description (architecture, power, interfaces, mechanics with dimensions, stack-up and routing rules, parts list), one analysis chapter per discipline (items 1-24 that apply, each with method, assumptions, results against the requirement, status), stage status, open items, deviations register | every applicable item has a chapter with a result or an explicit "not applicable: reason"; post-layout results come only from the board that will be built (`design_document.md`) |

## How to use it

- Copy the relevant rows into the design's `stages.toml` as gates; `examples/stages.example.toml` has one gate
  per row as a template.
- A check that does not apply is recorded as "not applicable: reason" in the design's stage review, not left out
  silently.
- When a change sends the board back to an earlier stage (FRAMEWORK.md "Stages and gates"), re-run every
  check from that stage on: a moved via can break item 5 or 6 without touching any simulation.
