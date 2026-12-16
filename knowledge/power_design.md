<!-- doc: title="Power design lessons" status=current date=2026-12-14 owner=futureproofbear -->
# Power design lessons

Generic lessons from the power review of a private design (2026-11), written as checks for the next board.
Each says what to do, why, and how sure it is (*measured*, *observed*, *reference*).

## Regulators and their capacitors

- **Use the output capacitor type the regulator was designed for.** A voltage-mode buck datasheet said it was
  "designed specifically for ceramic output capacitors" and warned against excessively large ones, because
  the inductor and output capacitor form the compensation. A large tantalum had been added for bulk anyway.
  At low output voltages ceramics lose almost no capacitance to DC bias, so an all-ceramic bank within the
  compensation table is the right answer. *reference: the regulator datasheet; measured with the
  compensation table*
- **Count only the capacitance at the regulator's pin** for an LDO's stability minimum. Capacitors 20 mm away
  at the load sit behind track inductance. Derate the pin capacitors for DC bias, temperature, tolerance and
  ageing; a 10 µF 0805 at 2.5 V can fall below 7 µF. *measured*
- **Fit the feed-forward capacitor the LDO datasheet recommends.** If every transient, noise and PSRR curve
  in the datasheet was taken with it, leaving it out puts you off the characterised curves, and the
  load-step margin shrinks. *reference*
- **Soft-start capacitors set inrush, and inrush meets every protection with no blanking.** Compute the
  charging current at the fast corner (fastest ramp current, smallest capacitor, largest bulk) against each
  current-limit and latch-up trip in the path. A current-sense comparator in latch mode, and firmware acting
  on its first edge, see the peak. Aim for 1.5× margin; 1.0× was found on one input group. *measured*
- **The supervisor's reset threshold must sit inside the window between the load minimums and the rail
  minimum.** A generic ±2.5 % reset IC tripped well below the 3.0 V and 3.135 V minimums of loads that kept
  running (non-volatile memory, transceivers, processor I/O banks). A precision window supervisor fitted
  with about 10 mV either side. Check the falling trip against the highest load minimum, and the rising
  release against the regulated minimum, both over temperature. *measured*
- **Window supervisors also reset on overvoltage.** Check the OV trip against the rail's maximum plus ripple
  and load-release overshoot, or a clean rail will cause nuisance resets. *observed*
- **Write-protect for non-volatile memory**: tie it to the processor's reset (protected whenever in reset)
  rather than to a regulator power-good whose threshold is below the memory's minimum. Check what the WP pin
  actually protects; on some serial MRAMs it only locks the status register, and the array needs block
  protection set by firmware. *reference: memory datasheet*

- **Choose a core-rail regulator by its reference tolerance first.** A processor core window of ±3 % is
  a total budget: reference tolerance, divider tolerance and drift, copper drop, ripple *and* load-step droop.
  A ±2 % reference plus the dividers and copper left about 1 mV for transients on one board, while a realistic
  step dipped 30-60 mV. No capacitance or loop tuning can close that. Use a regulator specified at ±0.5-1 %
  over temperature, line and load, for any rail with a window of ±3 % or less. Do the DC budget before choosing
  the part. *measured, a private design, 2026-11*
- **The generic target-impedance rule (ΔV / ΔI) assumes the whole window is free for transients.** Subtract
  the DC terms first, then derive the target. Apply the flat target only above the regulator's loop
  crossover; below it, check the time-domain droop of the closed loop. *measured, same*
