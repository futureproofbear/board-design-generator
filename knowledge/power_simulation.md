<!-- doc: title="Power-electronics simulation" status=draft date=2026-12-01 owner=futureproofbear -->
# Power-electronics simulation

How to simulate a power design with `bdgen.sim` so the result can be trusted and rerun: where test cases
live, which models to use, how to check them, and the traps met so far. Learned on a private design's
solar MPPT channel (synchronous GaN buck with an analogue input-voltage loop), November 2026.

## Where things live

| Framework (`bdgen.sim`) | Design repo (`sim/`) |
|---|---|
| Runner (LTspice batch, ngspice), .raw reader, waveform measurements, checks and report, model registry and model checks, building blocks for unmodelled parts | One script per circuit block. It takes its component values from the design's own Python (the code that generates the schematic), writes the netlists, runs them, checks against limits and writes `results.md`, `results.json` and plots. Results are committed. |

Values come from the design code, never retyped: a schematic change then reaches the simulation at the
next run, and a broken loop shows up as a failed check. **measured**: the first run of an MPPT channel found
its loop limit-cycling with the schematic's placeholder compensation; the fix went into the design code and
both schematic and simulation changed together.

## Models

- **Use the vendor's model for anything whose detail matters**: the controller, the power switches.
  LTspice ships Analog Devices' models (often encrypted: they run only in LTspice). GaN, MOSFET and
  op-amp vendors publish their own (EPC's GaN library, TI PSpice, ST).
- **Vendor models are copyright**: do not commit them. Declare each with `ModelSpec` (file, source,
  licence, pin order) so a missing model fails with download instructions.
- **Check every model against its datasheet before trusting it**: `check_fet` measures RDS(on) and CISS,
  COSS at the datasheet's conditions. **measured**: EPC's EPC2212 model gave 10.13 mOhm, 338.5 pF and
  237.8 pF against the datasheet's typical 10 mOhm, 339 pF and 238 pF; the same harness on LTspice's
  EPC2204 gave 4.44 mOhm against 4.4. A model that misses by more than its datasheet tolerance is a
  finding, not a detail.
- **Pin order differs between libraries of the same vendor**: LTspice's contributed EPC models are
  `D G S`; EPC's own library is `gatein drainin sourcein`. State it once in `ModelSpec.pins`. **measured**.
- **Stand-ins** (`blocks.py`) for parts without a usable model, each with what it leaves out, written into
  the report: single-pole op-amp (gain, GBW, output range), ideal diode (for an ideal-diode controller),
  shunt reference (Vz, dynamic impedance), solar string (exponential I-V fitted to the cell's Vmp).
- **A stand-in hides what it leaves out**: the single-pole op-amp sinks without limit; an LM2904-class
  output sinks only about 70 uA (minimum) near 0.2 V. Check such limits by hand or with the vendor model.
  **reference**: ST LM2904B DS13602.

## Running

- LTspice batch: `LTspice.exe -b -ascii case.cir`. The first line of a netlist is its title; a netlist that
  starts with `.include` loses the include. `write_netlist` always writes a title. **measured**
- A fresh LTspice install shows a usage-data consent dialog that blocks batch mode with no output. The
  choice belongs to the user; it is stored as `CaptureAnalytics` in `%APPDATA%\LTspice.ini`. **measured**
- Behavioural sources (a solar string as an exponential current source) and ideal diodes can stop LTspice
  finding a DC operating point: it spent 28 minutes failing. Start the transient from zero with `uic`; it is
  also the physical case (sunrise, power-up). **measured**
- Time step: about 50 points per switching period (50 ns at 400 kHz) resolves the loop and the ripple. A
  6 ms run of a 400 kHz buck with encrypted models took 94 s; 24 ms about 6 min. **measured**
- LTspice writes .log files as UTF-16 or UTF-8 depending on version: `read_log` takes either. AC
  measurements print as `(xx dB, phase)`. **measured**

## What to check, per block

| Block | Cases | Typical checks |
|---|---|---|
| MPPT / input-voltage regulated buck | steady sun, irradiance step, full battery (CV takeover), start-up, cold Voc, corners of string count and temperature | input held at setpoint (and its % of Pmax), efficiency, settling after a step, CV accuracy, no limit cycle, peak current vs inductor Isat |
| Rail converter | load step, line step, one converter of a pair failing | regulation, transient, current limit vs Isat, handover through the OR-ing |
| Load switch / LCL | start-up inrush into the load, overload, short | inrush below trip, trip current and time, retry period, coordination with the load's own fuse |
| Threshold ladder | Monte Carlo over resistor, reference and temperature tolerance | every threshold inside its band; no overlap between adjacent thresholds |
| Timers and pulse circuits | normal, stuck input, stuck timer | pulse width, hold-off, release time |

## Design lessons from the first runs

- **No capacitor on the summing (inverting) node of a feedback amplifier** when the signal enters the other
  input: it makes the gain rise with frequency. A setpoint filter capacitor on the inverting input of a
  non-inverting PI stage made an MPPT loop limit-cycle (input swinging 10-24 V, 5.7 A current spikes).
  Moving it to the reference node fixed it. **measured**
- **Integrator wind-up at soft-start**: while the controller soft-starts, the input sits above its
  setpoint and the PI integrator saturates; when the output reaches the battery the input collapses
  for about 1.5 ms. A Schottky from the op-amp output to its inverting input (anti-windup clamp) cut it to a
  dip under 0.3 ms. **measured**
- **Size test loads for the run length**: a 1 mF load capacitor charged at 0.75 A needs about 21 ms to
  reach 16 V; a 12 ms run never saw the CV loop. **measured**
- **Loop margin needs a frequency-domain check** (injection or SIMPLIS-style AC of the switching circuit)
  across the plant's range; a stable transient at one operating point is not a margin. **reference**

## A solar-string model that scales the whole curve hides the irradiance error of a voltage MPPT

`bdgen.sim.blocks.solar_string` applies the irradiance as a factor on the whole current, `I = G Isc (1 - exp((V - Voc)/a))`:
the open-circuit voltage, and with it V_mp, stay put when the light changes. A real cell's diode term does not scale:
`I = G Isc - Isc exp((V - Voc)/a)` (the same curve at full sun), and V_mp falls about `a ln(10)` per decade of light,
about 2.5 V for a 9S triple-junction string. With the scaled model an irradiance-step simulation of a voltage-setpoint
MPPT showed 98.8 % of maximum power at 60 % sun; the single-diode form gives 0 to 56 % at 10 % sun for the same
hardware setpoint. Use the scaled model for loop dynamics only, and judge tracking accuracy with the single-diode
form. **measured** (a private design, 2026-11-29)

## A behavioural regulator or logic output must draw its load from its supply

A behavioural LDO or comparator output written as a voltage source to ground (`B out 0 V=...` or `E`) delivers its
load current from ground, so the supply that feeds it in reality never sees that current. In a private design's
quiescent-drain check this showed a negative drain (-1.7 µA) and passed; with each output's current mirrored back into
its input (a 0 V sense source on the output and a current-controlled source `F` from the input pin, plus the part's
own quiescent current) the same circuit drew 6.7 µA and failed its 6 µA allocation. Mirror every behavioural output's
current into its supply, and give drain or current checks a lower bound (at least the sum of the known resistive
paths), so a sign error cannot pass. **measured** (a private design, 2026-12-13)

## Read part values from the generated netlist, do not retype them

Simulation decks that retyped resistor values kept the old ones after a schematic change (a divider changed from
698k/100k to 680k/97.6k; three comparator thresholds moved 20-40 mV unseen), and a part swap (inductor) was not
carried into a switching bench and two thermal studies. Build each simulated R, C and L line from the generated
netlist by reference designator, keep data-sheet data (DCR, L(I), R_DS(on), C_oss) in one parts file keyed by part
number with its source, and gate the repository check on: every committed simulation netlist's R/C/L value equals the
schematic value (tolerance-corner cases excepted), and every parts-file role equals the netlist value and the BOM part
number. Delete simulation outputs of cases that are no longer run; the gate otherwise finds stale values in them.
**measured** (a private design, 2026-12-13)

The same trap in loop and PDN scripts: a regulator loop model kept the compensation values (RZ, CC) of an earlier
fix study hard-coded after the schematic changed them, and two weeks of step and impedance results were for the old
values (a failing step became a pass when re-run with the drawn values). Loop and PDN scripts read every
compensation, feedback and local-bank part from the netlist by reference designator and print what they read.
**measured** (a private design, 2026-12-14)
