# Routing flow: critical by hand, the rest by autorouter, then cleanup

- **Three steps** (practice from the person running the boards, adopted 2026-10 as the framework's
  default; FRAMEWORK.md step 5):
  1. pre-route the critical paths by hand and lock them: high-frequency and differential lines, clocks,
     analog and sensor traces, primary power;
  2. let Freerouting route the remaining GPIO, buses and general passive connections;
  3. re-import the session and spend 15 to 30 minutes fixing bad angles, removing needless vias and
     cleaning up the look.
  *reference: working practice*
- **Classify critical nets by topology, not by name.** On a private design, names gave false hits on
  active-low `_N` signals (taken for pair halves), on module buses named `ADCS_*` (taken for ADC inputs)
  and on SPI `SCLK` (taken for a clock). Topology gets them right: a pair needs both halves; a clock is an
  oscillator output or crystal terminal, not the oscillator's enable; a pair into a current-sense
  amplifier's IN+/IN- is a Kelvin sense pair; the nets on either side of a shunt are the power path.
  *measured, a private design, 2026-10: 231 of 519 nets, every one with its reason*
- **Locked copper is the hand-over between person and autorouter.** Anything a person routed and locked
  must never be reopened by the autorouter, including by a "reroute the neighbours of a stuck net"
  option. Exclude nets with any locked copper, not only locked items. *observed, same*
- **The autorouter does not finish a dense board.** What is left after it (a few hundred connections on a
  14-layer BGA board) needs its own passes, in order: prune redundant plane ties, fan out the stuck pins,
  maze-route with rip-up, take up the dangling leftovers, verify. See
  [routing_completion.md](routing_completion.md). *measured, a private design, 2026-11*
- **Clean up by script only what is plainly redundant**, on unlocked copper, and check every change
  against KiCad's connectivity; leave angles and via choices to the person, with a list and coordinates.
  *observed, same*
