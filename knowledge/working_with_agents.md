# Working together on a board (person and agent)

- **Show, then route.** Before routing a group, show where its connections are, on which layer, and the
  planned order; after, show the result as a picture of that region. Reviews by picture find what
  metrics miss. *observed, a private design, 2026-10*
- **Hand-over files for hand routing**: the board, its project and rules file, a to-do list (each open
  connection: from, to, layer, what blocks it) and a picture of the open connections. Do not edit the
  board while the person has it.
- **The person's edits are constraints.** Space they cleared, routes they placed, a layer they chose: keep
  them, and route around them.
- **Do not chase a metric past the point the person cares about.** Ask what "good" means for the step
  (complete, short, few vias, matched) before optimising.
- **Text with backslash escapes**: write it with a file-edit tool or literal bytes. Shell heredocs and
  regex replacement turn `\n` and `\\` into control characters or drop them. *measured, repeatedly*
- **Check a part exists before quoting a saving.** An estimated saving from integrated eFuses (about 200
  parts and 1,000 mm2) became 20 parts and 20 mm2 once datasheets were read: no qualified part covered most
  of the channels. Survey candidate parts first, then estimate. *measured, a private design, 2026-11*
- **Verify a sub-agent's findings against the source before reporting them.** A delegated single-point
  inventory was right on its main items, but each was confirmed in the design source (and one earlier
  claim of the agent's own review corrected) before it went into a document. *observed, same*
- **Give a direct answer with numbers when asked "how".** A list of options without areas, owners and an
  order reads as no answer; a table of each step's measured or estimated effect against the gap does.
  *observed, same*
- **Every long job gets a watchdog and a progress check, built into the tool.** In one session a placement that normally takes minutes hung for 7 hours of CPU, a second for 35 minutes, and two autorouter runs spent their full 4 hours in a fan-out stage that had stopped improving after the first few passes; nobody looked until the end. Give each script a hard time limit that dumps the stack (`faulthandler.dump_traceback_later(..., exit=True)`), and stop an iterative run as soon as its own progress count goes flat. Do not leave a background job unwatched while doing other work. *measured, a private design, 2026-11*
