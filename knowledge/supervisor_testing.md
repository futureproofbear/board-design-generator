# Power supervisor firmware: fault classes and tests

A board with a power supervisor (a small MCU that sequences eFuses and regulators, watches power-good and
latch-up alerts, and decides when to cut, retry or lock out) needs host-side unit tests with a fake of the
hardware. Every fault class below gets at least one test, and the fake must be able to inject it.

Where this comes from: on a private design (2026-11), the first test suite covered rail faults and sequence
timeouts only. Adding the missing classes found one real bug and two weak behaviours in an afternoon
(*measured*):

- Turning off one rail's eFuse also pulled a wired-AND power-good net low and shut the whole board down. The
  firmware believed only that rail was off and left the processor out of reset with the board dark.
- A long input outage, with the supervisor alive on a backup bus, counted as repeated board faults and locked
  the board out.
- A filter that restarts on any good sample never caught a chattering power-good.

## Fault classes (the minimum set)

| # | class | what to inject in the fake | what the test checks |
|---|---|---|---|
| 1 | eFuse fault, each rail | FLT asserted per rail | that rail cut, event logged, retry or give-up per policy |
| 2 | eFuse overvoltage | input above OVLO | check what the eFuse actually signals: some variants keep FLT high on OV and only drop power-good/AUXOFF, so the supervisor sees "power-good lost", not "fault" |
| 3 | undervoltage / power-good loss | timed power-good drop shorter and longer than the filter | short drop ignored, long drop a fault, filter threshold exact |
| 4 | power-good timeout during the sequence | a rail that never reports good | sequence abandoned, everything off, fault counted |
| 5 | latch-up trip, each rail | the current-trip alert per rail | **reset before cut**: the processor's reset is asserted before, or in the same step as, the rail cut, in the interrupt path and the polled path; then log; board-level rails take the board down |
| 6 | brown-out, single | input loss with and without the supervisor's backup supply | ride-through of a short loss; a clean restart after a long one; an input loss is not counted as a board fault |
| 7 | brown-out cycling | several losses in a row, inside and outside the fault-count window | lockout only after the set count inside the window; recovery after the window or the lockout time; input losses never use the fault budget |
| 7a | input hovering at the eFuse UV threshold | a slow sag through the threshold, and a noisy reconnect (input toggling above and below UV every few ms for seconds); an input that fails again a few ms into a power-up | no power-up attempt until the input has been good continuously for a set stable time; a back-off (for example doubling) after each attempt the input breaks; no fault counted and no lockout while the input is the cause; time every attempt against the last bad sample |
| 8 | stuck alert | an alert held asserted | rail given up or board locked out; no tight retry loop |
| 9 | chattering alert or power-good | an alert toggling at several duty cycles (for example 9/1, 4/1, 3/2, 1/1 ms bad/good) | **leaky-counter trip time**: measure the time from the first bad ms to the fault for each duty and compare it with the time a downstream load may be out of range; a steady fault trips at the nominal filter time; state which duties never trip. Prefer an asymmetric counter (for example +2 per bad ms, −1 per good ms, trip at twice the steady-fault time): a steady fault still trips at the nominal time and a chatter trips once it is bad more than a third of the time, so 50 % chatter is caught; a plain ±1 counter never trips at 50 % or less |
| 9a | leaky-counter recovery | a count built up just under the threshold, then a quiet time, a new power-up, or a re-enable | the counter drains while good and is cleared on every power-up attempt, so stale counts neither trip nor delay a normal power-up; a short glitch after the quiet time is tolerated; with an asymmetric counter, find the quiet time a glitch needs to drain fully and test that a train of glitches with that much quiet never trips while one ms less does |
| 10 | fault during power-down or hold-off | a fault while already going down | no double count, no re-enable, order of cuts kept |
| 11 | shared and wired nets | turn one rail off and check every wired-AND net it feeds | the firmware's model of the board matches the hardware (the bug above); when a shared enable or power-good net drops, the processor reset is asserted in the same step, not after a filter or a watchdog timeout |
| 12 | order of cuts | power-down, commanded and fault | the EN writes happen in the order the memory or processor rules need (DDR4: VPP must outlast VDD, see `analysis_checklist.md` item 17) |

## How

- **Model the board in the fake, not the firmware's idea of it.** Wired-AND nets, open-drain outputs and
  "power-good" pins that are really undervoltage flags must behave as the parts do. A fake that mirrors the
  firmware's assumptions hides exactly the bugs these tests exist to find.
- **Time is an input.** Drive a fake clock; inject faults at chosen times (during ramp, in steady state,
  during power-down).
- **Check timing, not only outcomes.** Log every output write with its time in the fake and assert the order
  (reset before cut, one rail before another) and the gaps (cut after the sequencer's last flag; attempt only
  after the stable-input time). Add a per-step invariant where it matters: at no simulated ms is the processor
  out of reset while its rails are down.
- **Mutate to prove a test bites.** Disable the reset-before-cut line or the counter's increment once and
  confirm the new tests fail.
- **Input-sense caveat.** If "input lost" is inferred from which source powers the supervisor (an ideal-diode
  OR status pin), that pin can read "backup" with the input present when the backup is the higher voltage.
  Do not let it suppress fault counting for good: for example, if the board comes up while the pin still says
  "backup", stop trusting it until it reads "main" again, and test that path.
- **A test that records a known bug** is marked as such, with its checks set to flip when the bug is
  fixed, so the fix cannot be forgotten.
- **Each power-review finding in the hardware gets a matching test**: a sequencing rule, a trip, a new rail.
- **Run on the host in CI** (`make test`). The same scenarios become bench tests on the engineering model
  (brown-out cycling with a programmable supply, a fast input step into each eFuse).
