# System engineering: interfaces between units

When a board is one unit of a system (a stack, a backplane, a set of harnessed boxes), each unit usually checks
its own pin table against its own schematic. That proves the unit is self-consistent. It does not prove that two
units agree about a shared pin. Someone has to compare across units, and that is a role, not a side task.

## The lesson (observed, a private design)

One unit put a radio UART on the two stack-header pins that the header standard names as the radio port. The
system ICD had already given those pins to another unit's fire-enable key and re-arm line for a propulsion add-on.
Each unit's own tables, schematic checks and gates passed. The clash was found by a person reading both tables
side by side, after the UART had been routed.

What it would have cost: a UART idles high, so the radio port would have held a fire-enable key asserted, and
fought the real driver on the same line.

What to do:

- **Treat every shared-connector pin as owned by the system ICD**, not by a header standard's default name. A
  standard name (radio TXD, reset, fault, USER) says what the pin did on someone else's bus.
- **Run a cross-unit check as a gate** at stage 0 (requirements and interfaces) and again at stage 3 (schematic),
  and whenever a connector pin, ICD row or pin map changes. A script finds name, driver and ownership clashes in
  seconds; it found the case above, which is now one of its tests.
- **Keep safety lines alone on their pins.** Fire, arm, key, abort, inhibit, enables of hazardous outputs and
  resets of hazardous units never share a pin with anything, in any variant or bought board.
- **A unit that wants a pin raises a change request to the system ICD first** and waits for both owners. Its own
  table follows the ICD, not the other way round.

## Two tools

**`tools/icd_check.py`** (config: `examples/icd_check.example.toml`). It reads the system ICD and each unit's
pin tables (markdown or CSV, column names mapped in the config, pin ranges and paired names expanded) and
reports, per pin:

| Check | Severity | Meaning |
|---|---|---|
| name | error | different signal names in different sources (declared aliases and suffixes ignored) |
| driver | error | more than one unit drives the pin (push-pull against anything; open-drain and bus lines may share) |
| safety | error | a safety-class signal shares the pin with any other signal |
| foreign | error or warning | a unit uses a pin the system ICD gives to other units (error when it drives or renames it, warning when it only listens or the pin is reserved) |
| direction | error | the unit's table and the system ICD give that unit opposite directions |
| missing | warning | the system ICD connects the unit, its complete table does not |
| level | error or warning | both ends give a level: different voltages (error) or signalling families (warning) |
| unknown | warning | a unit uses a pin the system ICD does not list |
| owner | info | the named owner does not drive the pin |

It exits 1 on any error, so a design's `stages.toml` runs it as a gate. A waiver needs a reason and a reference
to the agreed change.

**The `system-engineer` agent** (`.claude/agents/system-engineer.md`). It runs the checker first, then reviews what
tables cannot show: pull resistors and their count on open-drain lines, the level of each line when either end
is unpowered, in reset or unprogrammed, power-pin currents and trip windows, sequencing, bought-board header
rules, ICD changes not yet carried into the unit tables, traces and open items. It reports findings with
evidence and a proposed resolution, drafts change requests, and never edits another unit's repo; the owners
decide.

## What the review found that the script did not (observed, the same private design)

Running the agent on the real tables after the script was clean apart from the known clash found, among others:

- a second pull-up on a bused abort line, on a different rail from the agreed one: with either end unpowered
  the two pull resistors form a divider and the line rests near mid-rail at a receiver that must read "abort";
- inhibit lines whose driver inputs had glitch pull-downs, so every reset of the driving supervisor held the
  receiving units in reset, against an ICD safe state of "released";
- a reset output with an MCU internal pull-up where the ICD required "held in reset" when undriven;
- current figures for one feed that differed by 0.5 A between the ICD and the source unit, with overlapping trip
  windows at source and load.

None of these were visible in a pin table. Check pulls, safe states and numbers by reading the notes columns
and the schematic sources, line by line.

## Rule: one pull-up on a bused open-drain line, on the unit the interlock depends on

On a bused open-drain line, pull-ups on two units to two different rails turn into a mid-rail divider whenever one
unit is unpowered, because an unpowered rail acts as a pull-down (its loads hold it near 0 V, or it is
back-powered through the other pull-up). With two equal resistors the line rests near half the supply:

| Unit A rail | Unit B rail | Line, both pull-ups fitted |
|---|---|---|
| on | on | high |
| on | off | about half the supply, and unit B's rail is back-powered |
| off | on | about half the supply |
| off | off | low |

An interlock that relies on "line low when unit X is off" then depends on history: a Schmitt receiver keeps its
previous state at mid-rail, a plain CMOS input is undefined, draws shoot-through current and may oscillate, and
noise can set a latch that needs a full re-arm. If the unpowered rail floats instead (ideal diode or load switch
in its feed), the line reads high, which defeats the interlock predictably.

Keep one pull-up, on the unit whose power the interlock depends on, and say so in the ICD row ("pull-up on unit X
only; no other unit fits one"). If another unit wants the line defined on the bench without unit X, give it a
do-not-populate footprint or put the pull-up on the bench fixture, never a fitted second pull-up.

## Rule: a safety output's level must be defined through every reset of its controller, not only power-off

Check each safety line (key, arm, enable of a hazardous output, inhibit, reset of a hazardous unit) in four states:
driving unit's rail off, driving controller in reset, driving SoC in reset or being programmed, and running. The
power-off case is the one designers check; the reset cases are where the faults hide (observed, a private design):

- **I/O expanders keep their outputs through their controller's reset.** An I2C expander that drives a key or arm
  line holds its output register while the MCU behind it resets. Tie the expander's RESET to the MCU's reset node
  (through a series resistor if a programming adapter uses that node), so an external reset (watchdog output,
  power-on RC, debugger) drops every expander output to its pull. An MCU's internal resets (its own watchdog,
  brown-out, software reset) do not drive its reset pin, so the firmware must also write the safe outputs first
  at every start. Test both paths.
- **Driver input pulls decide the line during a reset.** For an open-drain buffer between a controller and a stack
  line, the pull on the buffer input sets the line while the controller pin is undriven. Choose it per line from
  the ICD safe state: "released" lines need the input pulled to the released level, "held in reset" lines the
  other way. One shared "glitch pull-down" rule for every input gets half of them wrong.
- **"Pull-up at the receiver" means the driver board fits none.** If both boards fit one, an unpowered driver rail
  makes the mid-rail divider of the rule above on every line. Make the driver-side pull-ups do-not-populate and
  say who fits a pull-up for bought receivers.
- **Vendor pad templates default to weak pull-ups.** SoC and FPGA configuration files copied from a reference
  design often set a weak pull-up on every pad. On a pad that drives an active-high enable or an active-low reset
  with a board pull-down, the two pulls fight. Set the pad pull to match the board pull in the configuration
  generator, and list the pad state before configuration (power-up, reset, programming) as a bench measurement.
- **Liveness lines need a pull too.** A toggled "I am alive" line from a supervisor floats while the supervisor
  is in reset, and noise edges can satisfy an edge-triggered monitor. Fit one pull and name it in the ICD.

## Rule: each layer of a reset chain acts only after the layer inside it

Where an ICD defines a reset chain (on-chip recovery, board supervisor, power-unit monitor, ground timers), check
the firmware constants of every layer against it, not the layer's own documentation: the first action of a layer
(including a "nudge" that only interrupts) must come after the inner layer's maximum time, and its last action
before the outer layer's minimum. Put the order in a unit test that reads the default configuration, so a later
change of one constant fails the build. Observed: a supervisor reset its SoC at 7 s against an on-chip layer
allowed 10 s, while its README said its limits were longer than the on-chip ones.

## Rule: cross-check do-not-populate flags between the BOM and the schematic

A BOM line can say "DNP by default" for parts the schematic fits, or the reverse. For series parts the error is a
dead circuit (an open series resistor leaves a protection input floating). Generate the assembly inspection list
from the schematic's DNP flags, compare it with every BOM line that says "DNP", "fit only if" or "optional", and
list next to it the parts on the same BOM line that must be fitted. A fitted part that the ICD forbids (a second
pull-up on a safety line) is a reject criterion at inspection, not a note.