- **Model the regulator loop, not an assumed crossover.** An impedance model with a guessed regulator
  crossover showed a 154 mΩ peak that disappeared with a calibrated averaged model (ngspice, fitted to the
  datasheet's load-step figure). Calibrate against a datasheet transient figure when no Bode plot is
  published, and confirm with a Bode injection on the EM. *measured, same*

## eFuses and fast transients

- **An eFuse's overvoltage response time is often typical only.** With 0.1-0.2 V between the OVLO maximum and
  the downstream absolute maximum, the input slew rate decides whether the downstream part sees an
  overshoot. Model it: output rise during the response = S × (t − τ(1 − e^(−t/τ))), with τ = RON × C after
  the eFuse. Put a slew and overshoot limit in the power-source ICD, and measure the response on the EM.
  *measured (calculation); reference (datasheet)*
- **Know the eFuse variant**: latch-off or auto-retry, and which pin reports which fault. Some variants
  signal OV only on the power-good or AUXOFF pin, not on FLT. *reference*
- **A wired-AND of eFuse power-good outputs** (to hold a sequencer until all inputs are up) means turning off
  any one eFuse drops the shared net and the sequencer powers everything down. Design the firmware for that,
  or keep the switched rails out of the AND. *measured (test found it)*

## Sequencing: check power-down as well as power-up

- **Every memory and processor supply rule applies on the way down too**, and on every way down: the
  sequencer's normal reverse order, a firmware cut, a single-rail trip, and a sudden input loss. DDR4's
  VPP ≥ VDD − 0.5 V rule failed on all three abnormal paths of a board that met it at power-up. VPP was fed
  from a rail that collapsed first. Feed the rail that must stay up from the most upstream supply
  (the bulk-held input), and cut the dependent rail first in firmware. *measured (analysis), to confirm on
  the EM*
- **Termination regulators (DDR VTT)**: check that their enable can never exceed their bias supply when
  the bias rail drops before the enable signal. A diode clamp or pull-up to the bias rail fixes it.
  *reference: VTT regulator absolute maximums*
- **Moving a rail's source upstream to hold it up longer** brings three checks with it (owner review,
  2026-11):
  - **Absolute maximum, including the dynamic overshoot.** Every pin on the protected bus (VIN and EN of the
    moved regulator too) must stay under its absolute maximum at the eFuse's static OVLO maximum, plus the
    overshoot while the eFuse FET opens at the source's worst slew. Compare against absolute maximums, not the
    recommended range.
  - **Hold-up on a sudden input loss, in every corner.** The held rail must outlast the rail it protects:
    bulk capacitance at its minimum (tolerance, temperature), every other load on the bus drawing until its
    UVLO, and the protected rail's own discharge (load in reset, regulator discharge feature, bleeder).
    If a corner fails, make the protected rail fall faster with a sized bleeder or active discharge.
  - **Load the core regulator in a power-down check.** A check that only cut the core regulator's enable missed the
    path that matters: with the latch-up or discharge current on the core rail, the shared input bulk drains faster
    and the rail that must stay up (fed from that bulk through its own regulator) falls with it. Run each power-down
    path with the core regulator loaded by the latch-up current, or by its discharge current. *observed, a private
    design, 2026-12-14*
  - **Clamp and pull-up leakage when the clamped rail is unpowered.** A diode clamp to a rail that can be off
    back-feeds it. Use the Schottky's reverse leakage at the hot corner, which is orders of magnitude above
    room temperature, and check that it neither drags the driving line below its high threshold nor partly
    powers the off rail.

## Copper

- **Remote sense does not remove the drop after the sense point.** When the reference tolerance and the
  ripple use up the load window, the copper from the sense point to the worst ball decides pass or fail.
  Make the power plane under a large BGA heavier (1 oz) rather than chasing a few milliohms with ties, and
  give its mirror layer the same weight (next bullet).
  *measured: 8.5 to 3.9 mΩ*
- **Changing copper weight changes the stackup**: re-solve every impedance class, keep the board thickness,
  and narrow the classes that leave ±10 %. Update every tool that hard-codes the stackup in the same change.
  *measured*
- **Copper weight mirrors about the centre of the board.** Fabs press a symmetric build: raising one plane to
  1 oz means raising its mirror layer too. If that layer carries signals, its tracks lose impedance (a field
  solve gave 8-9 % from 15 to 35 µm on 0.09-0.10 mm stripline) and fine tracks are harder to etch. Pair heavy
  planes with planes when the layer roles are chosen, and run `tools/stackup_check.py` before solving impedance
  and routing. *measured: a routed 14-layer board with a 1 oz plane on L7 and a 0.5 oz signal layer on L8
  passed every gate and was sent back by the fab at quotation, 2026-12*
- **Size the input power chain at routing time, not at post-layout.** On one board the whole 5 V input chain
  (input filter, eFuses, buck inputs) had been routed as 0.3-0.4 mm tracks and single vias. Its fan-out
  through every eFuse adds up to several amps before the converters. IPC-2152 gave rises of 90-210 °C. Make
  the input chain pours from the start, sized for the worst-case total (all loads plus the largest plug-in card),
  with via arrays (8 or more) at every layer change. Run the current-capacity check (checklist item 6) as soon
  as the power copper exists. *measured, a private design, 2026-11*
- **Stitch GND beside every fast-signal layer change while routing.** A return-path check found 70 % of fast
  vias with no GND via within 1 mm. Adding them afterwards fights the routing; placing them with each signal
  via costs almost nothing. *measured, same*
- **Check that each power-link via array lands in the main pour, not an island.** A zone-connectivity check
  found five link vias on a separate island, with all the current in one 0.2 mm track. *measured*
- **A same-series MLCC of another voltage rating is not a safe DC-bias proxy.** A 22 µF 1210 X7R 16 V automotive
  part loses about 12 % of its capacitance at 4 V; its 10 V sibling in the same series loses about 4 %. A higher
  rating does not mean less loss (dielectric thickness and construction differ between ratings). Use the curve of the
  exact part number from the maker's tool; if it is missing, take the worse of the neighbours or the analysis's
  fallback derating, and say which. *reference: maker's DC-bias curves, 2026-12*
