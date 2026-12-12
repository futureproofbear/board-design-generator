<!-- doc: title="BGA fan-out and escape" status=draft date=2026-12-01 owner=futureproofbear -->
# BGA fan-out and escape

- **Fan out by script before any autorouting.** Dog-bone vias on a fixed pattern, shared or clamshell signals
  first, reusing an existing same-net via site where one is in reach. Autorouters fan out badly and then
  spend their passes undoing it. *measured, a private design, 2026-10*
- **Escape direction: towards the nearest pad of the net on another part**, not a fixed quadrant pattern.
  *measured, same*
- **Neck down inside the courtyard only.** 0.10 mm between the vias of a 0.8 mm field (0.35 mm gap, 0.125 mm
  each side), the impedance width outside. Write it as a KiCad rule scoped to the BGA courtyards
  (`A.intersectsCourtyard('U1') || ...`) and exempt the courtyards from the differential-pair gap rule:
  inside the field the two balls of a pair are a pitch apart and cannot be coupled. *measured, same*
- **Count escape capacity per side and per layer** before committing a layer count: signals that must leave
  each side against channels between via rows times signal layers. *reference: vendor BGA escape notes*
- **Re-pinning a group (for example new differential balls) spends escape channels on that side.** Before
  moving a group of balls, count what the side still has to carry afterwards. On one board, moving four pairs
  to the outer north-east balls left six slow signals in the north half with no channel out. They closed only
  by moving them to a bank on the far side of the ball field, with a logic-level change on their
  transceivers. *measured, a private design, 2026-11*
- **When a slow signal cannot escape, look at the whole ball map, not the same bank.** Other banks may have
  free balls on an open side. A transceiver with a separate I/O supply pin (VIO) can take a different bank
  voltage, and is often cheaper than more layers. *measured, same*
- **Long routes are fine for slow signals.** 125 mm and 9 vias closed a UART that had no other path, and
  freed the one crossing another signal needed. Decide by the signal's edge rate, not by a length habit.
  *measured, same*
- **Rotating a BGA is a placement change, not a routing trick**: rotate with its fan-out and the parts under
  it, then take up only the routes into it. Worth trying when a bus arrives on the wrong side.
  *observed, same*
